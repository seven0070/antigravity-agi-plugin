"""Metacognitive goal DAG and Bayesian hypothesis tracking engine."""

from __future__ import annotations

import json
import sqlite3
from typing import Any

from core.store import CognitiveStore, new_id, now_iso

VALID_GOAL_STATUSES: tuple[str, ...] = (
    "pending",
    "active",
    "blocked",
    "verifying",
    "done",
    "failed",
)

VALID_HYPOTHESIS_STATUSES: tuple[str, ...] = (
    "open",
    "supported",
    "refuted",
)


def _clamp(value: float, low: float, high: float) -> float:
    return max(low, min(high, float(value)))


def _normalize_criteria(acceptance_criteria: Any) -> list[dict[str, Any]]:
    """Normalize criteria items (strings or dicts) into [{"text": str, "done": bool}]."""
    if acceptance_criteria is None:
        return []
    if not isinstance(acceptance_criteria, (list, tuple)):
        raise ValueError("acceptance_criteria must be a list of strings or dicts")

    normalized: list[dict[str, Any]] = []
    for item in acceptance_criteria:
        if isinstance(item, str):
            text = item.strip()
            if not text:
                continue
            normalized.append({"text": text, "done": False})
        elif isinstance(item, dict):
            text = str(item.get("text", "")).strip()
            if not text:
                raise ValueError("Acceptance criterion dict must have a non-empty 'text'")
            normalized.append({"text": text, "done": bool(item.get("done", False))})
        else:
            raise ValueError(f"Unsupported acceptance criterion item: {type(item).__name__}")
    return normalized


def _normalize_str_list(items: Any, field_name: str) -> list[str]:
    if items is None:
        return []
    if not isinstance(items, (list, tuple)):
        raise ValueError(f"{field_name} must be a list of strings")
    result: list[str] = []
    seen: set[str] = set()
    for item in items:
        text = str(item).strip()
        if text and text not in seen:
            seen.add(text)
            result.append(text)
    return result


def _row_to_goal(row: sqlite3.Row) -> dict[str, Any]:
    criteria = json.loads(row["acceptance_criteria_json"] or "[]")
    depends_on = json.loads(row["depends_on_json"] or "[]")
    unmet_criteria = [c["text"] for c in criteria if not c.get("done", False)]
    return {
        "id": row["id"],
        "parent_id": row["parent_id"],
        "workspace": row["workspace"],
        "conversation_id": row["conversation_id"],
        "title": row["title"],
        "description": row["description"],
        "acceptance_criteria": criteria,
        "unmet_criteria": unmet_criteria,
        "verification_command": row["verification_command"],
        "status": row["status"],
        "priority": row["priority"],
        "confidence": row["confidence"],
        "depends_on": depends_on,
        "notes": row["notes"],
        "created_at": row["created_at"],
        "updated_at": row["updated_at"],
    }


def _row_to_hypothesis(row: sqlite3.Row) -> dict[str, Any]:
    return {
        "id": row["id"],
        "goal_id": row["goal_id"],
        "workspace": row["workspace"],
        "statement": row["statement"],
        "predictions": json.loads(row["predictions_json"] or "[]"),
        "falsification_test": row["falsification_test"],
        "status": row["status"],
        "confidence": row["confidence"],
        "evidence": json.loads(row["evidence_json"] or "[]"),
        "created_at": row["created_at"],
        "updated_at": row["updated_at"],
    }


def _hypothesis_status_for_confidence(confidence: float) -> str:
    if confidence >= 0.85:
        return "supported"
    if confidence <= 0.15:
        return "refuted"
    return "open"


class GoalEngine:
    """Manages hierarchical goal DAGs with dependency/criteria gates and hypotheses."""

    def __init__(self, store: CognitiveStore) -> None:
        self.store = store

    def create_goal(
        self,
        title: str,
        *,
        description: str = "",
        acceptance_criteria: list[str | dict[str, Any]] | None = None,
        verification_command: str | None = None,
        parent_id: str | None = None,
        depends_on: list[str] | None = None,
        workspace: str = "global",
        conversation_id: str | None = None,
        priority: int = 5,
        status: str = "active",
    ) -> dict[str, Any]:
        """Create a new goal node in the persistent goal DAG."""
        clean_title = str(title).strip()
        if not clean_title:
            raise ValueError("Goal title must be non-empty")
        if status not in VALID_GOAL_STATUSES:
            raise ValueError(
                f"Invalid goal status {status!r}; expected one of {VALID_GOAL_STATUSES}"
            )

        criteria = _normalize_criteria(acceptance_criteria)
        deps = _normalize_str_list(depends_on, "depends_on")
        goal_id = new_id("goal")
        ts = now_iso()

        with self.store.transaction() as conn:
            if parent_id is not None:
                parent_row = conn.execute(
                    "SELECT id FROM goals WHERE id = ?", (parent_id,)
                ).fetchone()
                if parent_row is None:
                    raise ValueError(f"Parent goal not found: {parent_id}")

            conn.execute(
                """
                INSERT INTO goals (
                    id, parent_id, workspace, conversation_id, title, description,
                    acceptance_criteria_json, verification_command, status, priority,
                    confidence, depends_on_json, notes, created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    goal_id,
                    parent_id,
                    (workspace or "global").strip() or "global",
                    conversation_id,
                    clean_title,
                    str(description or ""),
                    json.dumps(criteria),
                    verification_command,
                    status,
                    int(priority),
                    0.5,
                    json.dumps(deps),
                    "",
                    ts,
                    ts,
                ),
            )
            row = conn.execute("SELECT * FROM goals WHERE id = ?", (goal_id,)).fetchone()

        return _row_to_goal(row)

    def get_goal(self, goal_id: str) -> dict[str, Any] | None:
        """Fetch a single goal by ID, or None if not found."""
        conn = self.store.connect()
        try:
            row = conn.execute("SELECT * FROM goals WHERE id = ?", (goal_id,)).fetchone()
            return _row_to_goal(row) if row is not None else None
        finally:
            conn.close()

    def update_goal(
        self,
        goal_id: str,
        *,
        status: str | None = None,
        confidence: float | None = None,
        criteria_updates: list[dict[str, Any]] | None = None,
        notes: str | None = None,
        force: bool = False,
    ) -> dict[str, Any]:
        """Update goal state, enforcing dependency and acceptance criteria gates on 'done'."""
        if status is not None and status not in VALID_GOAL_STATUSES:
            raise ValueError(
                f"Invalid goal status {status!r}; expected one of {VALID_GOAL_STATUSES}"
            )

        with self.store.transaction() as conn:
            row = conn.execute("SELECT * FROM goals WHERE id = ?", (goal_id,)).fetchone()
            if row is None:
                raise ValueError(f"Goal not found: {goal_id}")

            criteria: list[dict[str, Any]] = json.loads(
                row["acceptance_criteria_json"] or "[]"
            )
            depends_on: list[str] = json.loads(row["depends_on_json"] or "[]")

            if criteria_updates:
                for update in criteria_updates:
                    if not isinstance(update, dict):
                        raise ValueError("Each item in criteria_updates must be a dict")
                    if "done" not in update:
                        raise ValueError("Each criteria_updates item requires 'done'")
                    done_val = bool(update["done"])

                    if "index" in update and update["index"] is not None:
                        idx = int(update["index"])
                        if idx < 0 or idx >= len(criteria):
                            raise ValueError(
                                f"Acceptance criterion index {idx} out of range (0..{len(criteria) - 1})"
                            )
                        criteria[idx]["done"] = done_val
                    elif "text" in update and update["text"] is not None:
                        target_text = str(update["text"]).strip()
                        matched_idx: int | None = None
                        for i, c in enumerate(criteria):
                            if c["text"] == target_text:
                                matched_idx = i
                                break
                        if matched_idx is None:
                            lower_target = target_text.lower()
                            for i, c in enumerate(criteria):
                                if c["text"].lower() == lower_target:
                                    matched_idx = i
                                    break
                        if matched_idx is None:
                            raise ValueError(
                                f"Acceptance criterion not found: {target_text!r}"
                            )
                        criteria[matched_idx]["done"] = done_val
                    else:
                        raise ValueError(
                            "Each criteria_updates item must specify 'index' or 'text'"
                        )

            new_status = status if status is not None else row["status"]
            if new_status == "done" and not force:
                unmet_deps: list[str] = []
                if depends_on:
                    placeholders = ",".join("?" for _ in depends_on)
                    dep_rows = conn.execute(
                        f"SELECT id, title, status FROM goals WHERE id IN ({placeholders})",
                        tuple(depends_on),
                    ).fetchall()
                    dep_map = {r["id"]: r for r in dep_rows}
                    for dep_id in depends_on:
                        dep = dep_map.get(dep_id)
                        if dep is None:
                            unmet_deps.append(f"{dep_id} (missing)")
                        elif dep["status"] != "done":
                            unmet_deps.append(
                                f"{dep_id} [{dep['title']}] (status={dep['status']})"
                            )

                unmet_crit = [c["text"] for c in criteria if not c.get("done", False)]

                if unmet_deps or unmet_crit:
                    reasons: list[str] = []
                    if unmet_deps:
                        reasons.append("unmet dependencies: " + "; ".join(unmet_deps))
                    if unmet_crit:
                        reasons.append(
                            "unmet acceptance criteria: " + "; ".join(unmet_crit)
                        )
                    raise ValueError(
                        f"Cannot mark goal {goal_id!r} as done: " + " | ".join(reasons)
                    )

            new_confidence = (
                _clamp(confidence, 0.0, 1.0)
                if confidence is not None
                else row["confidence"]
            )
            new_notes = str(notes) if notes is not None else row["notes"]
            ts = now_iso()

            conn.execute(
                """
                UPDATE goals
                SET status = ?,
                    confidence = ?,
                    acceptance_criteria_json = ?,
                    notes = ?,
                    updated_at = ?
                WHERE id = ?
                """,
                (
                    new_status,
                    new_confidence,
                    json.dumps(criteria),
                    new_notes,
                    ts,
                    goal_id,
                ),
            )
            updated = conn.execute("SELECT * FROM goals WHERE id = ?", (goal_id,)).fetchone()

        return _row_to_goal(updated)

    def get_goal_tree(
        self,
        *,
        workspace: str | None = None,
        conversation_id: str | None = None,
        include_done: bool = False,
    ) -> list[dict[str, Any]]:
        """Return goals organized as nested trees ordered by priority DESC, created_at ASC."""
        clauses: list[str] = []
        params: list[Any] = []

        if workspace is not None:
            clauses.append("workspace = ?")
            params.append(workspace)
        if conversation_id is not None:
            clauses.append("conversation_id = ?")
            params.append(conversation_id)
        if not include_done:
            clauses.append("status != 'done'")

        where_sql = f"WHERE {' AND '.join(clauses)}" if clauses else ""
        sql = f"SELECT * FROM goals {where_sql} ORDER BY priority DESC, created_at ASC"

        conn = self.store.connect()
        try:
            rows = conn.execute(sql, tuple(params)).fetchall()
        finally:
            conn.close()

        nodes: list[dict[str, Any]] = []
        by_id: dict[str, dict[str, Any]] = {}
        for row in rows:
            goal = _row_to_goal(row)
            goal["children"] = []
            nodes.append(goal)
            by_id[goal["id"]] = goal

        roots: list[dict[str, Any]] = []
        for goal in nodes:
            parent_id = goal["parent_id"]
            if parent_id and parent_id in by_id and parent_id != goal["id"]:
                by_id[parent_id]["children"].append(goal)
            else:
                roots.append(goal)

        return roots

    def record_hypothesis(
        self,
        statement: str,
        *,
        goal_id: str | None = None,
        workspace: str = "global",
        predictions: list[str] | None = None,
        falsification_test: str = "",
        confidence: float = 0.5,
    ) -> dict[str, Any]:
        """Record a falsifiable hypothesis optionally linked to a goal."""
        clean_statement = str(statement).strip()
        if not clean_statement:
            raise ValueError("Hypothesis statement must be non-empty")

        bounded_conf = _clamp(confidence, 0.01, 0.99)
        status = _hypothesis_status_for_confidence(bounded_conf)
        preds = _normalize_str_list(predictions, "predictions")
        hyp_id = new_id("hyp")
        ts = now_iso()

        with self.store.transaction() as conn:
            if goal_id is not None:
                goal_row = conn.execute(
                    "SELECT id FROM goals WHERE id = ?", (goal_id,)
                ).fetchone()
                if goal_row is None:
                    raise ValueError(f"Linked goal not found: {goal_id}")

            conn.execute(
                """
                INSERT INTO hypotheses (
                    id, goal_id, workspace, statement, predictions_json,
                    falsification_test, status, confidence, evidence_json,
                    created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    hyp_id,
                    goal_id,
                    (workspace or "global").strip() or "global",
                    clean_statement,
                    json.dumps(preds),
                    str(falsification_test or ""),
                    status,
                    bounded_conf,
                    "[]",
                    ts,
                    ts,
                ),
            )
            row = conn.execute(
                "SELECT * FROM hypotheses WHERE id = ?", (hyp_id,)
            ).fetchone()

        return _row_to_hypothesis(row)

    def evaluate_hypothesis(
        self,
        hypothesis_id: str,
        *,
        evidence: str,
        supports: bool,
        confidence_delta: float = 0.2,
    ) -> dict[str, Any]:
        """Update a hypothesis with new evidence and Bayesian-style bounded confidence."""
        clean_evidence = str(evidence).strip()
        if not clean_evidence:
            raise ValueError("Evidence must be non-empty")

        delta = abs(float(confidence_delta))
        ts = now_iso()

        with self.store.transaction() as conn:
            row = conn.execute(
                "SELECT * FROM hypotheses WHERE id = ?", (hypothesis_id,)
            ).fetchone()
            if row is None:
                raise ValueError(f"Hypothesis not found: {hypothesis_id}")

            evidence_log: list[dict[str, Any]] = json.loads(row["evidence_json"] or "[]")
            evidence_log.append(
                {
                    "timestamp": ts,
                    "evidence": clean_evidence,
                    "supports": bool(supports),
                }
            )

            current_conf = float(row["confidence"])
            updated_conf = current_conf + delta if supports else current_conf - delta
            bounded_conf = round(_clamp(updated_conf, 0.01, 0.99), 6)
            new_status = _hypothesis_status_for_confidence(bounded_conf)

            conn.execute(
                """
                UPDATE hypotheses
                SET confidence = ?,
                    status = ?,
                    evidence_json = ?,
                    updated_at = ?
                WHERE id = ?
                """,
                (
                    bounded_conf,
                    new_status,
                    json.dumps(evidence_log),
                    ts,
                    hypothesis_id,
                ),
            )
            updated = conn.execute(
                "SELECT * FROM hypotheses WHERE id = ?", (hypothesis_id,)
            ).fetchone()

        return _row_to_hypothesis(updated)

    def list_hypotheses(
        self,
        *,
        workspace: str | None = None,
        goal_id: str | None = None,
        status: str | None = None,
    ) -> list[dict[str, Any]]:
        """List hypotheses filtered by workspace, goal_id, or status."""
        if status is not None and status not in VALID_HYPOTHESIS_STATUSES:
            raise ValueError(
                f"Invalid hypothesis status {status!r}; expected one of {VALID_HYPOTHESIS_STATUSES}"
            )
        clauses: list[str] = []
        params: list[Any] = []
        if workspace is not None:
            clauses.append("workspace = ?")
            params.append(workspace)
        if goal_id is not None:
            clauses.append("goal_id = ?")
            params.append(goal_id)
        if status is not None:
            clauses.append("status = ?")
            params.append(status)

        where_sql = f"WHERE {' AND '.join(clauses)}" if clauses else ""
        sql = f"SELECT * FROM hypotheses {where_sql} ORDER BY updated_at DESC"

        conn = self.store.connect()
        try:
            rows = conn.execute(sql, tuple(params)).fetchall()
        finally:
            conn.close()
        return [_row_to_hypothesis(r) for r in rows]
