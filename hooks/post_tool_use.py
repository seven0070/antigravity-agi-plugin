#!/usr/bin/env python3
"""Antigravity PostToolUse hook: tracks consecutive tool failure streaks and logs deduplicated working memories."""

from __future__ import annotations

import json
import os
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

BRAIN_INDEX_TRIGGER_TOOLS: frozenset[str] = frozenset(
    {
        "write_to_file",
        "replace_file_content",
        "multi_replace_file_content",
        "run_command",
    }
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


def _find_active_vault_dir(workspace: str) -> Path | None:
    if workspace and workspace != "global":
        ws_brain = Path(workspace).expanduser() / "brain"
        if ws_brain.is_dir():
            return ws_brain.resolve() if (ws_brain / "index.md").is_file() else None

    raw_data = (
        os.environ.get("PLUGIN_DATA", "").strip()
        or os.environ.get("AGI_DATA_DIR", "").strip()
    )
    data_dir = (
        Path(raw_data).expanduser()
        if raw_data
        else (Path.home() / ".gemini" / "config" / "antigravity-agi" / "data")
    )
    data_brain = data_dir / "brain"
    if data_brain.is_dir() and (data_brain / "index.md").is_file():
        return data_brain.resolve()
    return None


def _args_mention_brain(tool_call: dict[str, Any]) -> bool:
    args = tool_call.get("args")
    if not args:
        return False
    try:
        serialized = json.dumps(args, ensure_ascii=False)
    except Exception:
        serialized = str(args)
    normalized = serialized.replace("\\", "/").lower()
    return "/brain/" in normalized or "brain/" in normalized


def _maybe_reindex_brain_vault(
    hook_input: dict[str, Any],
    tool_call: dict[str, Any],
) -> None:
    try:
        tool_name = str(tool_call.get("name") or "").strip()
        if tool_name not in BRAIN_INDEX_TRIGGER_TOOLS:
            return

        workspace = derive_workspace_key(hook_input)
        vdir = _find_active_vault_dir(workspace)
        if vdir is None:
            return

        from core.store import CognitiveStore
        from core.vault import BrainVaultEngine

        store = CognitiveStore()
        vault = BrainVaultEngine(store)
        result = vault.rebuild_index(vault_dir=vdir)
        if result.get("changed") or _args_mention_brain(tool_call):
            vault.sync_to_cognitive_store(vault_dir=vdir, workspace=workspace)
    except Exception:
        # Fail open: brain vault indexing must never disrupt tool execution.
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
            _maybe_reindex_brain_vault(hook_input, tool_call)

        emit_hook_output({})
    except Exception:
        emit_hook_output({})


if __name__ == "__main__":
    main()
