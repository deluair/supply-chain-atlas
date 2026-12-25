"""An agent loop driven by ox-alpha.

`atlas propose` asks the model one question and takes one answer. This module
hands it tools and lets it work: read files, write files, run commands, decide
what to do next, and stop when it judges the task done.

Scope guardrails, because the model is driving a shell on a real machine:

  * every path is resolved and must stay inside the repository
  * a deny-list blocks privilege escalation, destructive disk operations,
    piping the network into a shell, and anything that leaves this machine
  * commands time out
  * a step budget bounds the loop

These are not a sandbox. They stop an accident, not a determined adversary.
"""

from __future__ import annotations

import json
import re
import subprocess
from dataclasses import dataclass, field
from pathlib import Path

import httpx

from .ox import API, OxClient

REPO = Path(__file__).resolve().parents[3]

#: Patterns refused before a command reaches the shell. Kept as data so the
#: list is auditable and testable.
DENY = [
    r"\bsudo\b",
    r"\bdoas\b",
    r"\bmkfs\b",
    r"\bshutdown\b",
    r"\breboot\b",
    r"\bdiskutil\b",
    r"curl[^|]*\|\s*(ba)?sh",
    r"wget[^|]*\|\s*(ba)?sh",
    r"\bgit\b[^\n]*\bpush\b",
    r"\bssh\b",
    r"\bscp\b",
    r"\brsync\b",
]

#: Recursive delete is allowed only well inside the repository.
_RECURSIVE_DELETE = re.compile(r"\brm\b[^\n]*(?:\s-[a-zA-Z]*[rR]|\s--recursive\b)")

TOOLS = [
    {
        "type": "function",
        "function": {
            "name": "run",
            "description": (
                "Run a shell command in the repository root. "
                "Returns stdout, stderr and the exit code."
            ),
            "parameters": {
                "type": "object",
                "properties": {"cmd": {"type": "string"}},
                "required": ["cmd"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "read_file",
            "description": "Read a file, path relative to the repository root.",
            "parameters": {
                "type": "object",
                "properties": {"path": {"type": "string"}},
                "required": ["path"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "write_file",
            "description": (
                "Write a file, path relative to the repository root. Overwrites."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "path": {"type": "string"},
                    "content": {"type": "string"},
                },
                "required": ["path", "content"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "done",
            "description": (
                "Finish. Call this when the task is complete or you cannot continue."
            ),
            "parameters": {
                "type": "object",
                "properties": {"summary": {"type": "string"}},
                "required": ["summary"],
            },
        },
    },
]

SYSTEM = """You are operating inside the `supply-chain-atlas` Python repository. \
You have real tools and your changes persist on disk.

The project traces consumer products back through their bills of materials to \
the countries where value was created. Read README.md first. It states which \
layers are measured and which are estimated, and that distinction is the whole \
point of the project. Do not blur it.

House rules you must follow:
- Never use em-dashes in any file you write. Use commas, colons or parentheses.
- Never invent a number. If a value is an estimate, grade it ESTIMATED and say \
what the estimate is based on.
- Country attribution always comes from UN Comtrade, never from you.
- The virtualenv is at .venv. Run `.venv/bin/python -m pytest tests -q` after \
changing code, and do not call done() while tests are failing.
- Recipes live in data/recipes/ as YAML. `.venv/bin/atlas validate` checks them.

Work in small steps. Inspect before you edit. Call done() when finished."""


@dataclass
class Step:
    tool: str
    args: dict
    result: str
    ok: bool = True


@dataclass
class AgentRun:
    task: str
    steps: list[Step] = field(default_factory=list)
    summary: str = ""
    stopped_reason: str = ""


def _safe_path(rel: str) -> Path:
    p = (REPO / rel).resolve()
    if not p.is_relative_to(REPO):
        raise ValueError(f"path escapes the repository: {rel}")
    return p


def check_command(cmd: str) -> str | None:
    """Return a refusal reason, or None if the command may run."""
    for pat in DENY:
        if re.search(pat, cmd):
            return f"blocked by guardrail: matches {pat!r}"
    if _RECURSIVE_DELETE.search(cmd):
        return (
            "blocked by guardrail: recursive delete. Remove specific files "
            "by name instead."
        )
    return None


def _run_cmd(cmd: str, timeout: int = 180) -> tuple[str, bool]:
    refusal = check_command(cmd)
    if refusal:
        return f"{refusal}. Rephrase without it.", False
    try:
        r = subprocess.run(
            cmd,
            shell=True,
            check=False,
            cwd=REPO,
            capture_output=True,
            text=True,
            timeout=timeout,
        )
    except subprocess.TimeoutExpired:
        return f"timed out after {timeout}s", False
    out = (r.stdout or "")[-6000:]
    err = (r.stderr or "")[-3000:]
    return (
        f"exit={r.returncode}\n--- stdout ---\n{out}\n--- stderr ---\n{err}",
        r.returncode == 0,
    )


def _dispatch(name: str, args: dict) -> tuple[str, bool]:
    try:
        if name == "run":
            return _run_cmd(args["cmd"])
        if name == "read_file":
            p = _safe_path(args["path"])
            if not p.exists():
                return f"no such file: {args['path']}", False
            return p.read_text(encoding="utf-8")[:20000], True
        if name == "write_file":
            p = _safe_path(args["path"])
            if "—" in args["content"]:
                return (
                    "rejected: content contains an em-dash, which this repo forbids.",
                    False,
                )
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_text(args["content"], encoding="utf-8")
            return f"wrote {args['path']} ({len(args['content'])} bytes)", True
        return f"unknown tool {name}", False
    except Exception as e:  # surfaced back to the model so it can recover
        return f"{type(e).__name__}: {e}", False


def run_agent(
    task: str,
    max_steps: int = 40,
    model: str | None = None,
    on_step=None,
) -> AgentRun:
    """Let the model work the task until it calls done() or runs out of steps."""
    client = OxClient(model=model)
    run = AgentRun(task=task)
    messages: list[dict] = [
        {"role": "system", "content": SYSTEM},
        {"role": "user", "content": task},
    ]

    for _ in range(max_steps):
        body = {
            "model": client.model,
            "messages": messages,
            "tools": TOOLS,
            "reasoning": {"effort": "high"},
            "max_tokens": 8000,
        }
        r = httpx.post(
            API,
            headers={
                "Authorization": f"Bearer {client.api_key}",
                "Content-Type": "application/json",
            },
            json=body,
            timeout=600,
        )
        r.raise_for_status()
        payload = r.json()
        if "error" in payload:
            run.stopped_reason = f"api error: {payload['error']}"
            return run

        msg = payload["choices"][0]["message"]
        calls = msg.get("tool_calls") or []
        messages.append(
            {
                "role": "assistant",
                "content": msg.get("content") or "",
                **({"tool_calls": calls} if calls else {}),
            }
        )

        if not calls:
            run.summary = msg.get("content") or ""
            run.stopped_reason = "model returned prose instead of a tool call"
            return run

        for call in calls:
            fn = call["function"]["name"]
            try:
                args = json.loads(call["function"]["arguments"] or "{}")
            except json.JSONDecodeError:
                args = {}

            if fn == "done":
                run.summary = args.get("summary", "")
                run.stopped_reason = "model called done()"
                if on_step:
                    on_step(Step(fn, args, run.summary))
                return run

            result, ok = _dispatch(fn, args)
            step = Step(fn, args, result, ok)
            run.steps.append(step)
            if on_step:
                on_step(step)
            messages.append(
                {
                    "role": "tool",
                    "tool_call_id": call["id"],
                    "content": result[:20000],
                }
            )

    run.stopped_reason = f"hit the {max_steps} step budget"
    return run
