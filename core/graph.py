"""Typed Knowledge Graph with canonical entity resolution, BFS traversal, and contradiction detection."""

from __future__ import annotations

import json
import re
import sqlite3
from collections import deque
from typing import Any, Iterable

from .store import CognitiveStore, new_id, now_iso

_WHITESPACE_RE = re.compile(r"\s+")
_TOKEN_RE = re.compile(r"[^\W_]+", flags=re.UNICODE)

_CONTRADICTION_RELATIONS: frozenset[str] = frozenset(
    {"contradicts", "conflicts_with", "opposes", "incompatible_with"}
)

_STOPWORDS: frozenset[str] = frozenset(
    {
        "a",
        "an",
        "and",
        "are",
        "as",
        "at",
        "be",
        "by",
        "for",
        "from",
        "has",
        "have",
        "in",
        "is",
        "it",
        "its",
        "of",
        "on",
        "or",
        "that",
        "the",
        "to",
        "was",
        "were",
        "will",
        "with",
        "should",
        "must",
        "can",
        "we",
        "use",
    }
)

_NEGATION_PHRASES: tuple[str, ...] = (
    "no longer",
    "must not",
    "should not",
    "do not",
    "does not",
    "did not",
    "is not",
    "are not",
    "cannot",
    "can't",
    "don't",
    "doesn't",
    "isn't",
    "aren't",
    "won't",
    "never",
    "avoid",
    "forbidden",
    "prohibited",
    "disabled",
    "disable",
    "deprecated",
    "unsafe",
    "incompatible",
    "unsupported",
)

_NEGATION_TOKENS: frozenset[str] = frozenset(
    {
        "not",
        "no",
        "never",
        "cannot",
        "avoid",
        "disable",
        "disabled",
        "deprecated",
        "forbidden",
        "prohibited",
        "unsafe",
        "incompatible",
        "unsupported",
        "false",
        "off",
    }
)

_ANTONYM_PAIRS: tuple[tuple[frozenset[str], frozenset[str]], ...] = (
    (frozenset({"enable", "enabled", "on"}), frozenset({"disable", "disabled", "off"})),
    (frozenset({"always", "mandatory", "required"}), frozenset({"never", "optional", "forbidden", "prohibited"})),
    (frozenset({"allow", "allowed", "permit", "permitted"}), frozenset({"deny", "denied", "forbid", "forbidden", "prohibited"})),
    (frozenset({"true"}), frozenset({"false"})),
    (frozenset({"safe", "recommended"}), frozenset({"unsafe", "deprecated", "avoid"})),
    (frozenset({"supported", "compatible"}), frozenset({"unsupported", "incompatible"})),
    (frozenset({"sync", "synchronous"}), frozenset({"async", "asynchronous"})),
    (frozenset({"mutable"}), frozenset({"immutable"})),
    (frozenset({"public"}), frozenset({"private"})),
)


def _canonical_key(name: str) -> str:
    return _WHITESPACE_RE.sub(" ", name.strip().lower())


def _normalize_relation(relation: str) -> str:
    return _WHITESPACE_RE.sub("_", relation.strip().lower())


def _clamp01(value: float) -> float:
    return max(0.0, min(1.0, float(value)))


def _tokenize(text: str) -> list[str]:
    return [t.lower() for t in _TOKEN_RE.findall(text or "")]


def _content_tokens(text: str) -> set[str]:
    return {
        t
        for t in _tokenize(text)
        if len(t) >= 2 and t not in _STOPWORDS and t not in _NEGATION_TOKENS
    }


def _has_negation(text: str) -> bool:
    low = (text or "").lower()
    if any(phrase in low for phrase in _NEGATION_PHRASES):
        return True
    toks = set(_tokenize(low))
    return bool(toks & _NEGATION_TOKENS)


def _detect_antonym_conflict(text_a: str, text_b: str) -> str | None:
    toks_a = set(_tokenize(text_a))
    toks_b = set(_tokenize(text_b))
    for pos_set, neg_set in _ANTONYM_PAIRS:
        a_pos, a_neg = bool(toks_a & pos_set), bool(toks_a & neg_set)
        b_pos, b_neg = bool(toks_b & pos_set), bool(toks_b & neg_set)
        if (a_pos and not a_neg and b_neg and not b_pos) or (
            a_neg and not a_pos and b_pos and not b_neg
        ):
            left = sorted((toks_a & (pos_set | neg_set)))[0]
            right = sorted((toks_b & (pos_set | neg_set)))[0]
            return f"opposing terms '{left}' vs '{right}'"
    return None


def _row_to_node(row: sqlite3.Row) -> dict[str, Any]:
    try:
        attrs = json.loads(row["attributes_json"])
        if not isinstance(attrs, dict):
            attrs = {}
    except (ValueError, TypeError):
        attrs = {}
    return {
        "id": row["id"],
        "workspace": row["workspace"],
        "kind": row["kind"],
        "name": row["name"],
        "canonical_key": row["canonical_key"],
        "attributes": attrs,
        "confidence": float(row["confidence"]),
        "created_at": row["created_at"],
        "updated_at": row["updated_at"],
    }


def _row_to_edge(row: sqlite3.Row) -> dict[str, Any]:
    return {
        "id": row["id"],
        "workspace": row["workspace"],
        "src_id": row["src_id"],
        "relation": row["relation"],
        "dst_id": row["dst_id"],
        "weight": float(row["weight"]),
        "evidence": row["evidence"],
        "created_at": row["created_at"],
        "updated_at": row["updated_at"],
    }


class KnowledgeGraph:
    """SQLite-backed typed entity-relation knowledge graph."""

    def __init__(self, store: CognitiveStore) -> None:
        self.store = store

    def _upsert_node_in_tx(
        self,
        conn: sqlite3.Connection,
        kind: str,
        name: str,
        *,
        workspace: str = "global",
        attributes: dict[str, Any] | None = None,
        confidence: float = 0.8,
    ) -> dict[str, Any]:
        norm_kind = str(kind).strip().lower()
        norm_name = str(name).strip()
        if not norm_kind:
            raise ValueError("Node kind must be non-empty")
        if not norm_name:
            raise ValueError("Node name must be non-empty")

        norm_ws = (str(workspace).strip() if workspace is not None else "") or "global"
        ckey = _canonical_key(norm_name)
        norm_conf = _clamp01(confidence)
        incoming_attrs = dict(attributes) if attributes else {}
        ts = now_iso()

        existing = conn.execute(
            """
            SELECT * FROM kg_nodes
            WHERE workspace = ? AND kind = ? AND canonical_key = ?
            """,
            (norm_ws, norm_kind, ckey),
        ).fetchone()

        if existing is not None:
            try:
                current_attrs = json.loads(existing["attributes_json"])
                if not isinstance(current_attrs, dict):
                    current_attrs = {}
            except (ValueError, TypeError):
                current_attrs = {}
            merged_attrs = {**current_attrs, **incoming_attrs}
            conn.execute(
                """
                UPDATE kg_nodes
                SET name = ?,
                    attributes_json = ?,
                    confidence = ?,
                    updated_at = ?
                WHERE id = ?
                """,
                (norm_name, json.dumps(merged_attrs), norm_conf, ts, existing["id"]),
            )
            return {
                "id": existing["id"],
                "workspace": norm_ws,
                "kind": norm_kind,
                "name": norm_name,
                "canonical_key": ckey,
                "attributes": merged_attrs,
                "confidence": norm_conf,
                "created_at": existing["created_at"],
                "updated_at": ts,
            }

        node_id = new_id("node")
        conn.execute(
            """
            INSERT INTO kg_nodes (
                id, workspace, kind, name, canonical_key,
                attributes_json, confidence, created_at, updated_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                node_id,
                norm_ws,
                norm_kind,
                norm_name,
                ckey,
                json.dumps(incoming_attrs),
                norm_conf,
                ts,
                ts,
            ),
        )
        return {
            "id": node_id,
            "workspace": norm_ws,
            "kind": norm_kind,
            "name": norm_name,
            "canonical_key": ckey,
            "attributes": incoming_attrs,
            "confidence": norm_conf,
            "created_at": ts,
            "updated_at": ts,
        }

    def upsert_node(
        self,
        kind: str,
        name: str,
        *,
        workspace: str = "global",
        attributes: dict[str, Any] | None = None,
        confidence: float = 0.8,
    ) -> dict[str, Any]:
        """Insert or update a knowledge graph node, merging attributes on update."""
        with self.store.transaction() as conn:
            return self._upsert_node_in_tx(
                conn,
                kind,
                name,
                workspace=workspace,
                attributes=attributes,
                confidence=confidence,
            )

    def upsert_edge(
        self,
        src_name: str,
        src_kind: str,
        relation: str,
        dst_name: str,
        dst_kind: str,
        *,
        workspace: str = "global",
        weight: float = 1.0,
        evidence: str = "",
    ) -> dict[str, Any]:
        """Auto-upsert source and destination nodes and insert or update a typed edge."""
        norm_rel = _normalize_relation(relation)
        if not norm_rel:
            raise ValueError("Edge relation must be non-empty")
        norm_ws = (str(workspace).strip() if workspace is not None else "") or "global"
        norm_weight = max(0.0, float(weight))
        norm_evidence = str(evidence or "").strip()
        ts = now_iso()

        with self.store.transaction() as conn:
            src_node = self._upsert_node_in_tx(conn, src_kind, src_name, workspace=norm_ws)
            dst_node = self._upsert_node_in_tx(conn, dst_kind, dst_name, workspace=norm_ws)

            existing = conn.execute(
                """
                SELECT * FROM kg_edges
                WHERE workspace = ? AND src_id = ? AND relation = ? AND dst_id = ?
                """,
                (norm_ws, src_node["id"], norm_rel, dst_node["id"]),
            ).fetchone()

            if existing is not None:
                prev_ev = str(existing["evidence"] or "").strip()
                if norm_evidence and norm_evidence not in prev_ev:
                    combined_ev = f"{prev_ev}; {norm_evidence}" if prev_ev else norm_evidence
                else:
                    combined_ev = prev_ev

                conn.execute(
                    """
                    UPDATE kg_edges
                    SET weight = ?, evidence = ?, updated_at = ?
                    WHERE id = ?
                    """,
                    (norm_weight, combined_ev, ts, existing["id"]),
                )
                edge_id = existing["id"]
                created_at = existing["created_at"]
            else:
                edge_id = new_id("edge")
                created_at = ts
                combined_ev = norm_evidence
                conn.execute(
                    """
                    INSERT INTO kg_edges (
                        id, workspace, src_id, relation, dst_id,
                        weight, evidence, created_at, updated_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        edge_id,
                        norm_ws,
                        src_node["id"],
                        norm_rel,
                        dst_node["id"],
                        norm_weight,
                        combined_ev,
                        ts,
                        ts,
                    ),
                )

        return {
            "id": edge_id,
            "workspace": norm_ws,
            "src_id": src_node["id"],
            "src_name": src_node["name"],
            "src_kind": src_node["kind"],
            "relation": norm_rel,
            "dst_id": dst_node["id"],
            "dst_name": dst_node["name"],
            "dst_kind": dst_node["kind"],
            "weight": norm_weight,
            "evidence": combined_ev,
            "created_at": created_at,
            "updated_at": ts,
        }

    def query_neighborhood(
        self,
        entity_name: str,
        *,
        workspace: str | None = None,
        max_hops: int = 2,
        relation_filter: str | Iterable[str] | None = None,
        limit: int = 25,
    ) -> dict[str, Any]:
        """BFS neighborhood traversal around an entity returning {root, nodes, edges, paths}."""
        ckey = _canonical_key(entity_name or "")
        if not ckey or limit <= 0:
            return {"root": None, "nodes": [], "edges": [], "paths": []}

        rel_filter: set[str] | None = None
        if isinstance(relation_filter, str):
            if relation_filter.strip():
                rel_filter = {_normalize_relation(relation_filter)}
        elif relation_filter is not None:
            rel_filter = {
                _normalize_relation(r) for r in relation_filter if str(r).strip()
            } or None

        ws_filter = workspace.strip() if workspace is not None and workspace.strip() else None

        conn = self.store.connect()
        try:
            # Resolve root node (exact workspace first, then global fallback)
            if ws_filter:
                root_row = conn.execute(
                    """
                    SELECT * FROM kg_nodes
                    WHERE canonical_key = ? AND workspace IN (?, 'global')
                    ORDER BY CASE WHEN workspace = ? THEN 0 ELSE 1 END, updated_at DESC
                    LIMIT 1
                    """,
                    (ckey, ws_filter, ws_filter),
                ).fetchone()
            else:
                root_row = conn.execute(
                    """
                    SELECT * FROM kg_nodes
                    WHERE canonical_key = ?
                    ORDER BY updated_at DESC
                    LIMIT 1
                    """,
                    (ckey,),
                ).fetchone()

            if root_row is None:
                return {"root": None, "nodes": [], "edges": [], "paths": []}

            root_node = _row_to_node(root_row)
            visited_nodes: dict[str, dict[str, Any]] = {root_node["id"]: root_node}
            visited_edges: dict[str, dict[str, Any]] = {}
            paths: list[list[dict[str, Any]]] = []

            # Queue items: (node_id, depth, path_steps)
            queue: deque[tuple[str, int, list[dict[str, Any]]]] = deque([(root_node["id"], 0, [])])
            expanded: set[str] = set()

            while queue and len(visited_nodes) < limit:
                curr_id, depth, curr_path = queue.popleft()
                if curr_id in expanded or depth >= max_hops:
                    continue
                expanded.add(curr_id)

                if ws_filter:
                    edge_rows = conn.execute(
                        """
                        SELECT * FROM kg_edges
                        WHERE (src_id = ? OR dst_id = ?) AND workspace IN (?, 'global')
                        ORDER BY weight DESC, updated_at DESC
                        """,
                        (curr_id, curr_id, ws_filter),
                    ).fetchall()
                else:
                    edge_rows = conn.execute(
                        """
                        SELECT * FROM kg_edges
                        WHERE src_id = ? OR dst_id = ?
                        ORDER BY weight DESC, updated_at DESC
                        """,
                        (curr_id, curr_id),
                    ).fetchall()

                for erow in edge_rows:
                    if rel_filter and erow["relation"] not in rel_filter:
                        continue

                    if erow["src_id"] == curr_id:
                        next_id = erow["dst_id"]
                        direction = "outgoing"
                    else:
                        next_id = erow["src_id"]
                        direction = "incoming"

                    if next_id not in visited_nodes:
                        if len(visited_nodes) >= limit:
                            continue
                        nrow = conn.execute(
                            "SELECT * FROM kg_nodes WHERE id = ?",
                            (next_id,),
                        ).fetchone()
                        if nrow is None:
                            continue
                        next_node = _row_to_node(nrow)
                        visited_nodes[next_id] = next_node
                        step = {
                            "from_id": curr_id,
                            "from_name": visited_nodes[curr_id]["name"],
                            "relation": erow["relation"],
                            "direction": direction,
                            "to_id": next_id,
                            "to_name": next_node["name"],
                            "edge_id": erow["id"],
                        }
                        new_path = [*curr_path, step]
                        paths.append(new_path)
                        if depth + 1 < max_hops:
                            queue.append((next_id, depth + 1, new_path))

                    if erow["id"] not in visited_edges and (
                        erow["src_id"] in visited_nodes and erow["dst_id"] in visited_nodes
                    ):
                        edge_dict = _row_to_edge(erow)
                        edge_dict["src_name"] = visited_nodes[erow["src_id"]]["name"]
                        edge_dict["dst_name"] = visited_nodes[erow["dst_id"]]["name"]
                        visited_edges[erow["id"]] = edge_dict

            return {
                "root": root_node,
                "nodes": list(visited_nodes.values()),
                "edges": list(visited_edges.values()),
                "paths": paths,
            }
        finally:
            conn.close()

    def find_contradictions(self, *, workspace: str | None = None) -> list[dict[str, Any]]:
        """Find explicit `contradicts` KG edges and conflicting active semantic memories."""
        ws_filter = workspace.strip() if workspace is not None and workspace.strip() else None
        contradictions: list[dict[str, Any]] = []

        conn = self.store.connect()
        try:
            rel_placeholders = ",".join("?" for _ in _CONTRADICTION_RELATIONS)
            rel_params = list(_CONTRADICTION_RELATIONS)
            if ws_filter:
                edge_rows = conn.execute(
                    f"""
                    SELECT e.*,
                           s.name AS src_name, s.kind AS src_kind,
                           d.name AS dst_name, d.kind AS dst_kind
                    FROM kg_edges e
                    JOIN kg_nodes s ON s.id = e.src_id
                    JOIN kg_nodes d ON d.id = e.dst_id
                    WHERE LOWER(e.relation) IN ({rel_placeholders})
                      AND e.workspace = ?
                    ORDER BY e.weight DESC, e.updated_at DESC
                    """,
                    [*rel_params, ws_filter],
                ).fetchall()
            else:
                edge_rows = conn.execute(
                    f"""
                    SELECT e.*,
                           s.name AS src_name, s.kind AS src_kind,
                           d.name AS dst_name, d.kind AS dst_kind
                    FROM kg_edges e
                    JOIN kg_nodes s ON s.id = e.src_id
                    JOIN kg_nodes d ON d.id = e.dst_id
                    WHERE LOWER(e.relation) IN ({rel_placeholders})
                    ORDER BY e.weight DESC, e.updated_at DESC
                    """,
                    rel_params,
                ).fetchall()

            for erow in edge_rows:
                contradictions.append(
                    {
                        "type": "kg_edge",
                        "workspace": erow["workspace"],
                        "edge_id": erow["id"],
                        "relation": erow["relation"],
                        "src": {
                            "id": erow["src_id"],
                            "name": erow["src_name"],
                            "kind": erow["src_kind"],
                        },
                        "dst": {
                            "id": erow["dst_id"],
                            "name": erow["dst_name"],
                            "kind": erow["dst_kind"],
                        },
                        "weight": float(erow["weight"]),
                        "evidence": erow["evidence"],
                        "reason": (
                            f"Explicit '{erow['relation']}' edge between "
                            f"{erow['src_name']} and {erow['dst_name']}"
                        ),
                    }
                )

            # Check active semantic memories for overlapping entity/title with opposing claims
            if ws_filter:
                mem_rows = conn.execute(
                    """
                    SELECT id, workspace, title, content, tags_json
                    FROM memories
                    WHERE tier = 'semantic' AND superseded_by IS NULL AND workspace = ?
                    ORDER BY updated_at DESC
                    """,
                    (ws_filter,),
                ).fetchall()
            else:
                mem_rows = conn.execute(
                    """
                    SELECT id, workspace, title, content, tags_json
                    FROM memories
                    WHERE tier = 'semantic' AND superseded_by IS NULL
                    ORDER BY updated_at DESC
                    """
                ).fetchall()
        finally:
            conn.close()

        by_ws: dict[str, list[dict[str, Any]]] = {}
        for mr in mem_rows:
            try:
                tags = json.loads(mr["tags_json"])
                if not isinstance(tags, list):
                    tags = []
            except (ValueError, TypeError):
                tags = []
            by_ws.setdefault(mr["workspace"], []).append(
                {
                    "id": mr["id"],
                    "workspace": mr["workspace"],
                    "title": mr["title"],
                    "content": mr["content"],
                    "tags": [str(t).lower() for t in tags],
                    "title_tokens": _content_tokens(mr["title"]),
                    "all_tokens": _content_tokens(f"{mr['title']} {mr['content']}"),
                }
            )

        for ws_name, items in by_ws.items():
            for i, m1 in enumerate(items):
                text1 = f"{m1['title']} {m1['content']}"
                neg1 = _has_negation(text1)
                for m2 in items[i + 1 :]:
                    title_overlap = m1["title_tokens"] & m2["title_tokens"]
                    all_overlap = m1["all_tokens"] & m2["all_tokens"]
                    tag_overlap = set(m1["tags"]) & set(m2["tags"])

                    title_union = m1["title_tokens"] | m2["title_tokens"]
                    title_jaccard = (
                        len(title_overlap) / len(title_union) if title_union else 0.0
                    )
                    all_union = m1["all_tokens"] | m2["all_tokens"]
                    all_jaccard = len(all_overlap) / len(all_union) if all_union else 0.0

                    # Require clear subject/entity overlap
                    same_subject = (
                        title_jaccard >= 0.4
                        or len(title_overlap) >= 2
                        or (bool(title_overlap) and len(all_overlap) >= 2)
                        or (bool(tag_overlap) and all_jaccard >= 0.25)
                    )
                    if not same_subject:
                        continue

                    text2 = f"{m2['title']} {m2['content']}"
                    neg2 = _has_negation(text2)
                    antonym_reason = _detect_antonym_conflict(text1, text2)

                    conflict_reason: str | None = None
                    if antonym_reason:
                        conflict_reason = f"Semantic memories share subject and contain {antonym_reason}"
                    elif neg1 != neg2 and len(all_overlap) >= 2:
                        conflict_reason = "Semantic memories share subject with opposing affirmation/negation"

                    if conflict_reason:
                        contradictions.append(
                            {
                                "type": "semantic_memory_conflict",
                                "workspace": ws_name,
                                "memory_ids": [m1["id"], m2["id"]],
                                "memories": [
                                    {
                                        "id": m1["id"],
                                        "title": m1["title"],
                                        "content": m1["content"],
                                    },
                                    {
                                        "id": m2["id"],
                                        "title": m2["title"],
                                        "content": m2["content"],
                                    },
                                ],
                                "overlap_terms": sorted(all_overlap),
                                "reason": conflict_reason,
                            }
                        )

        return contradictions

    def summary(self, *, workspace: str | None = None) -> dict[str, Any]:
        """Return aggregate statistics for the knowledge graph."""
        ws_filter = workspace.strip() if workspace is not None and workspace.strip() else None

        conn = self.store.connect()
        try:
            if ws_filter:
                kind_rows = conn.execute(
                    "SELECT kind, COUNT(*) AS cnt FROM kg_nodes WHERE workspace = ? GROUP BY kind",
                    (ws_filter,),
                ).fetchall()
                rel_rows = conn.execute(
                    "SELECT relation, COUNT(*) AS cnt FROM kg_edges WHERE workspace = ? GROUP BY relation",
                    (ws_filter,),
                ).fetchall()
                hub_rows = conn.execute(
                    """
                    SELECT n.id, n.name, n.kind, COUNT(e.id) AS degree
                    FROM kg_nodes n
                    LEFT JOIN kg_edges e ON (e.src_id = n.id OR e.dst_id = n.id)
                    WHERE n.workspace = ?
                    GROUP BY n.id
                    ORDER BY degree DESC, n.updated_at DESC
                    LIMIT 10
                    """,
                    (ws_filter,),
                ).fetchall()
            else:
                kind_rows = conn.execute(
                    "SELECT kind, COUNT(*) AS cnt FROM kg_nodes GROUP BY kind"
                ).fetchall()
                rel_rows = conn.execute(
                    "SELECT relation, COUNT(*) AS cnt FROM kg_edges GROUP BY relation"
                ).fetchall()
                hub_rows = conn.execute(
                    """
                    SELECT n.id, n.name, n.kind, COUNT(e.id) AS degree
                    FROM kg_nodes n
                    LEFT JOIN kg_edges e ON (e.src_id = n.id OR e.dst_id = n.id)
                    GROUP BY n.id
                    ORDER BY degree DESC, n.updated_at DESC
                    LIMIT 10
                    """
                ).fetchall()
        finally:
            conn.close()

        nodes_by_kind = {r["kind"]: int(r["cnt"]) for r in kind_rows}
        edges_by_relation = {r["relation"]: int(r["cnt"]) for r in rel_rows}
        top_nodes = [
            {
                "id": r["id"],
                "name": r["name"],
                "kind": r["kind"],
                "degree": int(r["degree"]),
            }
            for r in hub_rows
        ]

        return {
            "workspace": ws_filter or "all",
            "node_count": sum(nodes_by_kind.values()),
            "edge_count": sum(edges_by_relation.values()),
            "nodes_by_kind": nodes_by_kind,
            "edges_by_relation": edges_by_relation,
            "top_nodes": top_nodes,
        }
