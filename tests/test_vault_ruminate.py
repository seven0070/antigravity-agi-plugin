"""Unit tests for BrainVaultEngine, starter templates, and transcript rumination."""

from __future__ import annotations

import json
import os
import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path

from core import BrainVaultEngine, CognitiveStore, KnowledgeGraph, MemoryEngine, extract_conversations
from core.vault import PLUGIN_ROOT, TEMPLATE_DIR, WIKILINK_RE

EXPECTED_PRINCIPLES: tuple[str, ...] = (
    "boundary-discipline.md",
    "cost-aware-delegation.md",
    "encode-lessons-in-structure.md",
    "exhaust-the-design-space.md",
    "experience-first.md",
    "fix-root-causes.md",
    "foundational-thinking.md",
    "guard-the-context-window.md",
    "make-operations-idempotent.md",
    "migrate-callers-then-delete-legacy-apis.md",
    "never-block-on-the-human.md",
    "outcome-oriented-execution.md",
    "prove-it-works.md",
    "redesign-from-first-principles.md",
    "serialize-shared-state-mutations.md",
    "subtract-before-you-add.md",
)


class TestBrainTemplateAndNotice(unittest.TestCase):
    """Verify starter brain_template assets and MIT NOTICE attribution."""

    def test_brain_template_contains_all_16_principles_and_indexes(self) -> None:
        self.assertTrue(TEMPLATE_DIR.is_dir())
        self.assertTrue((TEMPLATE_DIR / "index.md").is_file())
        self.assertTrue((TEMPLATE_DIR / "principles.md").is_file())
        self.assertTrue((TEMPLATE_DIR / "plans" / "index.md").is_file())

        principles_dir = TEMPLATE_DIR / "principles"
        self.assertTrue(principles_dir.is_dir())
        actual = sorted(p.name for p in principles_dir.glob("*.md"))
        self.assertEqual(len(actual), 16)
        self.assertEqual(actual, sorted(EXPECTED_PRINCIPLES))

    def test_notice_credits_poteto_brainmaxxing(self) -> None:
        notice_path = PLUGIN_ROOT / "NOTICE"
        self.assertTrue(notice_path.is_file())
        text = notice_path.read_text(encoding="utf-8")
        self.assertIn("poteto/brainmaxxing", text)
        self.assertIn("MIT License", text)
        self.assertIn("Lauren Tan", text)


class TestBrainVaultEngine(unittest.TestCase):
    """Verify BrainVaultEngine lifecycle, security, indexing, sync, and auditing."""

    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)
        self.data_dir = self.root / "data"
        self.store = CognitiveStore(data_dir=self.data_dir)
        self.vault = BrainVaultEngine(self.store)

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def test_resolve_vault_dir_precedence(self) -> None:
        # Default fallback -> store.data_dir / "brain"
        default_dir = self.vault.resolve_vault_dir()
        self.assertEqual(default_dir, (self.data_dir / "brain").resolve())

        # Workspace with brain/ subdirectory
        ws = self.root / "my_repo"
        (ws / "brain").mkdir(parents=True)
        ws_dir = self.vault.resolve_vault_dir(workspace=str(ws))
        self.assertEqual(ws_dir, (ws / "brain").resolve())

        # Workspace without brain/ falls back to store.data_dir / "brain"
        ws_no_brain = self.root / "other_repo"
        ws_no_brain.mkdir()
        self.assertEqual(
            self.vault.resolve_vault_dir(workspace=str(ws_no_brain)),
            (self.data_dir / "brain").resolve(),
        )

        # Explicit dir takes highest precedence
        explicit = self.root / "custom_vault"
        self.assertEqual(
            self.vault.resolve_vault_dir(workspace=str(ws), explicit_dir=explicit),
            explicit.resolve(),
        )

    def test_init_vault_seeds_and_preserves_user_notes(self) -> None:
        vdir = self.root / "vault"
        res1 = self.vault.init_vault(vault_dir=vdir, seed_principles=True, force=False)

        self.assertEqual(Path(res1["vault_dir"]), vdir.resolve())
        self.assertEqual(res1["total_notes"], 18)  # 16 principles + principles.md + plans/index.md
        self.assertTrue(res1["index_rebuilt"])
        self.assertEqual(len(res1["seeded_files"]), 19)  # 18 notes + index.md
        self.assertTrue((vdir / "codebase").is_dir())
        self.assertTrue((vdir / "plans").is_dir())
        self.assertTrue((vdir / "principles").is_dir())

        # Customize an existing principle and add a user note
        custom_principle = vdir / "principles" / "fix-root-causes.md"
        custom_text = "# Fix Root Causes\n\nCustom user override.\n"
        custom_principle.write_text(custom_text, encoding="utf-8")

        user_note = vdir / "codebase" / "custom-note.md"
        user_note.write_text("# Custom Note\n\nUser owned.\n", encoding="utf-8")

        # Re-running init_vault with force=False must NEVER overwrite user edits
        res2 = self.vault.init_vault(vault_dir=vdir, seed_principles=True, force=False)
        self.assertEqual(res2["seeded_files"], [])
        self.assertEqual(custom_principle.read_text(encoding="utf-8"), custom_text)
        self.assertEqual(user_note.read_text(encoding="utf-8"), "# Custom Note\n\nUser owned.\n")
        self.assertEqual(res2["total_notes"], 19)
        self.assertTrue(res2["index_rebuilt"])  # picked up custom-note.md

        # Re-running again with no changes is completely idempotent
        res3 = self.vault.init_vault(vault_dir=vdir, seed_principles=True, force=False)
        self.assertEqual(res3["seeded_files"], [])
        self.assertFalse(res3["index_rebuilt"])

        # force=True restores template files
        res4 = self.vault.init_vault(vault_dir=vdir, seed_principles=True, force=True)
        self.assertIn("principles/fix-root-causes.md", res4["seeded_files"])
        self.assertNotEqual(custom_principle.read_text(encoding="utf-8"), custom_text)

    def test_write_note_and_idempotent_rebuild_index(self) -> None:
        vdir = self.root / "vault"
        self.vault.init_vault(vault_dir=vdir)

        written = self.vault.write_note(
            "codebase/auth-flow",
            "# Auth Flow\n\nFollows [[principles/boundary-discipline]] and [[principles/fix-root-causes#pattern|Root Causes]].\n",
            vault_dir=vdir,
            workspace="proj-a",
            sync_memory=True,
        )
        self.assertEqual(written["path"], "codebase/auth-flow.md")
        self.assertTrue(written["index_rebuilt"])
        self.assertTrue(written["synced"])
        self.assertEqual(
            written["wikilinks"],
            ["principles/boundary-discipline", "principles/fix-root-causes"],
        )
        self.assertEqual(written["line_count"], 3)

        index_content = (vdir / "index.md").read_text(encoding="utf-8")
        self.assertIn("# Brain", index_content)
        self.assertIn("## Codebase", index_content)
        self.assertIn("- [[codebase/auth-flow]]", index_content)
        self.assertIn("## Principles", index_content)
        self.assertIn("## Plans", index_content)
        self.assertIn("## Other", index_content)
        self.assertIn("- [[principles]]", index_content)

        # Second rebuild_index is a no-op
        idx2 = self.vault.rebuild_index(vault_dir=vdir)
        self.assertFalse(idx2["changed"])
        self.assertEqual(idx2["indexed_count"], 19)

        # Updating existing note does not change index membership
        written2 = self.vault.write_note(
            "codebase/auth-flow.md",
            "# Auth Flow\n\nUpdated body referencing [[principles/prove-it-works]].\n",
            vault_dir=vdir,
            workspace="proj-a",
            sync_memory=True,
        )
        self.assertFalse(written2["index_rebuilt"])

    def test_write_note_validation_rejects_bad_paths(self) -> None:
        vdir = self.root / "vault"
        self.vault.init_vault(vault_dir=vdir)

        bad_paths = [
            "index.md",
            "index",
            "../outside.md",
            "/etc/passwd",
            "codebase/UpperCase.md",
            "codebase/has spaces.md",
            "codebase/under_score.md",
            "codebase/-leading-dash.md",
            "codebase/bad.MD",
            "",
        ]
        for bad in bad_paths:
            with self.subTest(bad_path=bad):
                with self.assertRaises(ValueError):
                    self.vault.write_note(bad, "# Bad\n", vault_dir=vdir)

        # Symlink escape on write_note must also be rejected
        outside_dir = self.root / "outside_dir"
        outside_dir.mkdir()
        (vdir / "escape-dir").symlink_to(outside_dir)
        with self.assertRaises(ValueError):
            self.vault.write_note("escape-dir/pwned.md", "# Nope\n", vault_dir=vdir)

    def test_read_note_formats_and_security_guards(self) -> None:
        vdir = self.root / "vault"
        self.vault.init_vault(vault_dir=vdir)

        for ref in (
            "[[principles/fix-root-causes]]",
            "[[principles/fix-root-causes#restart-bugs]]",
            "[[principles/fix-root-causes|Fix Root Causes]]",
            "[[principles/fix-root-causes#pattern|Pattern]]",
            "principles/fix-root-causes",
            "principles/fix-root-causes.md",
        ):
            with self.subTest(note_ref=ref):
                note = self.vault.read_note(ref, vault_dir=vdir)
                self.assertEqual(note["path"], "principles/fix-root-causes.md")
                self.assertEqual(note["title"], "Fix Root Causes")
                self.assertIn("root cause", note["content"].lower())
                self.assertGreater(note["line_count"], 5)

        # Traversal and absolute paths rejected with ValueError
        for bad_ref in (
            "../secret.md",
            "[[../secret]]",
            "principles/../../etc/passwd",
            "/etc/passwd",
            "[[/etc/passwd]]",
            "",
        ):
            with self.subTest(bad_ref=bad_ref):
                with self.assertRaises(ValueError):
                    self.vault.read_note(bad_ref, vault_dir=vdir)

        # Symlink escape (to existing outside file AND dangling outside file) rejected with ValueError
        outside_file = self.root / "outside-secret.md"
        outside_file.write_text("# Top Secret\n", encoding="utf-8")
        (vdir / "codebase" / "leak.md").symlink_to(outside_file)
        with self.assertRaises(ValueError):
            self.vault.read_note("codebase/leak", vault_dir=vdir)

        (vdir / "codebase" / "dangling-leak.md").symlink_to(self.root / "nonexistent-outside.md")
        with self.assertRaises(ValueError):
            self.vault.read_note("codebase/dangling-leak", vault_dir=vdir)

        # Missing note raises FileNotFoundError
        with self.assertRaises(FileNotFoundError):
            self.vault.read_note("codebase/does-not-exist", vault_dir=vdir)

    def test_sync_to_cognitive_store_idempotent_and_queryable(self) -> None:
        vdir = self.root / "vault"
        self.vault.init_vault(vault_dir=vdir)
        self.vault.write_note(
            "codebase/payments-ledger",
            "# Payments Ledger\n\nUses idempotent ledger keys per [[principles/make-operations-idempotent]].\n",
            vault_dir=vdir,
            workspace="fin-ws",
            sync_memory=False,
        )

        # First full sync: 16 principles + principles.md + codebase/payments-ledger.md = 18 notes
        # (index.md and plans/index.md are skipped)
        sync1 = self.vault.sync_to_cognitive_store(vault_dir=vdir, workspace="fin-ws")
        self.assertEqual(sync1["notes_synced"], 18)
        self.assertEqual(sync1["notes_created"], 18)
        self.assertEqual(sync1["notes_updated"], 0)
        self.assertGreaterEqual(sync1["edges_synced"], 17)  # 16 from principles.md + 1 from payments-ledger

        # Second full sync must be 100% idempotent (0 new creations, 0 duplicates in DB)
        sync2 = self.vault.sync_to_cognitive_store(vault_dir=vdir, workspace="fin-ws")
        self.assertEqual(sync2["notes_synced"], 18)
        self.assertEqual(sync2["notes_created"], 0)
        self.assertEqual(sync2["notes_updated"], 18)

        conn = self.store.connect()
        try:
            mem_count = conn.execute(
                "SELECT COUNT(*) FROM memories WHERE workspace = 'fin-ws' AND superseded_by IS NULL"
            ).fetchone()[0]
            fts_count = conn.execute("SELECT COUNT(*) FROM memories_fts").fetchone()[0]
            proc_count = conn.execute(
                "SELECT COUNT(*) FROM memories WHERE workspace = 'fin-ws' AND tier = 'procedural'"
            ).fetchone()[0]
            sem_count = conn.execute(
                "SELECT COUNT(*) FROM memories WHERE workspace = 'fin-ws' AND tier = 'semantic'"
            ).fetchone()[0]
        finally:
            conn.close()

        self.assertEqual(mem_count, 18)
        self.assertEqual(fts_count, 18)
        self.assertEqual(proc_count, 16)  # principles/*
        self.assertEqual(sem_count, 2)    # principles.md + codebase/payments-ledger.md

        # Verify MemoryEngine.recall finds synced brain notes
        mem_engine = MemoryEngine(self.store)
        recalled = mem_engine.recall("idempotent ledger keys", workspace="fin-ws", limit=5)
        self.assertTrue(recalled)
        sources = [r["source"] for r in recalled]
        self.assertIn("brain_vault:codebase/payments-ledger", sources)

        # Verify KnowledgeGraph.query_neighborhood traverses wikilink edges
        kg = KnowledgeGraph(self.store)
        hood = kg.query_neighborhood("principles", workspace="fin-ws", max_hops=1, limit=30)
        self.assertIsNotNone(hood["root"])
        self.assertEqual(hood["root"]["kind"], "brain_note")
        linked_names = {n["name"] for n in hood["nodes"]}
        self.assertIn("principles/fix-root-causes", linked_names)
        self.assertIn("principles/make-operations-idempotent", linked_names)
        self.assertEqual(len(hood["edges"]), 16)

        # Updating a note removes stale edges and keeps zero duplicate memories
        self.vault.write_note(
            "codebase/payments-ledger",
            "# Payments Ledger\n\nNow follows [[principles/prove-it-works]].\n",
            vault_dir=vdir,
            workspace="fin-ws",
            sync_memory=True,
        )
        ledger_hood = kg.query_neighborhood("codebase/payments-ledger", workspace="fin-ws", max_hops=1)
        dst_names = {e["dst_name"] for e in ledger_hood["edges"]}
        self.assertEqual(dst_names, {"principles/prove-it-works"})

    def test_audit_vault_and_snapshot(self) -> None:
        vdir = self.root / "vault"
        self.vault.init_vault(vault_dir=vdir)

        clean_audit = self.vault.audit_vault(vault_dir=vdir, max_lines=60)
        self.assertEqual(clean_audit["orphans"], [])
        self.assertEqual(clean_audit["broken_wikilinks"], [])
        self.assertEqual(clean_audit["oversized_notes"], [])
        self.assertTrue(clean_audit["index_in_sync"])

        # Introduce an orphan (directly on disk without updating index.md, with a self-link)
        orphan_path = vdir / "codebase" / "lonely-note.md"
        orphan_path.write_text("# Lonely\n\nSelf link [[codebase/lonely-note]] and [[missing/target]].\n", encoding="utf-8")

        # Introduce an oversized note (> 60 lines) via write_note? Wait: write_note rebuilds index,
        # so write it directly first to test both orphan + index_in_sync == False simultaneously.
        big_lines = ["# Huge Note"] + [f"Line {i}" for i in range(1, 70)]
        big_path = vdir / "codebase" / "huge-note.md"
        big_path.write_text("\n".join(big_lines) + "\n", encoding="utf-8")

        snap_file = self.root / "snapshots" / "vault-snapshot.txt"
        audit = self.vault.audit_vault(vault_dir=vdir, max_lines=60, snapshot_path=snap_file)

        self.assertFalse(audit["index_in_sync"])
        self.assertIn("codebase/lonely-note.md", audit["orphans"])
        self.assertIn("codebase/huge-note.md", audit["orphans"])
        self.assertEqual(
            audit["broken_wikilinks"],
            [{"source": "codebase/lonely-note.md", "target": "missing/target"}],
        )
        self.assertEqual(
            audit["oversized_notes"],
            [{"path": "codebase/huge-note.md", "lines": 70}],
        )
        self.assertEqual(audit["snapshot_path"], str(snap_file.resolve()))
        self.assertTrue(snap_file.is_file())

        snap_text = snap_file.read_text(encoding="utf-8")
        self.assertIn("=== codebase/huge-note.md ===\n", snap_text)
        self.assertIn("=== principles/fix-root-causes.md ===\n", snap_text)
        # Verify sorted ordering
        idx_codebase = snap_text.index("=== codebase/huge-note.md ===")
        idx_principles = snap_text.index("=== principles/fix-root-causes.md ===")
        self.assertLess(idx_codebase, idx_principles)

    def test_wikilink_regex_contract(self) -> None:
        sample = "See [[a/b]], [[c/d#heading]], [[e/f|Alias]], and [[g/h#sec|Label]]."
        self.assertEqual(WIKILINK_RE.findall(sample), ["a/b", "c/d", "e/f", "g/h"])


class TestRuminateExtractor(unittest.TestCase):
    """Verify Antigravity + Claude conversation JSONL extraction, filtering, redaction, and batching."""

    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)
        self.src_dir = self.root / "transcripts"
        self.out_dir = self.root / "extracted"
        self.src_dir.mkdir()

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def _write_jsonl(self, rel_path: str, records: list[dict], mtime_date: str | None = None) -> Path:
        fpath = self.src_dir / rel_path
        fpath.parent.mkdir(parents=True, exist_ok=True)
        payload = "\n".join(json.dumps(r) for r in records) + "\n"
        fpath.write_text(payload, encoding="utf-8")
        if mtime_date:
            dt = datetime.fromisoformat(f"{mtime_date}T12:00:00+00:00").astimezone(timezone.utc)
            ts = dt.timestamp()
            os.utime(fpath, (ts, ts))
        return fpath

    def test_extracts_claude_and_antigravity_skips_duplicates_and_redacts_secrets(self) -> None:
        # 1. Claude Code JSONL fixture with secrets, system-reminder, isMeta, and tool blocks
        self._write_jsonl(
            "claude_project/session-uuid-1.jsonl",
            [
                {
                    "type": "user",
                    "isMeta": True,
                    "message": {"content": "Meta wrapper message that should be skipped entirely"},
                },
                {
                    "type": "user",
                    "message": {
                        "content": "<system-reminder>Internal prompt noise</system-reminder>"
                    },
                },
                {
                    "type": "user",
                    "message": {
                        "content": (
                            "Please debug auth with key AIzaSyD1234567890abcdef and "
                            "sk-proj-SecretToken1234567890 plus ghp_abc123XYZ789012345 and "
                            "nvapi-SecretNvidiaKey1234567890."
                        )
                    },
                },
                {
                    "type": "assistant",
                    "message": {
                        "content": [
                            {"type": "tool_use", "name": "bash", "input": {"cmd": "ls"}},
                            {
                                "type": "text",
                                "text": "I traced the root cause to stale token caching in Bearer eyJhbGciOiJIUzI1NiIsInR5cCI6IkpXVCJ9.",
                            },
                        ]
                    },
                },
            ],
            mtime_date="2026-05-10",
        )

        # 2. Antigravity transcript.jsonl + sibling transcript_full.jsonl (full must be skipped!)
        conv_dir = "conv-abc/.system_generated/logs"
        self._write_jsonl(
            f"{conv_dir}/transcript.jsonl",
            [
                {
                    "step": {
                        "type": "CORTEX_STEP_TYPE_USER_INPUT",
                        "userInput": {
                            "items": [{"text": "Refactor the vault indexer to be atomic and deterministic."}]
                        },
                    }
                },
                {
                    "role": "tool",
                    "content": "Tool stdout noise that must be ignored completely.",
                },
                {
                    "type": "CORTEX_STEP_TYPE_PLANNER_RESPONSE",
                    "plannerResponse": {
                        "response": "Implemented atomic temp-file writes and deterministic sorting for index.md."
                    },
                },
                {
                    "sender": "user",
                    "text": "Verify idempotency by running rebuild_index twice in a row.",
                },
                {
                    "role": "model",
                    "parts": [{"text": "Confirmed second rebuild_index returns changed=False with zero diff."}],
                },
            ],
            mtime_date="2026-05-12",
        )
        self._write_jsonl(
            f"{conv_dir}/transcript_full.jsonl",
            [
                {
                    "role": "user",
                    "content": "DUPLICATE_FULL_TRANSCRIPT_MARKER should never be extracted when transcript.jsonl exists.",
                }
            ],
            mtime_date="2026-05-12",
        )

        # 3. Standalone transcript_full.jsonl (no sibling transcript.jsonl -> SHOULD be extracted)
        self._write_jsonl(
            "conv-solo/.system_generated/logs/transcript_full.jsonl",
            [
                {
                    "role": "user",
                    "content": "Standalone full transcript conversation should still be included when compact file is absent.",
                },
                {
                    "role": "assistant",
                    "content": "Extracted standalone full transcript response successfully.",
                },
            ],
            mtime_date="2026-05-11",
        )

        # 4. Tiny file below min_size (should be filtered out)
        self._write_jsonl(
            "tiny/small.jsonl",
            [{"role": "user", "content": "Too small"}],
            mtime_date="2026-05-12",
        )

        res = extract_conversations(
            self.src_dir,
            self.out_dir,
            batches=2,
            min_size=150,
        )

        # 4 scanned: session-uuid-1, conv-abc/transcript, conv-solo/transcript_full, tiny/small
        # (conv-abc/transcript_full skipped at discovery)
        self.assertEqual(res["files_scanned"], 4)
        self.assertEqual(res["conversations_extracted"], 3)
        self.assertEqual(len(res["batches"]), 2)
        self.assertEqual(sum(b["count"] for b in res["batches"]), 3)

        # Verify manifests exist and list valid files
        for batch in res["batches"]:
            mpath = Path(batch["manifest"])
            self.assertTrue(mpath.is_file())
            listed = [line for line in mpath.read_text(encoding="utf-8").splitlines() if line]
            self.assertEqual(listed, batch["files"])
            for f in listed:
                self.assertTrue(Path(f).is_file())

        all_extracted_text = "\n".join(
            p.read_text(encoding="utf-8") for p in sorted(self.out_dir.glob("*.txt"))
        )
        # Verify both Claude & Antigravity turns extracted
        self.assertIn("[USER]: Refactor the vault indexer to be atomic and deterministic.", all_extracted_text)
        self.assertIn("[ASSISTANT]: Implemented atomic temp-file writes", all_extracted_text)
        self.assertIn("[USER]: Verify idempotency by running rebuild_index twice", all_extracted_text)
        self.assertIn("[ASSISTANT]: Confirmed second rebuild_index returns changed=False", all_extracted_text)
        self.assertIn("Standalone full transcript conversation", all_extracted_text)

        # Verify noise and duplicate transcript_full skipped
        self.assertNotIn("DUPLICATE_FULL_TRANSCRIPT_MARKER", all_extracted_text)
        self.assertNotIn("Meta wrapper message", all_extracted_text)
        self.assertNotIn("Internal prompt noise", all_extracted_text)
        self.assertNotIn("Tool stdout noise", all_extracted_text)

        # Verify ALL secret tokens were redacted
        for secret in (
            "AIzaSyD1234567890abcdef",
            "sk-proj-SecretToken1234567890",
            "ghp_abc123XYZ789012345",
            "nvapi-SecretNvidiaKey1234567890",
            "eyJhbGciOiJIUzI1NiIsInR5cCI6IkpXVCJ9",
        ):
            self.assertNotIn(secret, all_extracted_text)
        self.assertIn("[REDACTED]", all_extracted_text)

    def test_date_range_filtering(self) -> None:
        self._write_jsonl(
            "d1.jsonl",
            [{"role": "user", "content": "Conversation from May 1 with plenty of padding characters to exceed min size threshold."}],
            mtime_date="2026-05-01",
        )
        self._write_jsonl(
            "d2.jsonl",
            [{"role": "user", "content": "Conversation from May 15 with plenty of padding characters to exceed min size threshold."}],
            mtime_date="2026-05-15",
        )
        self._write_jsonl(
            "d3.jsonl",
            [{"role": "user", "content": "Conversation from May 30 with plenty of padding characters to exceed min size threshold."}],
            mtime_date="2026-05-30",
        )

        out_mid = self.root / "out_mid"
        res = extract_conversations(
            self.src_dir,
            out_mid,
            batches=3,
            from_date="2026-05-10",
            to_date="2026-05-20",
            min_size=50,
        )
        self.assertEqual(res["files_scanned"], 3)
        self.assertEqual(res["conversations_extracted"], 1)
        extracted_files = list(out_mid.glob("*.txt"))
        self.assertEqual(len(extracted_files), 1)
        self.assertIn("May 15", extracted_files[0].read_text(encoding="utf-8"))


if __name__ == "__main__":
    unittest.main()
