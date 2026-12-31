#!/usr/bin/env python3
"""Antigravity Stop hook: one-shot metacognitive gate verifying active goal acceptance criteria."""

from __future__ import annotations

import json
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
    save_scratch_state,
    text_hash,
    truncate_text,
)


def _flatten_goals(tree: list[dict[str, Any]]) -> list[dict[str, Any]]:
    flat: list[dict[str, Any]] = []
    stack = list(reversed(tree))
    while stack:
        node = stack.pop()
        if not isinstance(node, dict):
            continue
        flat.append(node)
        children = node.get("children")
        if isinstance(children, list) and children:
            stack.extend(reversed(children))
    return flat


def _extract_unmet_criteria(goal: dict[str, Any]) -> list[str]:
    unmet_field = goal.get("unmet_criteria")
    if isinstance(unmet_field, list):
        items: list[str] = []
        for entry in unmet_field:
            if isinstance(entry, dict):
                txt = str(entry.get("text") or "").strip()
            else:
                txt = str(entry).strip()
            if txt:
                items.append(txt)
        return items

    criteria = goal.get("acceptance_criteria")
    if isinstance(criteria, list):
        items = []
        for idx, entry in enumerate(criteria):
            if isinstance(entry, dict):
                if not entry.get("done", False):
                    txt = str(entry.get("text") or f"criterion #{idx + 1}").strip()
                    items.append(txt)
            elif isinstance(entry, str) and entry.strip():
                items.append(entry.strip())
        return items

    return []


def main() -> None:
    hook_input, valid = read_hook_input_with_status()
    if not valid:
        emit_hook_output({"decision": "allow"})
        return

    # Strict early-exit guards to prevent infinite continuation loops or blocking interrupts/errors.
    if hook_input.get("terminationReason") != "NO_TOOL_CALL":
        emit_hook_output({"decision": "allow"})
        return
    if hook_input.get("continuationActive"):
        emit_hook_output({"decision": "allow"})
        return
    if hook_input.get("fullyIdle") is False:
        emit_hook_output({"decision": "allow"})
        return

    conv_id = str(hook_input.get("conversationId") or "").strip()
    if not conv_id:
        emit_hook_output({"decision": "allow"})
        return

    try:
        from core.goals import GoalEngine
        from core.store import CognitiveStore

        store = CognitiveStore()
        tree = GoalEngine(store).get_goal_tree(conversation_id=conv_id, include_done=False)
        flat_goals = _flatten_goals(tree)

        incomplete: list[tuple[str, str, list[str]]] = []
        for goal in flat_goals:
            if goal.get("status") not in ("active", "verifying"):
                continue
            unmet = _extract_unmet_criteria(goal)
            if unmet:
                gid = str(goal.get("id") or "")
                title = str(goal.get("title") or "Untitled goal")
                incomplete.append((gid, title, unmet))

        if not incomplete:
            emit_hook_output({"decision": "allow"})
            return

        token_payload = {
            "conversationId": conv_id,
            "incomplete": sorted(
                (gid, sorted(unmet)) for gid, _title, unmet in incomplete
            ),
        }
        gate_token = text_hash(
            json.dumps(token_payload, sort_keys=True, separators=(",", ":"))
        )

        state = load_scratch_state(hook_input)
        fired_raw = state.get("fired_stop_gate_tokens")
        fired: list[str] = list(fired_raw) if isinstance(fired_raw, list) else []

        if gate_token in fired:
            emit_hook_output({"decision": "allow"})
            return

        fired.append(gate_token)
        state["fired_stop_gate_tokens"] = fired[-50:]
        save_scratch_state(hook_input, state)

        summaries: list[str] = []
        for _gid, title, unmet in incomplete[:3]:
            crit_str = ", ".join(truncate_text(c, 80) for c in unmet[:3])
            summaries.append(f"{truncate_text(title, 60)} [{crit_str}]")

        reason = truncate_text(
            "AGI Metacognitive Gate: active goal(s) still have unverified acceptance criteria: "
            + "; ".join(summaries),
            600,
        )
        emit_hook_output({"decision": "continue", "reason": reason})
    except Exception:
        emit_hook_output({"decision": "allow"})


if __name__ == "__main__":
    main()
