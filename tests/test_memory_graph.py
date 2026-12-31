"""Comprehensive unit and concurrency tests for store, memory engine, and knowledge graph."""

from __future__ import annotations

import multiprocessing
import os
import sqlite3
import sys
import tempfile
import threading
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path

PLUGIN_ROOT = Path(__file__).resolve().parent.parent
if str(PLUGIN_ROOT) not in sys.path:
    sys.path.insert(0, str(PLUGIN_ROOT))

from core import (
    CognitiveStore,
    KnowledgeGraph,
    MemoryEngine,
    new_id,
    now_iso,
    resolve_data_dir,
    sanitize_fts_query,
)


def _mp_worker(db_path_str: str, worker_id: int, iterations: int, error_queue: multiprocessing.Queue) -> None:
    """Separate-process worker exercising concurrent WAL reads and writes."""
    try:
        store = CognitiveStore(db_path=db_path_str)
        mem = MemoryEngine(store)
        kg = KnowledgeGraph(store)
        for i in range(iterations):
            mem.store_memory(
                "episodic",
                f"Process {worker_id} event {i}",
                f"Concurrent WAL stress payload from worker {worker_id} iteration {i}",
                workspace="stress",
                tags=[f"worker_{worker_id}", "wal"],
                importance=0.6,
            )
            kg.upsert_edge(
                f"Worker-{worker_id}",
                "service",
                "writes_to",
                f"Shard-{i % 4}",
                "database",
                workspace="stress",
                weight=1.0 + i * 0.1,
                evidence=f"iter {i}",
            )
            if i % 3 == 0:
                mem.recall(f"worker {worker_id} stress", workspace="stress", limit=5)
                kg.query_neighborhood(f"Worker-{worker_id}", workspace="stress", max_hops=1)
    except BaseException as exc:  # pragma: no cover - surfaced via queue
        error_queue.put(f"worker {worker_id}: {type(exc).__name__}: {exc}")


class TestCognitiveStore(unittest.TestCase):
    def setUp(self) -> None:
        self.tmpdir = tempfile.TemporaryDirectory()
        self.db_path = Path(self.tmpdir.name) / "cognitive_os.db"
        self.store = CognitiveStore(db_path=self.db_path)

    def tearDown(self) -> None:
        self.tmpdir.cleanup()

    def test_schema_tables_and_pragmas(self) -> None:
        conn = self.store.connect()
        try:
            tables = {
                row["name"]
                for row in conn.execute(
                    "SELECT name FROM sqlite_master WHERE type IN ('table', 'virtual table')"
                ).fetchall()
            }
            expected = {
                "memories",
                "memories_fts",
                "kg_nodes",
                "kg_edges",
                "goals",
                "hypotheses",
                "blackboard_entries",
                "evolved_skills",
            }
            self.assertTrue(expected.issubset(tables), f"Missing tables: {expected - tables}")

            journal_mode = conn.execute("PRAGMA journal_mode").fetchone()[0]
            self.assertEqual(journal_mode.lower(), "wal")
            fk = conn.execute("PRAGMA foreign_keys").fetchone()[0]
            self.assertEqual(fk, 1)
        finally:
            conn.close()

    def test_transaction_rollback_on_error(self) -> None:
        with self.assertRaises(RuntimeError):
            with self.store.transaction() as conn:
                ts = now_iso()
                conn.execute(
                    """
                    INSERT INTO goals (id, title, created_at, updated_at)
                    VALUES (?, ?, ?, ?)
                    """,
                    (new_id("goal"), "Should Rollback", ts, ts),
                )
                raise RuntimeError("boom")

        conn = self.store.connect()
        try:
            cnt = conn.execute("SELECT COUNT(*) FROM goals").fetchone()[0]
            self.assertEqual(cnt, 0)
        finally:
            conn.close()

    def test_resolve_data_dir_precedence(self) -> None:
        explicit = Path(self.tmpdir.name) / "explicit_dir"
        plugin_env = Path(self.tmpdir.name) / "plugin_env_dir"
        agi_env = Path(self.tmpdir.name) / "agi_env_dir"

        old_plugin = os.environ.get("PLUGIN_DATA")
        old_agi = os.environ.get("AGI_DATA_DIR")
        try:
            os.environ["PLUGIN_DATA"] = str(plugin_env)
            os.environ["AGI_DATA_DIR"] = str(agi_env)

            self.assertEqual(resolve_data_dir(explicit), explicit)
            self.assertTrue(explicit.is_dir())

            self.assertEqual(resolve_data_dir(), plugin_env)
            self.assertTrue(plugin_env.is_dir())

            del os.environ["PLUGIN_DATA"]
            self.assertEqual(resolve_data_dir(), agi_env)
            self.assertTrue(agi_env.is_dir())
        finally:
            if old_plugin is None:
                os.environ.pop("PLUGIN_DATA", None)
            else:
                os.environ["PLUGIN_DATA"] = old_plugin
            if old_agi is None:
                os.environ.pop("AGI_DATA_DIR", None)
            else:
                os.environ["AGI_DATA_DIR"] = old_agi


class TestFTSSanitizationAndMemoryEngine(unittest.TestCase):
    def setUp(self) -> None:
        self.tmpdir = tempfile.TemporaryDirectory()
        self.store = CognitiveStore(data_dir=self.tmpdir.name)
        self.mem = MemoryEngine(self.store)
        self.kg = KnowledgeGraph(self.store)

    def tearDown(self) -> None:
        self.tmpdir.cleanup()

    def test_fts5_sanitization_hostile_inputs(self) -> None:
        self.mem.store_memory(
            "semantic",
            "Path foo/bar baz config",
            "Handles /a/b-c:42 and foo:bar safely without syntax errors",
            tags=["fts5", "foo", "bar"],
        )

        hostile_inputs = [
            '"foo:bar" NOT baz -x/y* (a OR b) \'\'',
            "/a/b-c:42",
            "NOT OR AND NEAR NEAR/5",
            '"""" ((( ))) ^^^ *** --- :::',
            "title:injected OR content:^hack*",
            "foo\x00bar\n\t\"unclosed quote",
            "",
            "   ",
            "def fn(a: int, b: str = 'x-y/z') -> dict[str, Any]: return {a: b*2}",
            " ".join(f"tok{i}" for i in range(100)),
        ]

        conn = self.store.connect()
        try:
            for raw in hostile_inputs:
                sanitized = sanitize_fts_query(raw)
                # Ensure executing directly against FTS5 never throws OperationalError
                if sanitized:
                    rows = conn.execute(
                        "SELECT memory_id FROM memories_fts WHERE memories_fts MATCH ?",
                        (sanitized,),
                    ).fetchall()
                    self.assertIsInstance(rows, list)
                # Also verify end-to-end recall never throws
                res = self.mem.recall(raw)
                self.assertIsInstance(res, list)
        finally:
            conn.close()

        # Verify actual match on hostile input containing real tokens
        matches = self.mem.recall('"foo:bar" NOT baz -x/y* (a OR b) \'\'')
        self.assertGreaterEqual(len(matches), 1)
        self.assertIn("foo/bar", matches[0]["title"])

    def test_store_validation_and_clamping(self) -> None:
        with self.assertRaises(ValueError):
            self.mem.store_memory("invalid_tier", "Title", "Body")

        m = self.mem.store_memory(
            "semantic",
            "Clamped Values",
            "Content",
            importance=2.5,
            confidence=-0.4,
            tags=["a", "a", " b ", ""],
        )
        self.assertEqual(m["importance"], 1.0)
        self.assertEqual(m["confidence"], 0.0)
        self.assertEqual(m["tags"], ["a", "b"])

    def test_hybrid_recall_ranking_scoping_and_access_increment(self) -> None:
        m_high = self.mem.store_memory(
            "semantic",
            "SQLite WAL Concurrency Guide",
            "Use SQLite WAL journal_mode with busy_timeout and BEGIN IMMEDIATE for lock-free reads.",
            workspace="proj_a",
            tags=["sqlite", "wal", "concurrency"],
            importance=0.95,
            confidence=0.95,
        )
        m_low = self.mem.store_memory(
            "episodic",
            "SQLite note",
            "Mentioned sqlite once during standup meeting.",
            workspace="proj_a",
            tags=["notes"],
            importance=0.2,
            confidence=0.5,
        )
        m_global = self.mem.store_memory(
            "procedural",
            "Global SQLite WAL checklist",
            "Always verify SQLite WAL mode on startup across all workspaces.",
            workspace="global",
            tags=["sqlite", "wal"],
            importance=0.7,
        )
        m_other_ws = self.mem.store_memory(
            "semantic",
            "SQLite WAL in Project B",
            "SQLite WAL configuration specific to proj_b only.",
            workspace="proj_b",
            tags=["sqlite", "wal"],
            importance=0.99,
        )

        # Workspace + global scoping excludes proj_b
        results = self.mem.recall("SQLite WAL concurrency", workspace="proj_a", include_global=True)
        result_ids = [r["id"] for r in results]
        self.assertEqual(result_ids[0], m_high["id"])
        self.assertIn(m_global["id"], result_ids)
        self.assertNotIn(m_other_ws["id"], result_ids)
        self.assertGreater(results[0]["score"], results[-1]["score"])
        # Access count was incremented from 0 -> 1
        self.assertEqual(results[0]["access_count"], 1)

        # Recall again and confirm access_count increments to 2
        results2 = self.mem.recall("SQLite WAL concurrency", workspace="proj_a", include_global=True)
        self.assertEqual(results2[0]["access_count"], 2)

        # include_global=False excludes global memory
        ws_only = self.mem.recall("SQLite WAL", workspace="proj_a", include_global=False)
        ws_only_ids = [r["id"] for r in ws_only]
        self.assertNotIn(m_global["id"], ws_only_ids)
        self.assertIn(m_high["id"], ws_only_ids)

        # Tier filtering
        proc_only = self.mem.recall("SQLite WAL", workspace="proj_a", tiers=["procedural"])
        self.assertEqual([r["id"] for r in proc_only], [m_global["id"]])

        # Low-relevance note ranked below high-relevance guide
        self.assertLess(result_ids.index(m_high["id"]), result_ids.index(m_low["id"]))

    def test_recall_graph_expansion_boost(self) -> None:
        # Graph connects Redis -> SessionStore
        self.kg.upsert_edge(
            "Redis",
            "service",
            "caches",
            "SessionStore",
            "component",
            workspace="ws1",
            weight=1.0,
            evidence="architecture doc",
        )
        # Memory mentions SessionStore but does NOT mention Redis at all
        m_neighbor = self.mem.store_memory(
            "semantic",
            "SessionStore eviction anomaly",
            "SessionStore keys expire early when TTL jitter is misconfigured.",
            workspace="ws1",
            tags=["sessionstore", "ttl"],
            importance=0.8,
        )

        # Without graph expansion, querying "Redis" does not find SessionStore memory
        no_graph = self.mem.recall("Redis", workspace="ws1", expand_graph=False)
        self.assertNotIn(m_neighbor["id"], [r["id"] for r in no_graph])

        # With graph expansion, 1-hop neighbor boost surfaces SessionStore memory
        with_graph = self.mem.recall("Redis", workspace="ws1", expand_graph=True)
        self.assertIn(m_neighbor["id"], [r["id"] for r in with_graph])
        matched = next(r for r in with_graph if r["id"] == m_neighbor["id"])
        self.assertGreater(matched["score_breakdown"]["graph_boost"], 0.0)

    def test_consolidation_dedup_promotion_and_working_pruning(self) -> None:
        # Two near-duplicate episodes (Jaccard > 0.85) with procedural cues
        e1 = self.mem.store_memory(
            "episodic",
            "Fix flaky database lock",
            "How to fix database lock: always set pragma busy_timeout to 5000 before wal mode",
            workspace="app",
            tags=["sqlite", "fix"],
            importance=0.7,
        )
        e2 = self.mem.store_memory(
            "episodic",
            "Fix flaky database lock",
            "How to fix database lock: always set pragma busy_timeout to 5000 before wal mode!",
            workspace="app",
            tags=["sqlite", "wal"],
            importance=0.6,
        )
        # Two recurring non-duplicate episodes on same semantic topic
        self.mem.store_memory(
            "episodic",
            "API rate limit behavior",
            "Upstream API returns 429 after 100 requests per minute from client A",
            workspace="app",
            tags=["api", "limits"],
            importance=0.6,
        )
        self.mem.store_memory(
            "episodic",
            "API rate limit behavior",
            "Upstream API returns 429 after 100 requests per minute during burst load",
            workspace="app",
            tags=["api", "limits"],
            importance=0.65,
        )

        # Stale low-importance working memory (should be pruned)
        w_stale_low = self.mem.store_memory(
            "working",
            "Scratchpad temp note",
            "Temporary debug output",
            workspace="app",
            importance=0.3,
        )
        # Stale high-importance working memory (should be kept)
        w_stale_high = self.mem.store_memory(
            "working",
            "Critical incident hypothesis",
            "Active outage root cause tracking",
            workspace="app",
            importance=0.9,
        )
        # Fresh low-importance working memory (should be kept)
        w_fresh_low = self.mem.store_memory(
            "working",
            "Current cursor note",
            "Just noted 1 minute ago",
            workspace="app",
            importance=0.2,
        )

        old_ts = (datetime.now(timezone.utc) - timedelta(hours=48)).strftime("%Y-%m-%dT%H:%M:%S.%fZ")
        with self.store.transaction() as conn:
            conn.execute(
                "UPDATE memories SET last_accessed_at = ?, updated_at = ? WHERE id IN (?, ?)",
                (old_ts, old_ts, w_stale_low["id"], w_stale_high["id"]),
            )

        summary = self.mem.consolidate(workspace="app", working_ttl_hours=24.0)
        self.assertEqual(summary["merged_duplicates"], 1)
        self.assertGreaterEqual(summary["promoted_patterns"], 2)
        self.assertEqual(summary["pruned_working"], 1)

        # Duplicate e2 was superseded by survivor e1
        conn = self.store.connect()
        try:
            e2_row = conn.execute("SELECT superseded_by FROM memories WHERE id = ?", (e2["id"],)).fetchone()
            self.assertEqual(e2_row["superseded_by"], e1["id"])

            # Working memories: stale low pruned, stale high & fresh low remain
            remaining_work = {
                r["id"]
                for r in conn.execute(
                    "SELECT id FROM memories WHERE tier = 'working' AND workspace = 'app'"
                ).fetchall()
            }
            self.assertNotIn(w_stale_low["id"], remaining_work)
            self.assertIn(w_stale_high["id"], remaining_work)
            self.assertIn(w_fresh_low["id"], remaining_work)
        finally:
            conn.close()

        # Verify promoted tiers exist (procedural for fix, semantic for API rate limit)
        stats = self.mem.stats(workspace="app")
        self.assertGreaterEqual(stats["by_tier"]["procedural"], 1)
        self.assertGreaterEqual(stats["by_tier"]["semantic"], 1)

        # Second consolidate run should be idempotent (no duplicate promotions)
        summary2 = self.mem.consolidate(workspace="app", working_ttl_hours=24.0)
        self.assertEqual(summary2["merged_duplicates"], 0)
        self.assertEqual(summary2["promoted_patterns"], 0)
        self.assertEqual(summary2["pruned_working"], 0)

    def test_forget_supersession_and_hard_delete(self) -> None:
        m1 = self.mem.store_memory("semantic", "Legacy cache rule", "Use memcached for tokens", workspace="w")
        m2 = self.mem.store_memory("semantic", "New cache rule", "Use Redis for tokens", workspace="w")

        res_soft = self.mem.forget(m1["id"], superseded_by=m2["id"])
        self.assertTrue(res_soft["found"])
        self.assertEqual(res_soft["action"], "superseded")
        self.assertEqual(res_soft["superseded_by"], m2["id"])

        # Superseded memory must not appear in recall or recent
        recalled = self.mem.recall("memcached tokens", workspace="w")
        self.assertNotIn(m1["id"], [r["id"] for r in recalled])
        rec = self.mem.recent(workspace="w")
        self.assertEqual([r["id"] for r in rec], [m2["id"]])

        stats = self.mem.stats(workspace="w")
        self.assertEqual(stats["total_active"], 1)
        self.assertEqual(stats["total_superseded"], 1)

        # Hard delete removes row completely
        res_hard = self.mem.forget(m2["id"], hard_delete=True)
        self.assertTrue(res_hard["found"])
        self.assertEqual(res_hard["action"], "deleted")
        self.assertEqual(self.mem.stats(workspace="w")["total_active"], 0)

        # Non-existent memory
        res_missing = self.mem.forget("mem_does_not_exist")
        self.assertFalse(res_missing["found"])


class TestKnowledgeGraph(unittest.TestCase):
    def setUp(self) -> None:
        self.tmpdir = tempfile.TemporaryDirectory()
        self.store = CognitiveStore(data_dir=self.tmpdir.name)
        self.kg = KnowledgeGraph(self.store)
        self.mem = MemoryEngine(self.store)

    def tearDown(self) -> None:
        self.tmpdir.cleanup()

    def test_upsert_node_normalization_and_attribute_merge(self) -> None:
        n1 = self.kg.upsert_node(
            "Service",
            "  Auth   Gateway ",
            workspace="prod",
            attributes={"owner": "team-a", "tier": 1},
            confidence=0.7,
        )
        self.assertEqual(n1["canonical_key"], "auth gateway")
        self.assertEqual(n1["kind"], "service")

        n2 = self.kg.upsert_node(
            "service",
            "auth gateway",
            workspace="prod",
            attributes={"tier": 0, "region": "us-east1"},
            confidence=0.95,
        )
        self.assertEqual(n1["id"], n2["id"])
        self.assertEqual(n2["attributes"], {"owner": "team-a", "tier": 0, "region": "us-east1"})
        self.assertEqual(n2["confidence"], 0.95)

    def test_upsert_edge_and_multihop_bfs_neighborhood(self) -> None:
        self.kg.upsert_edge("Frontend", "app", "calls", "API Gateway", "service", workspace="sys", weight=1.0, evidence="trace1")
        self.kg.upsert_edge("API Gateway", "service", "depends_on", "Auth Service", "service", workspace="sys", weight=0.9)
        self.kg.upsert_edge("Auth Service", "service", "reads_from", "Postgres", "database", workspace="sys", weight=0.8)
        # Update existing edge evidence
        updated = self.kg.upsert_edge("Frontend", "app", "calls", "API Gateway", "service", workspace="sys", weight=1.5, evidence="trace2")
        self.assertIn("trace1", updated["evidence"])
        self.assertIn("trace2", updated["evidence"])
        self.assertEqual(updated["weight"], 1.5)

        # 1-hop from Frontend -> only API Gateway
        hop1 = self.kg.query_neighborhood("Frontend", workspace="sys", max_hops=1)
        self.assertIsNotNone(hop1["root"])
        hop1_names = {n["name"] for n in hop1["nodes"]}
        self.assertEqual(hop1_names, {"Frontend", "API Gateway"})
        self.assertEqual(len(hop1["edges"]), 1)
        self.assertEqual(len(hop1["paths"]), 1)

        # 2-hop from Frontend -> API Gateway and Auth Service (not 3-hop Postgres)
        hop2 = self.kg.query_neighborhood("Frontend", workspace="sys", max_hops=2)
        hop2_names = {n["name"] for n in hop2["nodes"]}
        self.assertEqual(hop2_names, {"Frontend", "API Gateway", "Auth Service"})
        self.assertNotIn("Postgres", hop2_names)
        self.assertEqual(len(hop2["paths"]), 2)

        # Relation filter restricts traversal
        filtered = self.kg.query_neighborhood("Frontend", workspace="sys", max_hops=3, relation_filter="calls")
        self.assertEqual({n["name"] for n in filtered["nodes"]}, {"Frontend", "API Gateway"})

        # Missing entity returns empty structure
        missing = self.kg.query_neighborhood("NonExistent", workspace="sys")
        self.assertIsNone(missing["root"])
        self.assertEqual(missing["nodes"], [])

        # Summary stats
        summary = self.kg.summary(workspace="sys")
        self.assertEqual(summary["node_count"], 4)
        self.assertEqual(summary["edge_count"], 3)
        self.assertEqual(summary["nodes_by_kind"]["service"], 2)

    def test_find_contradictions_edges_and_semantic_memories(self) -> None:
        # 1. Explicit contradicts edge
        self.kg.upsert_edge(
            "Claim A",
            "claim",
            "contradicts",
            "Claim B",
            "claim",
            workspace="audit",
            evidence="bench mismatch",
        )

        # 2. Conflicting active semantic memories (overlapping subject + opposing claims)
        m_pos = self.mem.store_memory(
            "semantic",
            "SQLite WAL deployment policy",
            "WAL mode should always be enabled for concurrent SQLite workloads.",
            workspace="audit",
            tags=["sqlite", "wal"],
        )
        m_neg = self.mem.store_memory(
            "semantic",
            "SQLite WAL deployment policy",
            "WAL mode must be disabled and never used for SQLite workloads.",
            workspace="audit",
            tags=["sqlite", "wal"],
        )

        # 3. Agreeing semantic memories should NOT conflict
        self.mem.store_memory(
            "semantic",
            "Logging format standard",
            "Structured JSON logs are enabled in production.",
            workspace="audit",
            tags=["logging"],
        )
        self.mem.store_memory(
            "semantic",
            "Logging format standard",
            "Production services emit structured JSON logs with timestamps.",
            workspace="audit",
            tags=["logging"],
        )

        contradictions = self.kg.find_contradictions(workspace="audit")
        types = [c["type"] for c in contradictions]
        self.assertIn("kg_edge", types)
        self.assertIn("semantic_memory_conflict", types)

        mem_conflicts = [c for c in contradictions if c["type"] == "semantic_memory_conflict"]
        self.assertEqual(len(mem_conflicts), 1)
        self.assertEqual(set(mem_conflicts[0]["memory_ids"]), {m_pos["id"], m_neg["id"]})

        # Superseding one of the conflicting memories resolves the semantic conflict
        self.mem.forget(m_neg["id"], superseded_by=m_pos["id"])
        after = self.kg.find_contradictions(workspace="audit")
        self.assertEqual([c for c in after if c["type"] == "semantic_memory_conflict"], [])


class TestWALConcurrency(unittest.TestCase):
    def setUp(self) -> None:
        self.tmpdir = tempfile.TemporaryDirectory()
        self.db_path = Path(self.tmpdir.name) / "stress.db"
        self.store = CognitiveStore(db_path=self.db_path)

    def tearDown(self) -> None:
        self.tmpdir.cleanup()

    def test_multithreaded_concurrent_reads_and_writes(self) -> None:
        mem = MemoryEngine(self.store)
        kg = KnowledgeGraph(self.store)
        errors: list[str] = []
        n_threads = 8
        iters = 15

        def worker(tid: int) -> None:
            try:
                for i in range(iters):
                    mem.store_memory(
                        "episodic",
                        f"Thread {tid} event {i}",
                        f"Thread {tid} concurrent WAL write payload iteration {i}",
                        workspace="mt",
                        tags=[f"t{tid}"],
                    )
                    kg.upsert_edge(
                        f"ThreadNode-{tid}",
                        "agent",
                        "observed",
                        f"Target-{i % 5}",
                        "resource",
                        workspace="mt",
                    )
                    if i % 2 == 0:
                        mem.recall(f"Thread {tid} payload", workspace="mt", limit=4)
                        kg.query_neighborhood(f"ThreadNode-{tid}", workspace="mt", max_hops=1)
            except BaseException as exc:  # pragma: no cover
                errors.append(f"thread {tid}: {type(exc).__name__}: {exc}")

        threads = [threading.Thread(target=worker, args=(t,)) for t in range(n_threads)]
        for t in threads:
            t.start()
        for t in threads:
            t.join()

        self.assertEqual(errors, [], f"Concurrency errors occurred: {errors}")
        stats = mem.stats(workspace="mt")
        self.assertEqual(stats["total_active"], n_threads * iters)
        kg_summary = kg.summary(workspace="mt")
        self.assertEqual(kg_summary["node_count"], n_threads + 5)

    def test_multiprocess_concurrent_reads_and_writes(self) -> None:
        ctx = multiprocessing.get_context("spawn")
        err_queue: multiprocessing.Queue = ctx.Queue()
        n_procs = 4
        iters = 12

        procs = [
            ctx.Process(
                target=_mp_worker,
                args=(str(self.db_path), pid, iters, err_queue),
            )
            for pid in range(n_procs)
        ]
        for p in procs:
            p.start()
        for p in procs:
            p.join(timeout=60)
            self.assertEqual(p.exitcode, 0, f"Worker process exited with {p.exitcode}")

        errors: list[str] = []
        while not err_queue.empty():
            errors.append(err_queue.get())
        self.assertEqual(errors, [], f"Multiprocess WAL errors: {errors}")

        mem = MemoryEngine(self.store)
        stats = mem.stats(workspace="stress")
        self.assertEqual(stats["total_active"], n_procs * iters)


if __name__ == "__main__":
    unittest.main()
