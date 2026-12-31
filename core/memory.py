"""4-tier cognitive memory engine with FTS5 + TF-IDF + Ebbinghaus + KG recall."""

from __future__ import annotations

import json
import math
import re
import sqlite3
from collections import Counter
from datetime import datetime, timezone
from typing import Any, Iterable

from .store import CognitiveStore, new_id, now_iso

VALID_TIERS: tuple[str, ...] = ("episodic", "semantic", "procedural", "working")

_FTS5_OPERATORS: frozenset[str] = frozenset({"AND", "OR", "NOT", "NEAR"})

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
    }
)

_PROCEDURAL_CUES: tuple[str, ...] = (
    "step 1",
    "steps:",
    "how to",
    "workflow",
    "runbook",
    "checklist",
    "procedure",
    "recipe",
    "command:",
    "always run",
    "before deploying",
    "to fix",
)

_PROCEDURAL_TAGS: frozenset[str] = frozenset(
    {"procedure", "procedural", "workflow", "how-to", "howto", "runbook", "steps", "recipe", "fix", "checklist"}
)

_TIER_STABILITY_HOURS: dict[str, float] = {
    "working": 12.0,
    "episodic": 168.0,
    "semantic": 720.0,
    "procedural": 1440.0,
}

_TOKEN_RE = re.compile(r"[^\W_]+", flags=re.UNICODE)


def sanitize_fts_query(query: str) -> str:
    """Safely strip/neutralize FTS5 operators and punctuation from arbitrary text.

    Guarantees that passing the returned non-empty string to SQLite FTS5 ``MATCH``
    never raises ``fts5: syntax error`` on arbitrary prompts, code snippets, or
    hostile inputs containing operators, quotes, colons, hyphens, or paths.
    """
    if not query or not isinstance(query, str):
        return ""

    # Strip NUL bytes and extract pure alphanumeric/unicode word tokens.
    cleaned = query.replace("\x00", " ")
    raw_tokens = _TOKEN_RE.findall(cleaned)

    seen: set[str] = set()
    safe_tokens: list[str] = []
    for tok in raw_tokens:
        if tok in _FTS5_OPERATORS:
            continue
        low = tok.lower()
        if not low or low in seen:
            continue
        seen.add(low)
        # Double-quoting each token makes FTS5 parse it strictly as a literal term.
        safe_tokens.append(f'"{low}"')
        if len(safe_tokens) >= 32:
            break

    if not safe_tokens:
        return ""
    return " OR ".join(safe_tokens)


def _tokenize(text: str) -> list[str]:
    """Lowercase alphanumeric tokenization."""
    if not text:
        return []
    return [t.lower() for t in _TOKEN_RE.findall(text)]


def _extract_features(text: str) -> Counter[str]:
    """Extract word tokens and character 3-grams for hybrid TF-IDF cosine scoring."""
    tokens = _tokenize(text)
    counts: Counter[str] = Counter()
    for tok in tokens:
        counts[tok] += 1
        if len(tok) >= 3:
            for i in range(len(tok) - 2):
                counts[f"~{tok[i : i + 3]}"] += 1
    return counts


def _jaccard_tokens(text_a: str, text_b: str) -> float:
    """Compute token Jaccard similarity between two texts."""
    set_a = set(_tokenize(text_a))
    set_b = set(_tokenize(text_b))
    if not set_a and not set_b:
        return 1.0
    if not set_a or not set_b:
        return 0.0
    return len(set_a & set_b) / len(set_a | set_b)


def _parse_iso(ts: str | None) -> datetime:
    """Parse an ISO-8601 UTC timestamp string safely."""
    if not ts:
        return datetime.now(timezone.utc)
    try:
        normalized = ts[:-1] + "+00:00" if ts.endswith("Z") else ts
        dt = datetime.fromisoformat(normalized)
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return dt
    except ValueError:
        return datetime.now(timezone.utc)


def _clamp01(value: float) -> float:
    return max(0.0, min(1.0, float(value)))


def _normalize_tags(tags: Iterable[str] | None) -> list[str]:
    if not tags:
        return []
    seen: set[str] = set()
    result: list[str] = []
    for raw in tags:
        cleaned = str(raw).strip()
        if cleaned and cleaned not in seen:
            seen.add(cleaned)
            result.append(cleaned)
    return result


def _row_to_memory(row: sqlite3.Row) -> dict[str, Any]:
    try:
        tags = json.loads(row["tags_json"])
        if not isinstance(tags, list):
            tags = []
    except (ValueError, TypeError):
        tags = []

    return {
        "id": row["id"],
        "tier": row["tier"],
        "workspace": row["workspace"],
        "title": row["title"],
        "content": row["content"],
        "tags": tags,
        "importance": float(row["importance"]),
        "confidence": float(row["confidence"]),
        "access_count": int(row["access_count"]),
        "created_at": row["created_at"],
        "updated_at": row["updated_at"],
        "last_accessed_at": row["last_accessed_at"],
        "superseded_by": row["superseded_by"],
        "source": row["source"],
    }


def _validate_tiers(tiers: Iterable[str] | None) -> list[str] | None:
    if tiers is None:
        return None
    tier_list = [str(t).strip().lower() for t in tiers if str(t).strip()]
    for t in tier_list:
        if t not in VALID_TIERS:
            raise ValueError(f"Invalid memory tier {t!r}; expected one of {VALID_TIERS}")
    return tier_list or None


class MemoryEngine:
    """4-tier cognitive memory engine (episodic, semantic, procedural, working)."""

    def __init__(self, store: CognitiveStore) -> None:
        self.store = store

    def store_memory(
        self,
        tier: str,
        title: str,
        content: str,
        *,
        workspace: str = "global",
        tags: Iterable[str] | None = None,
        importance: float = 0.5,
        confidence: float = 0.8,
        source: str = "agent",
    ) -> dict[str, Any]:
        """Store a new memory record and index it in FTS5."""
        norm_tier = str(tier).strip().lower()
        if norm_tier not in VALID_TIERS:
            raise ValueError(f"Invalid memory tier {tier!r}; expected one of {VALID_TIERS}")

        norm_title = str(title).strip()
        if not norm_title:
            raise ValueError("Memory title must be non-empty")

        norm_content = str(content)
        norm_ws = (str(workspace).strip() if workspace is not None else "") or "global"
        norm_tags = _normalize_tags(tags)
        norm_imp = _clamp01(importance)
        norm_conf = _clamp01(confidence)
        norm_source = (str(source).strip() if source is not None else "") or "agent"

        mem_id = new_id("mem")
        ts = now_iso()
        tags_json = json.dumps(norm_tags)
        tags_text = " ".join(norm_tags)

        with self.store.transaction() as conn:
            conn.execute(
                """
                INSERT INTO memories (
                    id, tier, workspace, title, content, tags_json,
                    importance, confidence, access_count,
                    created_at, updated_at, last_accessed_at,
                    superseded_by, source
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, 0, ?, ?, ?, NULL, ?)
                """,
                (
                    mem_id,
                    norm_tier,
                    norm_ws,
                    norm_title,
                    norm_content,
                    tags_json,
                    norm_imp,
                    norm_conf,
                    ts,
                    ts,
                    ts,
                    norm_source,
                ),
            )
            conn.execute(
                "INSERT INTO memories_fts (memory_id, title, content, tags) VALUES (?, ?, ?, ?)",
                (mem_id, norm_title, norm_content, tags_text),
            )

        return {
            "id": mem_id,
            "tier": norm_tier,
            "workspace": norm_ws,
            "title": norm_title,
            "content": norm_content,
            "tags": norm_tags,
            "importance": norm_imp,
            "confidence": norm_conf,
            "access_count": 0,
            "created_at": ts,
            "updated_at": ts,
            "last_accessed_at": ts,
            "superseded_by": None,
            "source": norm_source,
        }

    def _scope_clause(
        self,
        workspace: str | None,
        tiers: list[str] | None,
        include_global: bool,
        table_alias: str = "",
    ) -> tuple[str, list[Any]]:
        prefix = f"{table_alias}." if table_alias else ""
        clauses = [f"{prefix}superseded_by IS NULL"]
        params: list[Any] = []

        if workspace is not None and workspace.strip():
            ws = workspace.strip()
            if include_global and ws != "global":
                clauses.append(f"{prefix}workspace IN (?, 'global')")
                params.append(ws)
            else:
                clauses.append(f"{prefix}workspace = ?")
                params.append(ws)

        if tiers:
            placeholders = ",".join("?" for _ in tiers)
            clauses.append(f"{prefix}tier IN ({placeholders})")
            params.extend(tiers)

        return " AND ".join(clauses), params

    def _graph_neighbor_terms(
        self,
        conn: sqlite3.Connection,
        query: str,
        workspace: str | None,
        include_global: bool,
    ) -> list[tuple[str, float]]:
        """Find 1-hop KG neighbor entity keys connected to entities mentioned in query."""
        q_lower = query.lower()
        q_tokens = set(_tokenize(query))
        if not q_tokens:
            return []

        if workspace is not None and workspace.strip():
            ws = workspace.strip()
            if include_global and ws != "global":
                node_rows = conn.execute(
                    "SELECT id, name, canonical_key FROM kg_nodes WHERE workspace IN (?, 'global')",
                    (ws,),
                ).fetchall()
            else:
                node_rows = conn.execute(
                    "SELECT id, name, canonical_key FROM kg_nodes WHERE workspace = ?",
                    (ws,),
                ).fetchall()
        else:
            node_rows = conn.execute("SELECT id, name, canonical_key FROM kg_nodes").fetchall()

        seed_ids: list[str] = []
        seed_keys: set[str] = set()
        for row in node_rows:
            ckey = str(row["canonical_key"]).strip().lower()
            if not ckey:
                continue
            ckey_tokens = set(_tokenize(ckey))
            if not ckey_tokens:
                continue
            # Match if multi-char phrase appears directly in query or all key tokens match query tokens
            if (len(ckey) >= 3 and ckey in q_lower) or ckey_tokens.issubset(q_tokens):
                seed_ids.append(row["id"])
                seed_keys.add(ckey)

        if not seed_ids:
            return []

        placeholders = ",".join("?" for _ in seed_ids)
        edge_rows = conn.execute(
            f"""
            SELECT e.src_id, e.dst_id, e.weight,
                   s.canonical_key AS src_key,
                   d.canonical_key AS dst_key
            FROM kg_edges e
            JOIN kg_nodes s ON s.id = e.src_id
            JOIN kg_nodes d ON d.id = e.dst_id
            WHERE e.src_id IN ({placeholders}) OR e.dst_id IN ({placeholders})
            """,
            (*seed_ids, *seed_ids),
        ).fetchall()

        seed_set = set(seed_ids)
        neighbor_weights: dict[str, float] = {}
        for erow in edge_rows:
            weight = max(0.1, float(erow["weight"]))
            if erow["src_id"] in seed_set and erow["dst_id"] not in seed_set:
                nkey = str(erow["dst_key"]).strip().lower()
                if nkey and nkey not in seed_keys:
                    neighbor_weights[nkey] = max(neighbor_weights.get(nkey, 0.0), weight)
            if erow["dst_id"] in seed_set and erow["src_id"] not in seed_set:
                nkey = str(erow["src_key"]).strip().lower()
                if nkey and nkey not in seed_keys:
                    neighbor_weights[nkey] = max(neighbor_weights.get(nkey, 0.0), weight)

        return list(neighbor_weights.items())

    def recall(
        self,
        query: str,
        *,
        workspace: str | None = None,
        tiers: Iterable[str] | None = None,
        limit: int = 8,
        include_global: bool = True,
        expand_graph: bool = True,
    ) -> list[dict[str, Any]]:
        """Hybrid memory recall combining FTS5 BM25, TF-IDF cosine, Ebbinghaus, importance, and 1-hop KG."""
        if limit <= 0:
            return []

        norm_tiers = _validate_tiers(tiers)
        where_sql, params = self._scope_clause(workspace, norm_tiers, include_global, table_alias="m")
        fts_query = sanitize_fts_query(query)
        has_query = bool(query and query.strip())

        conn = self.store.connect()
        try:
            rows = conn.execute(
                f"SELECT m.* FROM memories m WHERE {where_sql}",
                params,
            ).fetchall()
            if not rows:
                return []

            bm25_scores: dict[str, float] = {}
            if fts_query:
                try:
                    fts_rows = conn.execute(
                        f"""
                        SELECT m.id, bm25(memories_fts, 2.5, 1.0, 1.5) AS raw_bm25
                        FROM memories_fts
                        JOIN memories m ON m.id = memories_fts.memory_id
                        WHERE memories_fts MATCH ? AND {where_sql}
                        """,
                        [fts_query, *params],
                    ).fetchall()
                    for frow in fts_rows:
                        # SQLite FTS5 bm25() is negative: more negative == better match.
                        magnitude = max(0.0, -float(frow["raw_bm25"]))
                        bm25_scores[frow["id"]] = magnitude / (magnitude + 1.5) if magnitude > 0 else 0.15
                except sqlite3.OperationalError:
                    bm25_scores = {}

            neighbor_terms: list[tuple[str, float]] = []
            if expand_graph and has_query:
                neighbor_terms = self._graph_neighbor_terms(conn, query, workspace, include_global)
        finally:
            conn.close()

        memories = [_row_to_memory(r) for r in rows]

        # Build TF-IDF cosine similarity across candidate memories
        q_feats = _extract_features(query) if has_query else Counter()
        doc_feats: list[Counter[str]] = []
        df: Counter[str] = Counter()
        for mem in memories:
            combined = f"{mem['title']} {mem['content']} {' '.join(mem['tags'])}"
            feats = _extract_features(combined)
            doc_feats.append(feats)
            for term in feats:
                df[term] += 1

        n_docs = len(memories)
        q_weights: dict[str, float] = {}
        q_norm_sq = 0.0
        for term, tf in q_feats.items():
            idf = math.log((n_docs + 1.0) / (df.get(term, 0) + 1.0)) + 1.0
            w = (1.0 + math.log(tf)) * idf
            q_weights[term] = w
            q_norm_sq += w * w
        q_norm = math.sqrt(q_norm_sq)

        now_dt = datetime.now(timezone.utc)
        target_ws = workspace.strip() if workspace and workspace.strip() else None

        scored: list[tuple[float, dict[str, Any]]] = []
        for mem, feats in zip(memories, doc_feats):
            mem_id = mem["id"]
            bm25_val = bm25_scores.get(mem_id, 0.0)

            # Cosine similarity
            tfidf_val = 0.0
            if q_norm > 0.0 and feats:
                dot = 0.0
                d_norm_sq = 0.0
                for term, tf in feats.items():
                    idf = math.log((n_docs + 1.0) / (df.get(term, 0) + 1.0)) + 1.0
                    dw = (1.0 + math.log(tf)) * idf
                    d_norm_sq += dw * dw
                    qw = q_weights.get(term)
                    if qw is not None:
                        dot += qw * dw
                if d_norm_sq > 0.0 and dot > 0.0:
                    tfidf_val = min(1.0, dot / (q_norm * math.sqrt(d_norm_sq)))

            # 1-hop KG entity boost
            graph_val = 0.0
            if neighbor_terms:
                haystack_lower = f"{mem['title']} {mem['content']} {' '.join(mem['tags'])}".lower()
                haystack_tokens = set(_tokenize(haystack_lower))
                boost_acc = 0.0
                for nkey, weight in neighbor_terms:
                    nkey_tokens = set(_tokenize(nkey))
                    if (len(nkey) >= 3 and nkey in haystack_lower) or (
                        nkey_tokens and nkey_tokens.issubset(haystack_tokens)
                    ):
                        boost_acc += min(1.0, 0.6 * weight)
                graph_val = min(1.0, boost_acc)

            # Exclude totally unrelated memories when a non-empty query was provided
            if has_query and bm25_val <= 0.0 and tfidf_val < 0.05 and graph_val <= 0.0:
                continue

            # Ebbinghaus retention + access reinforcement
            last_dt = _parse_iso(mem["last_accessed_at"] or mem["updated_at"])
            age_hours = max(0.0, (now_dt - last_dt).total_seconds() / 3600.0)
            base_stability = _TIER_STABILITY_HOURS.get(mem["tier"], 168.0)
            stability = base_stability * (1.0 + 0.5 * math.log1p(mem["access_count"]))
            retention = math.exp(-age_hours / max(1.0, stability))
            access_reinforce = min(1.0, math.log1p(mem["access_count"]) / math.log1p(20.0))
            ebbinghaus_val = 0.7 * retention + 0.3 * access_reinforce

            # Importance modulated by confidence
            imp_val = mem["importance"] * (0.5 + 0.5 * mem["confidence"])

            ws_bonus = 0.02 if (target_ws and mem["workspace"] == target_ws) else 0.0

            if has_query:
                total_score = (
                    0.35 * bm25_val
                    + 0.28 * tfidf_val
                    + 0.15 * graph_val
                    + 0.10 * ebbinghaus_val
                    + 0.10 * imp_val
                    + ws_bonus
                )
            else:
                total_score = 0.55 * ebbinghaus_val + 0.43 * imp_val + ws_bonus

            result_item = dict(mem)
            result_item["score"] = round(total_score, 6)
            result_item["score_breakdown"] = {
                "bm25": round(bm25_val, 4),
                "tfidf": round(tfidf_val, 4),
                "graph_boost": round(graph_val, 4),
                "ebbinghaus": round(ebbinghaus_val, 4),
                "importance": round(imp_val, 4),
            }
            scored.append((total_score, result_item))

        scored.sort(key=lambda pair: (pair[0], pair[1]["updated_at"]), reverse=True)
        top_results = [item for _, item in scored[:limit]]

        # Reinforce access count and last_accessed_at for returned memories
        if top_results:
            ts = now_iso()
            with self.store.transaction() as conn:
                for item in top_results:
                    conn.execute(
                        """
                        UPDATE memories
                        SET access_count = access_count + 1,
                            last_accessed_at = ?
                        WHERE id = ?
                        """,
                        (ts, item["id"]),
                    )
                    item["access_count"] += 1
                    item["last_accessed_at"] = ts

        return top_results

    def recent(
        self,
        *,
        workspace: str | None = None,
        tiers: Iterable[str] | None = None,
        limit: int = 10,
        include_global: bool = True,
    ) -> list[dict[str, Any]]:
        """Return most recently updated active memories."""
        if limit <= 0:
            return []
        norm_tiers = _validate_tiers(tiers)
        where_sql, params = self._scope_clause(workspace, norm_tiers, include_global)

        conn = self.store.connect()
        try:
            rows = conn.execute(
                f"""
                SELECT * FROM memories
                WHERE {where_sql}
                ORDER BY updated_at DESC, created_at DESC
                LIMIT ?
                """,
                [*params, int(limit)],
            ).fetchall()
            return [_row_to_memory(r) for r in rows]
        finally:
            conn.close()

    def consolidate(
        self,
        *,
        workspace: str | None = None,
        working_ttl_hours: float = 24.0,
    ) -> dict[str, Any]:
        """Deduplicate episodes, promote recurring patterns, and prune stale working memories."""
        now_dt = datetime.now(timezone.utc)
        ts = now_iso()

        merged_duplicates = 0
        promoted_patterns = 0
        promoted_ids: list[str] = []
        pruned_working = 0

        ws_filter = workspace.strip() if workspace is not None and workspace.strip() else None

        with self.store.transaction() as conn:
            # --- Phase 1: Deduplicate near-duplicate episodic memories (Jaccard > 0.85) ---
            if ws_filter:
                ep_rows = conn.execute(
                    """
                    SELECT * FROM memories
                    WHERE tier = 'episodic' AND superseded_by IS NULL AND workspace = ?
                    ORDER BY importance DESC, access_count DESC, updated_at DESC
                    """,
                    (ws_filter,),
                ).fetchall()
            else:
                ep_rows = conn.execute(
                    """
                    SELECT * FROM memories
                    WHERE tier = 'episodic' AND superseded_by IS NULL
                    ORDER BY importance DESC, access_count DESC, updated_at DESC
                    """
                ).fetchall()

            episodes = [_row_to_memory(r) for r in ep_rows]
            by_ws: dict[str, list[dict[str, Any]]] = {}
            for ep in episodes:
                by_ws.setdefault(ep["workspace"], []).append(ep)

            # Track survivor clusters for Phase 2 promotion
            survivor_clusters: list[tuple[str, list[dict[str, Any]]]] = []

            for ws_name, ws_eps in by_ws.items():
                consumed: set[str] = set()
                survivors: list[tuple[dict[str, Any], list[dict[str, Any]]]] = []

                for i, base in enumerate(ws_eps):
                    if base["id"] in consumed:
                        continue
                    consumed.add(base["id"])
                    base_text = f"{base['title']} {base['content']}"
                    cluster = [base]

                    for cand in ws_eps[i + 1 :]:
                        if cand["id"] in consumed:
                            continue
                        cand_text = f"{cand['title']} {cand['content']}"
                        if _jaccard_tokens(base_text, cand_text) > 0.85:
                            consumed.add(cand["id"])
                            cluster.append(cand)

                    if len(cluster) > 1:
                        merged_tags = _normalize_tags(t for m in cluster for t in m["tags"])
                        total_access = sum(m["access_count"] for m in cluster)
                        boosted_imp = _clamp01(max(m["importance"] for m in cluster) + 0.05)
                        boosted_conf = _clamp01(max(m["confidence"] for m in cluster) + 0.05)

                        conn.execute(
                            """
                            UPDATE memories
                            SET tags_json = ?,
                                importance = ?,
                                confidence = ?,
                                access_count = ?,
                                updated_at = ?
                            WHERE id = ?
                            """,
                            (
                                json.dumps(merged_tags),
                                boosted_imp,
                                boosted_conf,
                                total_access,
                                ts,
                                base["id"],
                            ),
                        )
                        conn.execute("DELETE FROM memories_fts WHERE memory_id = ?", (base["id"],))
                        conn.execute(
                            "INSERT INTO memories_fts (memory_id, title, content, tags) VALUES (?, ?, ?, ?)",
                            (base["id"], base["title"], base["content"], " ".join(merged_tags)),
                        )

                        base["tags"] = merged_tags
                        base["importance"] = boosted_imp
                        base["confidence"] = boosted_conf
                        base["access_count"] = total_access

                        for dup in cluster[1:]:
                            conn.execute(
                                "UPDATE memories SET superseded_by = ?, updated_at = ? WHERE id = ?",
                                (base["id"], ts, dup["id"]),
                            )
                            conn.execute("DELETE FROM memories_fts WHERE memory_id = ?", (dup["id"],))
                            merged_duplicates += 1

                    survivors.append((base, cluster))

                # --- Phase 2: Group recurring patterns (count >= 2) ---
                # Group survivors that already had duplicates merged OR share a recurring theme
                grouped_idx: set[int] = set()
                for idx, (surv, dup_cluster) in enumerate(survivors):
                    if idx in grouped_idx:
                        continue
                    grouped_idx.add(idx)
                    pattern_members = list(dup_cluster)
                    surv_title_norm = " ".join(_tokenize(surv["title"]))
                    surv_text = f"{surv['title']} {surv['content']}"
                    surv_tags = set(t.lower() for t in surv["tags"])

                    for jdx in range(idx + 1, len(survivors)):
                        if jdx in grouped_idx:
                            continue
                        other, other_cluster = survivors[jdx]
                        other_title_norm = " ".join(_tokenize(other["title"]))
                        other_text = f"{other['title']} {other['content']}"
                        other_tags = set(t.lower() for t in other["tags"])

                        sim = _jaccard_tokens(surv_text, other_text)
                        title_sim = _jaccard_tokens(surv["title"], other["title"])
                        shared_tags = surv_tags & other_tags

                        if (
                            (surv_title_norm and surv_title_norm == other_title_norm)
                            or title_sim >= 0.6
                            or sim >= 0.5
                            or (shared_tags and sim >= 0.3)
                        ):
                            grouped_idx.add(jdx)
                            pattern_members.extend(other_cluster)

                    if len(pattern_members) >= 2:
                        survivor_clusters.append((ws_name, pattern_members))

            # Promote qualifying pattern clusters to semantic or procedural
            for ws_name, members in survivor_clusters:
                lead = members[0]
                combined_tags = _normalize_tags(
                    ["consolidated", *(t for m in members for t in m["tags"])]
                )
                combined_lower = " ".join(f"{m['title']} {m['content']}" for m in members).lower()
                tag_set_lower = {t.lower() for t in combined_tags}

                is_procedural = bool(tag_set_lower & _PROCEDURAL_TAGS) or any(
                    cue in combined_lower for cue in _PROCEDURAL_CUES
                )
                target_tier = "procedural" if is_procedural else "semantic"
                promoted_title = lead["title"]

                unique_contents: list[str] = []
                for m in members:
                    c = m["content"].strip()
                    if c and not any(_jaccard_tokens(c, existing) > 0.85 for existing in unique_contents):
                        unique_contents.append(c)
                promoted_content = (
                    unique_contents[0]
                    if len(unique_contents) == 1
                    else "\n".join(f"- {c}" for c in unique_contents)
                )

                # Skip if equivalent active semantic/procedural memory already exists
                existing_rows = conn.execute(
                    """
                    SELECT title, content FROM memories
                    WHERE workspace = ? AND tier IN ('semantic', 'procedural') AND superseded_by IS NULL
                    """,
                    (ws_name,),
                ).fetchall()
                candidate_text = f"{promoted_title} {promoted_content}"
                already_exists = any(
                    _jaccard_tokens(candidate_text, f"{er['title']} {er['content']}") > 0.80
                    for er in existing_rows
                )
                if already_exists:
                    continue

                promo_id = new_id("mem")
                promo_imp = _clamp01(max(m["importance"] for m in members) + 0.1)
                promo_conf = _clamp01(sum(m["confidence"] for m in members) / len(members) + 0.05)

                conn.execute(
                    """
                    INSERT INTO memories (
                        id, tier, workspace, title, content, tags_json,
                        importance, confidence, access_count,
                        created_at, updated_at, last_accessed_at,
                        superseded_by, source
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, 0, ?, ?, ?, NULL, 'consolidation')
                    """,
                    (
                        promo_id,
                        target_tier,
                        ws_name,
                        promoted_title,
                        promoted_content,
                        json.dumps(combined_tags),
                        promo_imp,
                        promo_conf,
                        ts,
                        ts,
                        ts,
                    ),
                )
                conn.execute(
                    "INSERT INTO memories_fts (memory_id, title, content, tags) VALUES (?, ?, ?, ?)",
                    (promo_id, promoted_title, promoted_content, " ".join(combined_tags)),
                )
                promoted_patterns += 1
                promoted_ids.append(promo_id)

            # --- Phase 3: Prune stale low-importance working memories ---
            if ws_filter:
                work_rows = conn.execute(
                    """
                    SELECT id, importance, last_accessed_at, updated_at
                    FROM memories
                    WHERE tier = 'working' AND superseded_by IS NULL AND workspace = ?
                    """,
                    (ws_filter,),
                ).fetchall()
            else:
                work_rows = conn.execute(
                    """
                    SELECT id, importance, last_accessed_at, updated_at
                    FROM memories
                    WHERE tier = 'working' AND superseded_by IS NULL
                    """
                ).fetchall()

            for wrow in work_rows:
                imp = float(wrow["importance"])
                if imp >= 0.7:
                    continue
                ref_dt = _parse_iso(wrow["last_accessed_at"] or wrow["updated_at"])
                age_hours = (now_dt - ref_dt).total_seconds() / 3600.0
                if age_hours > float(working_ttl_hours):
                    conn.execute("DELETE FROM memories WHERE id = ?", (wrow["id"],))
                    conn.execute("DELETE FROM memories_fts WHERE memory_id = ?", (wrow["id"],))
                    pruned_working += 1

        return {
            "workspace": ws_filter or "all",
            "merged_duplicates": merged_duplicates,
            "promoted_patterns": promoted_patterns,
            "promoted_ids": promoted_ids,
            "pruned_working": pruned_working,
        }

    def forget(
        self,
        memory_id: str,
        *,
        hard_delete: bool = False,
        superseded_by: str | None = None,
    ) -> dict[str, Any]:
        """Soft-supersede or hard-delete a memory record."""
        ts = now_iso()
        with self.store.transaction() as conn:
            row = conn.execute("SELECT id FROM memories WHERE id = ?", (memory_id,)).fetchone()
            if row is None:
                return {"id": memory_id, "found": False, "action": "not_found"}

            if hard_delete:
                conn.execute("DELETE FROM memories WHERE id = ?", (memory_id,))
                conn.execute("DELETE FROM memories_fts WHERE memory_id = ?", (memory_id,))
                return {
                    "id": memory_id,
                    "found": True,
                    "action": "deleted",
                    "hard_delete": True,
                }

            marker = (superseded_by.strip() if superseded_by and superseded_by.strip() else "forgotten")
            conn.execute(
                "UPDATE memories SET superseded_by = ?, updated_at = ? WHERE id = ?",
                (marker, ts, memory_id),
            )
            conn.execute("DELETE FROM memories_fts WHERE memory_id = ?", (memory_id,))
            return {
                "id": memory_id,
                "found": True,
                "action": "superseded",
                "superseded_by": marker,
                "hard_delete": False,
            }

    def stats(self, *, workspace: str | None = None) -> dict[str, Any]:
        """Return memory tier counts and aggregate statistics."""
        ws_filter = workspace.strip() if workspace is not None and workspace.strip() else None

        conn = self.store.connect()
        try:
            if ws_filter:
                tier_rows = conn.execute(
                    """
                    SELECT tier, COUNT(*) AS cnt, AVG(importance) AS avg_imp, SUM(access_count) AS accesses
                    FROM memories
                    WHERE superseded_by IS NULL AND workspace = ?
                    GROUP BY tier
                    """,
                    (ws_filter,),
                ).fetchall()
                sup_row = conn.execute(
                    "SELECT COUNT(*) AS cnt FROM memories WHERE superseded_by IS NOT NULL AND workspace = ?",
                    (ws_filter,),
                ).fetchone()
            else:
                tier_rows = conn.execute(
                    """
                    SELECT tier, COUNT(*) AS cnt, AVG(importance) AS avg_imp, SUM(access_count) AS accesses
                    FROM memories
                    WHERE superseded_by IS NULL
                    GROUP BY tier
                    """
                ).fetchall()
                sup_row = conn.execute(
                    "SELECT COUNT(*) AS cnt FROM memories WHERE superseded_by IS NOT NULL"
                ).fetchone()
        finally:
            conn.close()

        by_tier: dict[str, int] = {t: 0 for t in VALID_TIERS}
        total_active = 0
        total_accesses = 0
        weighted_imp = 0.0

        for r in tier_rows:
            cnt = int(r["cnt"])
            by_tier[r["tier"]] = cnt
            total_active += cnt
            total_accesses += int(r["accesses"] or 0)
            weighted_imp += cnt * float(r["avg_imp"] or 0.0)

        return {
            "workspace": ws_filter or "all",
            "total_active": total_active,
            "total_superseded": int(sup_row["cnt"]) if sup_row else 0,
            "by_tier": by_tier,
            "total_accesses": total_accesses,
            "avg_importance": round(weighted_imp / total_active, 4) if total_active else 0.0,
        }
