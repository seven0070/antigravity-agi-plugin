#!/usr/bin/env python3
"""Antigravity PreInvocation hook: debounced semantic recall & active goal injection."""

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
    truncate_text,
)

MAX_RECALL_CHARS = 1500
OPEN_TAG = "<AGI_MEMORY_RECALL>"
CLOSE_TAG = "</AGI_MEMORY_RECALL>"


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


def _load_active_goals(store: Any, workspace: str, conv_id: str) -> list[dict[str, Any]]:
    try:
        from core.goals import GoalEngine

        engine = GoalEngine(store)
        goals: list[dict[str, Any]] = []
        seen: set[str] = set()
        if conv_id:
            for g in _flatten_goals(engine.get_goal_tree(conversation_id=conv_id, include_done=False)):
                gid = str(g.get("id") or "")
                if gid and gid not in seen and g.get("status") in ("active", "verifying"):
                    goals.append(g)
                    seen.add(gid)
        for g in _flatten_goals(engine.get_goal_tree(workspace=workspace, include_done=False)):
            gid = str(g.get("id") or "")
            if gid and gid not in seen and g.get("status") in ("active", "verifying"):
                goals.append(g)
                seen.add(gid)
        return goals[:3]
    except Exception:
        return []


def _format_recall_message(
    memories: list[dict[str, Any]],
    goals: list[dict[str, Any]],
) -> str:
    lines: list[str] = [OPEN_TAG]
    if memories:
        lines.append("Relevant memories:")
        for mem in memories[:4]:
            tier = str(mem.get("tier") or "mem")
            title = truncate_text(mem.get("title") or "untitled", 60)
            content = truncate_text(mem.get("content") or "", 150)
            lines.append(f"- [{tier}] {title}: {content}")
    if goals:
        lines.append("Active goals:")
        for goal in goals[:3]:
            status = str(goal.get("status") or "active")
            title = truncate_text(goal.get("title") or "untitled", 70)
            unmet = goal.get("unmet_criteria")
            if isinstance(unmet, list) and unmet:
                criteria_preview = truncate_text(", ".join(str(x) for x in unmet[:2]), 100)
                lines.append(f"- [{status}] {title} | unmet: {criteria_preview}")
            else:
                lines.append(f"- [{status}] {title}")
    lines.append(CLOSE_TAG)

    body = "\n".join(lines)
    if len(body) <= MAX_RECALL_CHARS:
        return body

    reserve = len(CLOSE_TAG) + 5
    trimmed = body[: MAX_RECALL_CHARS - reserve].rstrip()
    return f"{trimmed}\n...\n{CLOSE_TAG}"


def main() -> None:
    hook_input, valid = read_hook_input_with_status()
    if not valid:
        emit_hook_output({})
        return

    inv_num = hook_input.get("invocationNum", 0)
    if isinstance(inv_num, bool) or not isinstance(inv_num, int) or inv_num > 0:
        emit_hook_output({})
        return

    raw_prompt = hook_input.get("lastUserInput")
    prompt = raw_prompt.strip() if isinstance(raw_prompt, str) else ""
    if not prompt:
        emit_hook_output({})
        return

    prompt_digest = text_hash(prompt)
    state = load_scratch_state(hook_input)
    if state.get("last_recalled_prompt_hash") == prompt_digest:
        emit_hook_output({})
        return

    try:
        from core.memory import MemoryEngine
        from core.store import CognitiveStore

        workspace = derive_workspace_key(hook_input)
        conv_id = str(hook_input.get("conversationId") or "").strip()
        store = CognitiveStore()

        memories = MemoryEngine(store).recall(prompt, workspace=workspace, limit=4)
        goals = _load_active_goals(store, workspace, conv_id)

        if not memories and not goals:
            emit_hook_output({})
            return

        state["last_recalled_prompt_hash"] = prompt_digest
        save_scratch_state(hook_input, state)

        recall_msg = _format_recall_message(memories, goals)
        emit_hook_output(
            {
                "injectSteps": [
                    {
                        "systemMessage": {
                            "systemMessage": recall_msg,
                        }
                    }
                ],
                "terminationBehavior": "",
            }
        )
    except Exception:
        emit_hook_output({})


if __name__ == "__main__":
    main()
