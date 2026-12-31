#!/usr/bin/env python3
"""Antigravity SessionStart hook: boots compact AGI Cognitive OS context."""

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
    read_hook_input_with_status,
    truncate_text,
)

MAX_BOOT_CHARS = 1500
OPEN_TAG = "<AGI_COGNITIVE_OS_BOOT>"
CLOSE_TAG = "</AGI_COGNITIVE_OS_BOOT>"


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


def _load_top_memories(store: Any, workspace: str) -> list[dict[str, Any]]:
    try:
        from core.memory import MemoryEngine

        engine = MemoryEngine(store)
        candidates = engine.recent(
            workspace=workspace,
            tiers=["semantic", "procedural"],
            limit=20,
            include_global=True,
        )
        candidates.sort(
            key=lambda m: (
                float(m.get("importance", 0.0)),
                int(m.get("access_count", 0)),
                str(m.get("updated_at", "")),
            ),
            reverse=True,
        )
        return candidates[:5]
    except Exception:
        try:
            with store.transaction() as conn:
                rows = conn.execute(
                    """
                    SELECT id, tier, title, content, importance, access_count, updated_at
                    FROM memories
                    WHERE superseded_by IS NULL
                      AND tier IN ('semantic', 'procedural')
                      AND (workspace = ? OR workspace = 'global')
                    ORDER BY importance DESC, access_count DESC, updated_at DESC
                    LIMIT 5
                    """,
                    (workspace,),
                ).fetchall()
                return [dict(r) for r in rows]
        except Exception:
            return []


def _load_active_goals(store: Any, workspace: str, conv_id: str) -> list[dict[str, Any]]:
    try:
        from core.goals import GoalEngine

        engine = GoalEngine(store)
        tree = engine.get_goal_tree(workspace=workspace, include_done=False)
        flat = _flatten_goals(tree)
        if conv_id:
            conv_tree = engine.get_goal_tree(conversation_id=conv_id, include_done=False)
            seen = {g.get("id") for g in flat}
            for g in _flatten_goals(conv_tree):
                if g.get("id") not in seen:
                    flat.append(g)
                    seen.add(g.get("id"))
        return [g for g in flat if g.get("status") in ("active", "verifying", "blocked", "pending")]
    except Exception:
        try:
            with store.transaction() as conn:
                rows = conn.execute(
                    """
                    SELECT id, title, status, priority
                    FROM goals
                    WHERE status IN ('active', 'verifying', 'blocked', 'pending')
                      AND (workspace = ? OR workspace = 'global' OR (? != '' AND conversation_id = ?))
                    ORDER BY priority DESC, created_at ASC
                    LIMIT 10
                    """,
                    (workspace, conv_id, conv_id),
                ).fetchall()
                return [dict(r) for r in rows]
        except Exception:
            return []


def _count_contradictions(store: Any, workspace: str) -> int:
    try:
        from core.graph import KnowledgeGraph

        return len(KnowledgeGraph(store).find_contradictions(workspace=workspace))
    except Exception:
        try:
            with store.transaction() as conn:
                row = conn.execute(
                    """
                    SELECT COUNT(*) AS c FROM kg_edges
                    WHERE relation = 'contradicts'
                      AND (workspace = ? OR workspace = 'global')
                    """,
                    (workspace,),
                ).fetchone()
                return int(row["c"]) if row else 0
        except Exception:
            return 0


def _count_evolved_skills(store: Any) -> int:
    try:
        from core.evolution import SkillEvolutionEngine

        return len(SkillEvolutionEngine(store).list_skills(status="promoted"))
    except Exception:
        try:
            with store.transaction() as conn:
                row = conn.execute(
                    "SELECT COUNT(*) AS c FROM evolved_skills WHERE status = 'promoted'"
                ).fetchone()
                return int(row["c"]) if row else 0
        except Exception:
            return 0


def _build_boot_message(
    workspace: str,
    memories: list[dict[str, Any]],
    goals: list[dict[str, Any]],
    contradictions_count: int,
    evolved_skills_count: int,
) -> str:
    lines: list[str] = [
        OPEN_TAG,
        (
            f"Workspace: {truncate_text(workspace, 80)} | "
            f"Active goals: {len(goals)} | "
            f"Open contradictions: {contradictions_count} | "
            f"Evolved skills: {evolved_skills_count}"
        ),
    ]

    if memories:
        lines.append("Top semantic/procedural memories:")
        for mem in memories[:5]:
            tier = str(mem.get("tier") or "mem")[:4]
            title = truncate_text(mem.get("title") or "untitled", 60)
            snippet = truncate_text(mem.get("content") or "", 110)
            lines.append(f"- [{tier}] {title}: {snippet}")

    if goals:
        lines.append("Active goals:")
        for goal in goals[:3]:
            status = str(goal.get("status") or "active")
            title = truncate_text(goal.get("title") or "untitled", 70)
            unmet = goal.get("unmet_criteria")
            suffix = f" ({len(unmet)} unmet)" if isinstance(unmet, list) and unmet else ""
            lines.append(f"- [{status}] {title}{suffix}")

    lines.append(
        "Cognitive OS active: recall/store persistent memory, track goal criteria, and verify claims before finishing."
    )
    lines.append(CLOSE_TAG)

    body = "\n".join(lines)
    if len(body) <= MAX_BOOT_CHARS:
        return body

    # Enforce strict <= 1500 char ceiling while preserving the closing tag.
    reserve = len(CLOSE_TAG) + 5  # "\n...\n" + CLOSE_TAG
    trimmed = body[: MAX_BOOT_CHARS - reserve].rstrip()
    return f"{trimmed}\n...\n{CLOSE_TAG}"


def main() -> None:
    hook_input, valid = read_hook_input_with_status()
    if not valid:
        emit_hook_output({})
        return

    try:
        from core.store import CognitiveStore

        workspace = derive_workspace_key(hook_input)
        conv_id = str(hook_input.get("conversationId") or "").strip()
        store = CognitiveStore()

        memories = _load_top_memories(store, workspace)
        goals = _load_active_goals(store, workspace, conv_id)
        contradictions_count = _count_contradictions(store, workspace)
        evolved_skills_count = _count_evolved_skills(store)

        boot_msg = _build_boot_message(
            workspace=workspace,
            memories=memories,
            goals=goals,
            contradictions_count=contradictions_count,
            evolved_skills_count=evolved_skills_count,
        )
        emit_hook_output(
            {
                "injectSteps": [
                    {
                        "systemMessage": {
                            "systemMessage": boot_msg,
                        }
                    }
                ]
            }
        )
    except Exception:
        emit_hook_output({})


if __name__ == "__main__":
    main()
