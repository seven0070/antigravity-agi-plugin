#!/usr/bin/env python3
"""Antigravity PostToolUse hook: tracks consecutive tool failure streaks and logs deduplicated working memories."""

from __future__ import annotations

import sys
from pathlib import Path
from typing import Any

PLUGIN_ROOT = Path(__file__).resolve().parent.parent
if str(PLUGIN_ROOT) not in sys.path:
    sys.path.insert(0, str(PLUGIN_ROOT))

from hooks.common import (  # noqa: E402
    derive_workspace_key,
    emit_hook_output,
    load_scratch_state,
    read_hook_input_with_status,
    save_scratch_state,
    text_hash,
    tool_signature,
    truncate_text,
)


def _normalize_error(raw_error: Any) -> str:
    if raw_error is None:
        return ""
    if isinstance(raw_error, str):
        return raw_error.strip()
    return str(raw_error).strip()


def _record_working_error_memory(
    workspace: str,
    tool_name: str,
    sig: str,
    err_hash: str,
    error_summary: str,
) -> None:
    try:
        from core.memory import MemoryEngine
        from core.store import CognitiveStore

        store = CognitiveStore()
        engine = MemoryEngine(store)
        engine.store_memory(
            tier="working",
            title=f"Tool error: {truncate_text(tool_name, 60)}",
            content=f"Tool '{tool_name}' (sig={sig}) failed: {error_summary}",
            workspace=workspace,
            tags=["tool_error", tool_name, f"sig:{sig}", f"err:{err_hash}"],
            importance=0.45,
            confidence=0.85,
            source="post_tool_use_hook",
        )
    except Exception:
        # Fail open: memory logging errors must never break tool execution.
        return


def main() -> None:
    hook_input, valid = read_hook_input_with_status()
    if not valid:
        emit_hook_output({})
        return

    try:
        tool_call = hook_input.get("toolCall")
        if not isinstance(tool_call, dict):
            emit_hook_output({})
            return

        sig = tool_signature(tool_call)
        error_text = _normalize_error(hook_input.get("error"))

        state = load_scratch_state(hook_input)
        streaks_raw = state.get("failure_streaks")
        streaks: dict[str, int] = dict(streaks_raw) if isinstance(streaks_raw, dict) else {}

        if error_text:
            try:
                prev_count = int(streaks.get(sig, 0))
            except (TypeError, ValueError):
                prev_count = 0
            streaks[sig] = prev_count + 1
            state["failure_streaks"] = streaks

            tool_name = str(tool_call.get("name") or "unknown_tool")
            error_summary = truncate_text(error_text, 400)
            err_hash = text_hash(f"{tool_name}:{error_summary[:200]}")
            dedup_key = f"{sig}:{err_hash}"

            recorded_raw = state.get("recorded_tool_errors")
            recorded: list[str] = list(recorded_raw) if isinstance(recorded_raw, list) else []
            if dedup_key not in recorded:
                workspace = derive_workspace_key(hook_input)
                _record_working_error_memory(
                    workspace=workspace,
                    tool_name=tool_name,
                    sig=sig,
                    err_hash=err_hash,
                    error_summary=error_summary,
                )
                recorded.append(dedup_key)
                state["recorded_tool_errors"] = recorded[-100:]

            save_scratch_state(hook_input, state)
        else:
            if sig in streaks:
                del streaks[sig]
                state["failure_streaks"] = streaks
                save_scratch_state(hook_input, state)

        emit_hook_output({})
    except Exception:
        emit_hook_output({})


if __name__ == "__main__":
    main()
