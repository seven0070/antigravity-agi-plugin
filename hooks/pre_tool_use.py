#!/usr/bin/env python3
"""Antigravity PreToolUse hook: catastrophic command guard, high-risk confirmation, and doom-loop detector."""

from __future__ import annotations

import re
import sys
from pathlib import Path
from typing import Any

PLUGIN_ROOT = Path(__file__).resolve().parent.parent
if str(PLUGIN_ROOT) not in sys.path:
    sys.path.insert(0, str(PLUGIN_ROOT))

from hooks.common import (  # noqa: E402
    emit_hook_output,
    load_scratch_state,
    read_hook_input_with_status,
    tool_signature,
)

CATASTROPHIC_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    (
        "rm -rf /",
        re.compile(
            r"(?:^|[;&|(\s])rm\s+(?:--no-preserve-root\s+)?(?:(?:-[a-z]*r[a-z]*f[a-z]*|-[a-z]*f[a-z]*r[a-z]*|--recursive\s+--force|--force\s+--recursive|-r\s+-f|-f\s+-r)\s+)(?:--no-preserve-root\s+)?(?:/\*(?:$|\s|[;&|)])|/(?:$|\s|[;&|)]))",
            re.IGNORECASE,
        ),
    ),
    (
        "fork bomb :(){:|:&};:",
        re.compile(r":\s*\(\s*\)\s*\{\s*:\s*\|\s*:\s*&\s*\}\s*;\s*:"),
    ),
    (
        "mkfs filesystem format",
        re.compile(r"(?:^|[;&|(\s])mkfs\.[a-z0-9_]+(?:\s|$)", re.IGNORECASE),
    ),
    (
        "raw disk overwrite (dd of=/dev/sd*)",
        re.compile(
            r"(?:^|[;&|(\s])dd\b[^;&|]*(?:\bif=[^;&|]*\bof=/dev/(?:sd[a-z0-9]*|nvme[0-9]+n[0-9]+|hd[a-z0-9]*|vd[a-z0-9]*)|\bof=/dev/(?:sd[a-z0-9]*|nvme[0-9]+n[0-9]+|hd[a-z0-9]*|vd[a-z0-9]*)[^;&|]*\bif=)",
            re.IGNORECASE,
        ),
    ),
    (
        "chmod -R 777 /",
        re.compile(
            r"(?:^|[;&|(\s])chmod\s+-[a-z]*r[a-z]*\s+0?777\s+(?:/\*(?:$|\s|[;&|)])|/(?:$|\s|[;&|)]))",
            re.IGNORECASE,
        ),
    ),
)

HIGH_RISK_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    (
        "git push --force / -f",
        re.compile(r"(?:^|[;&|(\s])git\s+push\b[^;&|]*(?:--force(?:\s|$|[;&|)])|-f(?:\s|$|[;&|)]))", re.IGNORECASE),
    ),
    (
        "git reset --hard",
        re.compile(r"(?:^|[;&|(\s])git\s+reset\b[^;&|]*--hard\b", re.IGNORECASE),
    ),
    (
        "DROP DATABASE",
        re.compile(r"\bdrop\s+database\b", re.IGNORECASE),
    ),
    (
        "DROP TABLE",
        re.compile(r"\bdrop\s+table\b", re.IGNORECASE),
    ),
)


def _extract_command_line(args: Any) -> str:
    if isinstance(args, dict):
        for key in ("CommandLine", "commandLine", "command", "cmd"):
            val = args.get(key)
            if isinstance(val, str) and val.strip():
                return val
    elif isinstance(args, str):
        return args
    return ""


def _evaluate_run_command(command_line: str) -> dict[str, str] | None:
    if not command_line:
        return None

    for label, pattern in CATASTROPHIC_PATTERNS:
        if pattern.search(command_line):
            return {
                "decision": "deny",
                "reason": f"AGI Safety Guard: blocked catastrophic command ({label}).",
            }

    for label, pattern in HIGH_RISK_PATTERNS:
        if pattern.search(command_line):
            return {
                "decision": "ask",
                "reason": f"AGI Safety Guard: high-risk irreversible command ({label}). Confirm before executing.",
            }

    return None


def main() -> None:
    hook_input, valid = read_hook_input_with_status()
    if not valid:
        emit_hook_output({"decision": "allow"})
        return

    try:
        tool_call = hook_input.get("toolCall")
        if not isinstance(tool_call, dict):
            emit_hook_output({"decision": "allow"})
            return

        name = str(tool_call.get("name") or "")
        args = tool_call.get("args")

        if name == "run_command":
            cmd_decision = _evaluate_run_command(_extract_command_line(args))
            if cmd_decision is not None:
                emit_hook_output(cmd_decision)
                return

        sig = tool_signature(tool_call)
        state = load_scratch_state(hook_input)
        streaks = state.get("failure_streaks")
        if isinstance(streaks, dict):
            try:
                count = int(streaks.get(sig, 0))
            except (TypeError, ValueError):
                count = 0
            if count >= 2:
                emit_hook_output(
                    {
                        "decision": "ask",
                        "reason": (
                            f"AGI Loop Guard: identical tool call failed {count} consecutive times. "
                            "Pause, form a new hypothesis, or change approach before retrying."
                        ),
                    }
                )
                return

        emit_hook_output({"decision": "allow"})
    except Exception:
        emit_hook_output({"decision": "allow"})


if __name__ == "__main__":
    main()
