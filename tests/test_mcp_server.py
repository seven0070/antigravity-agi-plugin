"""Live-subprocess E2E unittest suite for the Antigravity AGI MCP server, doctor, and installer."""

from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from typing import Any

PLUGIN_ROOT = Path(__file__).resolve().parent.parent
SERVER_SCRIPT = PLUGIN_ROOT / "server" / "mcp_server.py"
DOCTOR_SCRIPT = PLUGIN_ROOT / "scripts" / "doctor.py"
INSTALL_SCRIPT = PLUGIN_ROOT / "scripts" / "install.sh"

EXPECTED_TOOLS = (
    "memory_store",
    "memory_recall",
    "memory_consolidate",
    "memory_forget",
    "graph_upsert_node",
    "graph_upsert_edge",
    "graph_query",
    "graph_contradictions",
    "goal_create",
    "goal_update",
    "goal_tree",
    "hypothesis_record",
    "hypothesis_evaluate",
    "blackboard_post",
    "blackboard_read",
    "blackboard_resolve",
    "skill_propose",
    "skill_validate",
    "skill_promote",
    "skill_rollback",
    "skill_telemetry",
    "cognitive_status",
    "external_reason",
    "vault_init",
    "vault_read",
    "vault_write",
    "vault_reindex",
    "vault_audit",
    "ruminate_extract",
)

EXPECTED_RESOURCES = (
    "agi://status",
    "agi://goals/active",
    "agi://memory/recent",
    "agi://graph/summary",
    "agi://brain/index",
    "agi://brain/principles",
)


class _MCPSubprocessClient:
    """Minimal live-subprocess MCP JSON-RPC 2.0 client supporting jsonl and Content-Length."""

    def __init__(
        self,
        data_dir: Path,
        *,
        framing: str = "jsonl",
        extra_env: dict[str, str] | None = None,
        unset_keys: tuple[str, ...] = ("PLUGIN_DATA", "GEMINI_API_KEY", "NVIDIA_API_KEY"),
    ) -> None:
        self.framing = framing
        self._next_id = 1
        env = dict(os.environ)
        for key in unset_keys:
            env.pop(key, None)
        env["AGI_DATA_DIR"] = str(data_dir)
        env["PYTHONUNBUFFERED"] = "1"
        if extra_env:
            env.update(extra_env)

        self.proc = subprocess.Popen(
            [sys.executable, "-u", str(SERVER_SCRIPT)],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            cwd=str(PLUGIN_ROOT),
            env=env,
        )
        assert self.proc.stdin is not None
        assert self.proc.stdout is not None
        assert self.proc.stderr is not None

    def send_raw(self, payload: dict[str, Any]) -> None:
        body = json.dumps(payload, separators=(",", ":")).encode("utf-8")
        assert self.proc.stdin is not None
        if self.framing == "content-length":
            frame = f"Content-Length: {len(body)}\r\n\r\n".encode("ascii") + body
        else:
            frame = body + b"\n"
        self.proc.stdin.write(frame)
        self.proc.stdin.flush()

    def recv(self) -> dict[str, Any]:
        assert self.proc.stdout is not None
        assert self.proc.stderr is not None
        if self.framing == "content-length":
            headers: dict[str, str] = {}
            while True:
                line = self.proc.stdout.readline()
                if not line:
                    err = self.proc.stderr.read().decode("utf-8", errors="replace")
                    raise AssertionError(f"Unexpected EOF waiting for headers; stderr={err!r}")
                if line in (b"\r\n", b"\n"):
                    break
                if b":" not in line:
                    raise AssertionError(f"Expected Content-Length header, got {line!r}")
                k, v = line.split(b":", 1)
                headers[k.decode("ascii").strip().lower()] = v.decode("ascii").strip()
            if "content-length" not in headers:
                raise AssertionError(f"Missing Content-Length header in response: {headers!r}")
            length = int(headers["content-length"])
            chunks: list[bytes] = []
            remaining = length
            while remaining > 0:
                chunk = self.proc.stdout.read(remaining)
                if not chunk:
                    raise AssertionError("Unexpected EOF reading Content-Length body")
                chunks.append(chunk)
                remaining -= len(chunk)
            return json.loads(b"".join(chunks).decode("utf-8"))

        line = self.proc.stdout.readline()
        if not line:
            err = self.proc.stderr.read().decode("utf-8", errors="replace")
            raise AssertionError(f"Unexpected EOF waiting for JSONL line; stderr={err!r}")
        if line.lower().startswith(b"content-length:"):
            raise AssertionError(f"Server replied with Content-Length to JSONL client: {line!r}")
        return json.loads(line.decode("utf-8"))

    def request(self, method: str, params: dict[str, Any] | None = None) -> dict[str, Any]:
        req_id = self._next_id
        self._next_id += 1
        msg: dict[str, Any] = {"jsonrpc": "2.0", "id": req_id, "method": method}
        if params is not None:
            msg["params"] = params
        self.send_raw(msg)
        resp = self.recv()
        if resp.get("id") != req_id:
            raise AssertionError(f"Mismatched JSON-RPC id: expected {req_id}, got {resp!r}")
        return resp

    def notify(self, method: str, params: dict[str, Any] | None = None) -> None:
        msg: dict[str, Any] = {"jsonrpc": "2.0", "method": method}
        if params is not None:
            msg["params"] = params
        self.send_raw(msg)

    def handshake(self, protocol_version: str = "2025-03-26") -> dict[str, Any]:
        resp = self.request(
            "initialize",
            {
                "protocolVersion": protocol_version,
                "capabilities": {},
                "clientInfo": {"name": "test-client", "version": "1.0.0"},
            },
        )
        self.notify("notifications/initialized", {})
        return resp

    def call_tool(self, name: str, arguments: dict[str, Any] | None = None) -> tuple[bool, Any, dict[str, Any]]:
        resp = self.request("tools/call", {"name": name, "arguments": arguments or {}})
        if "error" in resp:
            return True, resp["error"], resp
        result = resp["result"]
        is_error = bool(result.get("isError", False))
        text = result["content"][0]["text"]
        return is_error, json.loads(text), resp

    def close(self) -> tuple[int, str]:
        assert self.proc.stdin is not None
        assert self.proc.stdout is not None
        assert self.proc.stderr is not None
        try:
            self.proc.stdin.close()
        except OSError:
            pass
        self.proc.wait(timeout=10)
        stderr_text = self.proc.stderr.read().decode("utf-8", errors="replace")
        try:
            self.proc.stdout.close()
        except OSError:
            pass
        try:
            self.proc.stderr.close()
        except OSError:
            pass
        return self.proc.returncode, stderr_text


class MCPServerEndToEndTests(unittest.TestCase):
    """Comprehensive live-subprocess tests for the MCP server, doctor, and installer."""

    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory(prefix="agi_mcp_test_")
        self.tmp_dir = Path(self._tmp.name)
        self.data_dir = self.tmp_dir / "data"
        self.data_dir.mkdir(parents=True, exist_ok=True)

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def test_jsonl_handshake_tools_and_resources_list(self) -> None:
        client = _MCPSubprocessClient(self.data_dir, framing="jsonl")
        try:
            init_resp = client.handshake("2025-03-26")
            self.assertEqual(init_resp["jsonrpc"], "2.0")
            init_result = init_resp["result"]
            self.assertEqual(init_result["protocolVersion"], "2025-03-26")
            self.assertEqual(init_result["capabilities"], {"tools": {}, "resources": {}})
            self.assertEqual(
                init_result["serverInfo"],
                {"name": "antigravity-agi", "version": "1.1.0"},
            )

            ping_resp = client.request("ping", {})
            self.assertEqual(ping_resp["result"], {})

            tools_resp = client.request("tools/list", {})
            tools = tools_resp["result"]["tools"]
            self.assertEqual(len(tools), 29)
            self.assertEqual([t["name"] for t in tools], list(EXPECTED_TOOLS))
            for tool in tools:
                self.assertIn("description", tool)
                self.assertIn("inputSchema", tool)
                self.assertEqual(tool["inputSchema"].get("type"), "object")

            res_resp = client.request("resources/list", {})
            resources = res_resp["result"]["resources"]
            self.assertEqual(len(resources), 6)
            self.assertEqual([r["uri"] for r in resources], list(EXPECTED_RESOURCES))
            for res in resources:
                self.assertEqual(res["mimeType"], "application/json")
                self.assertTrue(res["name"])
                self.assertTrue(res["description"])
        finally:
            rc, stderr = client.close()
        self.assertEqual(rc, 0, f"Unexpected stderr: {stderr!r}")

    def test_content_length_framing_compatibility(self) -> None:
        client = _MCPSubprocessClient(self.data_dir, framing="content-length")
        try:
            init_resp = client.handshake("2024-11-05")
            self.assertEqual(init_resp["result"]["protocolVersion"], "2024-11-05")

            ping_resp = client.request("ping", {})
            self.assertEqual(ping_resp["result"], {})

            tools_resp = client.request("tools/list", {})
            self.assertEqual(len(tools_resp["result"]["tools"]), 29)

            is_err, status_data, _ = client.call_tool("cognitive_status", {})
            self.assertFalse(is_err)
            self.assertEqual(status_data["server"]["name"], "antigravity-agi")
            self.assertEqual(status_data["server"]["version"], "1.1.0")
            self.assertIn("brain_vault", status_data)
            self.assertIs(status_data["brain_vault"]["exists"], False)
        finally:
            rc, stderr = client.close()
        self.assertEqual(rc, 0, f"Unexpected stderr: {stderr!r}")

    def test_all_29_tools_and_6_resources_end_to_end(self) -> None:
        client = _MCPSubprocessClient(self.data_dir, framing="jsonl")
        ws = "/workspace/demo-repo"
        try:
            client.handshake()

            # 1-4: Memory lifecycle (store -> recall -> consolidate -> forget)
            is_err, m1, _ = client.call_tool(
                "memory_store",
                {
                    "tier": "episodic",
                    "title": "Fix WAL contention",
                    "content": "Set busy_timeout=5000 and journal_mode=WAL to prevent database locked errors.",
                    "workspace": ws,
                    "tags": ["sqlite", "wal", "runbook"],
                    "importance": 0.8,
                    "confidence": 0.9,
                },
            )
            self.assertFalse(is_err)
            self.assertTrue(m1["id"].startswith("mem_"))

            # Store near-duplicate episode so consolidate merges & promotes it
            is_err, m2, _ = client.call_tool(
                "memory_store",
                {
                    "tier": "episodic",
                    "title": "Fix WAL contention",
                    "content": "Set busy_timeout=5000 and journal_mode=WAL to prevent database locked errors.",
                    "workspace": ws,
                    "tags": ["sqlite", "wal", "runbook"],
                    "importance": 0.75,
                    "confidence": 0.85,
                },
            )
            self.assertFalse(is_err)

            is_err, recalled, _ = client.call_tool(
                "memory_recall",
                {"query": "busy_timeout WAL locked", "workspace": ws, "limit": 5},
            )
            self.assertFalse(is_err)
            self.assertGreaterEqual(len(recalled), 1)
            self.assertEqual(recalled[0]["title"], "Fix WAL contention")

            is_err, consolidated, _ = client.call_tool(
                "memory_consolidate",
                {"workspace": ws, "working_ttl_hours": 24.0},
            )
            self.assertFalse(is_err)
            self.assertEqual(consolidated["merged_duplicates"], 1)
            self.assertGreaterEqual(consolidated["promoted_patterns"], 1)

            is_err, forgotten, _ = client.call_tool(
                "memory_forget",
                {"memory_id": m1["id"], "superseded_by": "replaced_by_consolidated"},
            )
            self.assertFalse(is_err)
            self.assertTrue(forgotten["found"])
            self.assertEqual(forgotten["action"], "superseded")

            # 5-8: Knowledge Graph (upsert_node -> upsert_edge -> query -> contradictions)
            is_err, node_a, _ = client.call_tool(
                "graph_upsert_node",
                {
                    "kind": "module",
                    "name": "CognitiveStore",
                    "workspace": ws,
                    "attributes": {"journal_mode": "WAL"},
                    "confidence": 0.95,
                },
            )
            self.assertFalse(is_err)
            self.assertTrue(node_a["id"].startswith("node_"))

            is_err, edge_dep, _ = client.call_tool(
                "graph_upsert_edge",
                {
                    "src_name": "MemoryEngine",
                    "src_kind": "module",
                    "relation": "depends_on",
                    "dst_name": "CognitiveStore",
                    "dst_kind": "module",
                    "workspace": ws,
                    "weight": 1.0,
                    "evidence": "core/memory.py imports CognitiveStore",
                },
            )
            self.assertFalse(is_err)
            self.assertEqual(edge_dep["relation"], "depends_on")

            is_err, edge_contra, _ = client.call_tool(
                "graph_upsert_edge",
                {
                    "src_name": "SQLite WAL",
                    "src_kind": "invariant",
                    "relation": "contradicts",
                    "dst_name": "In-Memory Only Storage",
                    "dst_kind": "claim",
                    "workspace": ws,
                    "evidence": "Persistence required across sessions",
                },
            )
            self.assertFalse(is_err)
            self.assertEqual(edge_contra["relation"], "contradicts")

            is_err, neighborhood, _ = client.call_tool(
                "graph_query",
                {"entity_name": "MemoryEngine", "workspace": ws, "max_hops": 2},
            )
            self.assertFalse(is_err)
            self.assertEqual(neighborhood["root"]["name"], "MemoryEngine")
            self.assertEqual(len(neighborhood["edges"]), 1)

            is_err, contradictions, _ = client.call_tool(
                "graph_contradictions",
                {"workspace": ws},
            )
            self.assertFalse(is_err)
            self.assertGreaterEqual(len(contradictions), 1)
            self.assertEqual(contradictions[0]["type"], "kg_edge")

            # 9-11: Goal DAG (create -> update -> tree)
            is_err, parent_goal, _ = client.call_tool(
                "goal_create",
                {
                    "title": "Ship MCP Server",
                    "description": "Implement and verify stdio MCP server",
                    "acceptance_criteria": ["23 tools registered", "4 resources registered"],
                    "verification_command": "python3 -m unittest",
                    "workspace": ws,
                    "conversation_id": "conv_e2e",
                    "priority": 10,
                },
            )
            self.assertFalse(is_err)
            self.assertTrue(parent_goal["id"].startswith("goal_"))

            is_err, child_goal, _ = client.call_tool(
                "goal_create",
                {
                    "title": "Verify doctor script",
                    "parent_id": parent_goal["id"],
                    "workspace": ws,
                    "conversation_id": "conv_e2e",
                    "priority": 8,
                },
            )
            self.assertFalse(is_err)

            # Updating parent goal to done with unmet criteria must return isError=True
            is_err, blocked_err, _ = client.call_tool(
                "goal_update",
                {"goal_id": parent_goal["id"], "status": "done"},
            )
            self.assertTrue(is_err)
            self.assertIn("unmet acceptance criteria", blocked_err["error"])

            # Mark criteria done on parent and keep child active
            is_err, updated_parent, _ = client.call_tool(
                "goal_update",
                {
                    "goal_id": parent_goal["id"],
                    "criteria_updates": [{"index": 0, "done": True}, {"index": 1, "done": True}],
                    "confidence": 0.95,
                    "notes": "Verified by E2E suite",
                    "status": "verifying",
                },
            )
            self.assertFalse(is_err)
            self.assertEqual(updated_parent["status"], "verifying")
            self.assertEqual(updated_parent["unmet_criteria"], [])

            is_err, tree, _ = client.call_tool(
                "goal_tree",
                {"workspace": ws, "conversation_id": "conv_e2e", "include_done": False},
            )
            self.assertFalse(is_err)
            self.assertEqual(len(tree), 1)
            self.assertEqual(len(tree[0]["children"]), 1)
            self.assertEqual(tree[0]["children"][0]["id"], child_goal["id"])

            # 12-13: Hypotheses (record -> evaluate)
            is_err, hyp, _ = client.call_tool(
                "hypothesis_record",
                {
                    "statement": "Dual framing works seamlessly over binary stdio pipes",
                    "goal_id": parent_goal["id"],
                    "workspace": ws,
                    "predictions": ["JSONL and Content-Length clients both succeed"],
                    "falsification_test": "Send Content-Length frame and inspect response headers",
                    "confidence": 0.6,
                },
            )
            self.assertFalse(is_err)
            self.assertEqual(hyp["status"], "open")

            is_err, hyp_eval, _ = client.call_tool(
                "hypothesis_evaluate",
                {
                    "hypothesis_id": hyp["id"],
                    "evidence": "Both framing suites passed with exit code 0",
                    "supports": True,
                    "confidence_delta": 0.3,
                },
            )
            self.assertFalse(is_err)
            self.assertEqual(hyp_eval["status"], "supported")
            self.assertGreaterEqual(hyp_eval["confidence"], 0.85)

            # 14-16: Blackboard (post -> read -> resolve)
            is_err, bb_entry, _ = client.call_tool(
                "blackboard_post",
                {
                    "topic": "mcp-transport",
                    "author": "agi-architect",
                    "entry_type": "proposal",
                    "content": "Auto-detect newline-delimited JSON-RPC and Content-Length framing.",
                    "workspace": ws,
                    "metadata": {"priority": "high"},
                },
            )
            self.assertFalse(is_err)
            self.assertTrue(bb_entry["id"].startswith("bb_"))

            is_err, bb_entries, _ = client.call_tool(
                "blackboard_read",
                {"topic": "mcp-transport", "workspace": ws, "status": "open"},
            )
            self.assertFalse(is_err)
            self.assertEqual(len(bb_entries), 1)

            is_err, bb_resolved, _ = client.call_tool(
                "blackboard_resolve",
                {
                    "topic": "mcp-transport",
                    "decision_summary": "Adopted dual-framing stdio transport with stdlib only.",
                    "author": "coordinator",
                    "workspace": ws,
                    "mirror_to_memory": True,
                },
            )
            self.assertFalse(is_err)
            self.assertEqual(bb_resolved["resolved_count"], 1)
            self.assertTrue(bb_resolved["mirrored_memory_id"].startswith("mem_"))

            # 17-21: Skill Evolution (validate -> propose -> promote -> telemetry -> rollback)
            skill_v1 = (
                "---\n"
                "name: wal-contention-fix\n"
                "description: Use when diagnosing SQLite database locked errors under concurrent hooks.\n"
                "---\n\n"
                "# WAL Contention Recovery\n\n"
                "1. Enable PRAGMA journal_mode=WAL and PRAGMA busy_timeout=5000.\n"
                "2. Wrap writes in BEGIN IMMEDIATE transactions with bounded backoff.\n"
            )
            skill_v2 = (
                "---\n"
                "name: wal-contention-fix\n"
                "description: Use when diagnosing SQLite database locked errors under concurrent hooks.\n"
                "---\n\n"
                "# WAL Contention Recovery v2\n\n"
                "1. Enable PRAGMA journal_mode=WAL and PRAGMA busy_timeout=5000.\n"
                "2. Verify checkpoint behavior and keep transactions short and deterministic.\n"
            )

            is_err, val_rep, _ = client.call_tool(
                "skill_validate",
                {"name": "wal-contention-fix", "content": skill_v1},
            )
            self.assertFalse(is_err)
            self.assertTrue(val_rep["valid"])

            is_err, prop1, _ = client.call_tool(
                "skill_propose",
                {
                    "name": "wal-contention-fix",
                    "description": "Use when diagnosing SQLite WAL lock contention.",
                    "content": skill_v1,
                    "source_episodes": [m1["id"]],
                },
            )
            self.assertFalse(is_err)
            self.assertEqual(prop1["status"], "staged")
            self.assertEqual(prop1["version"], 1)

            is_err, promo1, _ = client.call_tool(
                "skill_promote",
                {"name": "wal-contention-fix", "version": 1},
            )
            self.assertFalse(is_err)
            self.assertEqual(promo1["status"], "promoted")
            self.assertTrue(Path(promo1["target_path"]).is_file())

            # Propose and promote v2, then record failures to trigger needs_attention and rollback
            is_err, prop2, _ = client.call_tool(
                "skill_propose",
                {
                    "name": "wal-contention-fix",
                    "description": "Use when diagnosing SQLite WAL lock contention v2.",
                    "content": skill_v2,
                },
            )
            self.assertFalse(is_err)
            self.assertEqual(prop2["version"], 2)

            is_err, promo2, _ = client.call_tool(
                "skill_promote",
                {"name": "wal-contention-fix", "version": 2},
            )
            self.assertFalse(is_err)
            self.assertEqual(promo2["version"], 2)

            client.call_tool("skill_telemetry", {"name": "wal-contention-fix", "success": True})
            client.call_tool("skill_telemetry", {"name": "wal-contention-fix", "success": False, "notes": "regression 1"})
            is_err, tel, _ = client.call_tool(
                "skill_telemetry",
                {"name": "wal-contention-fix", "success": False, "notes": "regression 2"},
            )
            self.assertFalse(is_err)
            self.assertTrue(tel["needs_attention"])

            is_err, rb, _ = client.call_tool(
                "skill_rollback",
                {"name": "wal-contention-fix"},
            )
            self.assertFalse(is_err)
            self.assertEqual(rb["action"], "restored")
            self.assertEqual(rb["active_version"], 1)

            # 22: cognitive_status (before vault_init -> exists=False without raising)
            is_err, status_pre, _ = client.call_tool("cognitive_status", {})
            self.assertFalse(is_err)
            self.assertEqual(status_pre["data_dir"], str(self.data_dir))
            self.assertEqual(status_pre["active_goals_count"], 2)
            self.assertEqual(status_pre["open_blackboard_count"], 0)
            self.assertIn("wal-contention-fix", status_pre["evolved_skills"]["promoted_names"])
            self.assertIs(status_pre["adapters"]["gemini_available"], False)
            self.assertIs(status_pre["adapters"]["nvidia_available"], False)
            self.assertIn("brain_vault", status_pre)
            self.assertIs(status_pre["brain_vault"]["exists"], False)

            # 23: external_reason (clean local degradation with no API keys)
            is_err, ext, _ = client.call_tool(
                "external_reason",
                {"prompt": "Provide a second opinion on WAL locking", "provider": "auto"},
            )
            self.assertFalse(is_err)
            self.assertIs(ext["available"], False)
            self.assertIn("100% locally", ext["reason"])

            # 24-28: Brain Vault lifecycle (init -> write -> read -> reindex -> audit)
            is_err, v_init, _ = client.call_tool(
                "vault_init",
                {"seed_principles": True, "force": False},
            )
            self.assertFalse(is_err)
            self.assertGreaterEqual(v_init["total_notes"], 18)
            self.assertTrue((self.data_dir / "brain" / "index.md").is_file())

            is_err, v_write, _ = client.call_tool(
                "vault_write",
                {
                    "relative_path": "codebase/mcp-vault-note.md",
                    "content": (
                        "# MCP Vault Note\n\n"
                        "- Always validate [[principles/prove-it-works]] and [[principles/fix-root-causes]].\n"
                    ),
                    "workspace": ws,
                    "sync_memory": True,
                },
            )
            self.assertFalse(is_err)
            self.assertEqual(v_write["path"], "codebase/mcp-vault-note.md")
            self.assertTrue(v_write["synced"])
            self.assertIn("principles/prove-it-works", v_write["wikilinks"])

            is_err, v_read, _ = client.call_tool(
                "vault_read",
                {"note_ref": "[[codebase/mcp-vault-note]]"},
            )
            self.assertFalse(is_err)
            self.assertEqual(v_read["title"], "MCP Vault Note")
            self.assertIn("principles/fix-root-causes", v_read["wikilinks"])

            is_err, v_reindex, _ = client.call_tool(
                "vault_reindex",
                {"workspace": ws, "sync_memory": True},
            )
            self.assertFalse(is_err)
            self.assertTrue(v_reindex["synced"])
            self.assertGreaterEqual(v_reindex["indexed_count"], 19)
            self.assertGreaterEqual(v_reindex["sync"]["notes_synced"], 18)

            snap_file = self.tmp_dir / "vault_snapshot.md"
            is_err, v_audit, _ = client.call_tool(
                "vault_audit",
                {"max_lines": 60, "snapshot_path": str(snap_file)},
            )
            self.assertFalse(is_err)
            self.assertTrue(v_audit["index_in_sync"])
            self.assertEqual(v_audit["broken_wikilinks"], [])
            self.assertTrue(snap_file.is_file())

            # cognitive_status after vault_init/write reflects live brain_vault summary
            is_err, status_post, _ = client.call_tool("cognitive_status", {})
            self.assertFalse(is_err)
            self.assertIs(status_post["brain_vault"]["exists"], True)
            self.assertIs(status_post["brain_vault"]["index_in_sync"], True)
            self.assertGreaterEqual(status_post["brain_vault"]["total_notes"], 19)

            # 29: ruminate_extract (live transcript extraction + secret redaction)
            rum_src = self.tmp_dir / "transcripts"
            rum_out = self.tmp_dir / "rum_out"
            rum_src.mkdir(parents=True, exist_ok=True)
            sample_jsonl = rum_src / "session_01.jsonl"
            sample_jsonl.write_text(
                "\n".join(
                    [
                        json.dumps(
                            {
                                "type": "user",
                                "message": {
                                    "content": (
                                        "Please never ignore failing tests and always redact "
                                        "AIzaFakeSecretKey1234567890 before writing notes to disk."
                                    )
                                },
                            }
                        ),
                        json.dumps(
                            {
                                "type": "assistant",
                                "message": {
                                    "content": (
                                        "Understood. I will always run full verification suites "
                                        "and keep secrets out of markdown notes and SQLite storage."
                                    )
                                },
                            }
                        ),
                    ]
                )
                + "\n",
                encoding="utf-8",
            )
            is_err, rum_res, _ = client.call_tool(
                "ruminate_extract",
                {
                    "source_dir": str(rum_src),
                    "output_dir": str(rum_out),
                    "batches": 2,
                    "min_size": 50,
                },
            )
            self.assertFalse(is_err)
            self.assertEqual(rum_res["conversations_extracted"], 1)
            self.assertEqual(len(rum_res["batches"]), 1)
            extracted_file = Path(rum_res["batches"][0]["files"][0])
            extracted_text = extracted_file.read_text(encoding="utf-8")
            self.assertIn("[REDACTED]", extracted_text)
            self.assertNotIn("AIzaFakeSecretKey1234567890", extracted_text)

            # All 6 resources/read URIs
            for uri in EXPECTED_RESOURCES:
                with self.subTest(resource_uri=uri):
                    r_resp = client.request("resources/read", {"uri": uri})
                    self.assertIn("result", r_resp)
                    contents = r_resp["result"]["contents"]
                    self.assertEqual(len(contents), 1)
                    self.assertEqual(contents[0]["uri"], uri)
                    self.assertEqual(contents[0]["mimeType"], "application/json")
                    parsed = json.loads(contents[0]["text"])
                    self.assertIsInstance(parsed, dict)
                    if uri == "agi://goals/active":
                        self.assertEqual(parsed["active_count"], 2)
                    elif uri == "agi://memory/recent":
                        self.assertGreaterEqual(parsed["count"], 1)
                    elif uri == "agi://graph/summary":
                        self.assertGreaterEqual(parsed["node_count"], 2)
                        self.assertGreaterEqual(parsed["contradictions_count"], 1)
                    elif uri == "agi://brain/index":
                        self.assertEqual(parsed["path"], "index.md")
                        self.assertIn("codebase/mcp-vault-note", parsed["wikilinks"])
                        self.assertIn("[[codebase/mcp-vault-note]]", parsed["content"])
                    elif uri == "agi://brain/principles":
                        self.assertEqual(parsed["path"], "principles.md")
                        self.assertIn("principles/prove-it-works", parsed["wikilinks"])
                        self.assertIn("# Principles", parsed["content"])
        finally:
            rc, stderr = client.close()
        self.assertEqual(rc, 0, f"Unexpected stderr: {stderr!r}")

    def test_cognitive_status_never_exposes_secret_values(self) -> None:
        secret_gemini = "AIzaTestFakeSecretValue123456"
        secret_nvidia = "nvapi-TestFakeSecretValue654321"
        client = _MCPSubprocessClient(
            self.data_dir,
            framing="jsonl",
            extra_env={"GEMINI_API_KEY": secret_gemini, "NVIDIA_API_KEY": secret_nvidia},
        )
        try:
            client.handshake()
            is_err, status, raw_resp = client.call_tool("cognitive_status", {})
            self.assertFalse(is_err)
            self.assertIs(status["adapters"]["gemini_available"], True)
            self.assertIs(status["adapters"]["nvidia_available"], True)
            serialized = json.dumps(raw_resp)
            self.assertNotIn(secret_gemini, serialized)
            self.assertNotIn(secret_nvidia, serialized)
        finally:
            rc, _ = client.close()
        self.assertEqual(rc, 0)

    def test_error_handling_unknown_tool_and_invalid_params(self) -> None:
        client = _MCPSubprocessClient(self.data_dir, framing="jsonl")
        try:
            client.handshake()

            # Unknown tool name -> JSON-RPC -32601
            resp_unknown_tool = client.request(
                "tools/call",
                {"name": "nonexistent_tool", "arguments": {}},
            )
            self.assertIn("error", resp_unknown_tool)
            self.assertEqual(resp_unknown_tool["error"]["code"], -32601)

            # Invalid tools/call params (non-dict arguments) -> JSON-RPC -32602
            resp_bad_args = client.request(
                "tools/call",
                {"name": "cognitive_status", "arguments": "not-an-object"},
            )
            self.assertIn("error", resp_bad_args)
            self.assertEqual(resp_bad_args["error"]["code"], -32602)

            # Missing required tool parameter -> isError=True with clear error message
            is_err, err_body, _ = client.call_tool("memory_store", {"tier": "semantic"})
            self.assertTrue(is_err)
            self.assertIn("title", err_body["error"])

            # Unknown resource URI -> JSON-RPC -32602
            resp_bad_uri = client.request("resources/read", {"uri": "agi://does-not-exist"})
            self.assertIn("error", resp_bad_uri)
            self.assertEqual(resp_bad_uri["error"]["code"], -32602)

            # Unknown JSON-RPC method -> JSON-RPC -32601
            resp_unknown_method = client.request("foo/bar", {})
            self.assertIn("error", resp_unknown_method)
            self.assertEqual(resp_unknown_method["error"]["code"], -32601)
        finally:
            rc, _ = client.close()
        self.assertEqual(rc, 0)

    def test_doctor_script_passes_cleanly(self) -> None:
        env = dict(os.environ)
        env["PYTHONDONTWRITEBYTECODE"] = "1"
        proc = subprocess.run(
            [sys.executable, "-B", str(DOCTOR_SCRIPT), "--plugin-dir", str(PLUGIN_ROOT), "--json"],
            text=True,
            capture_output=True,
            env=env,
            timeout=30,
            check=False,
        )
        self.assertEqual(
            proc.returncode,
            0,
            f"doctor.py failed (rc={proc.returncode}): stdout={proc.stdout}\nstderr={proc.stderr}",
        )
        report = json.loads(proc.stdout)
        self.assertTrue(report["all_passed"])
        self.assertEqual(len(report["checks"]), 7)
        for check in report["checks"]:
            self.assertTrue(check["passed"], f"Doctor check failed: {check}")

    def test_install_script_copy_and_symlink_modes(self) -> None:
        fake_home = self.tmp_dir / "home"
        fake_home.mkdir(parents=True, exist_ok=True)
        existing_note = (
            fake_home
            / ".gemini"
            / "config"
            / "antigravity-agi"
            / "data"
            / "brain"
            / "codebase"
            / "user-note.md"
        )
        existing_note.parent.mkdir(parents=True, exist_ok=True)
        existing_note.write_text("# User Note\n\n- Must survive reinstall\n", encoding="utf-8")

        install_env = dict(os.environ)
        install_env["HOME"] = str(fake_home)

        copy_target = self.tmp_dir / "installed_copy"
        proc_copy = subprocess.run(
            ["bash", str(INSTALL_SCRIPT), "--copy", "--target", str(copy_target)],
            text=True,
            capture_output=True,
            env=install_env,
            timeout=45,
            check=False,
        )
        self.assertEqual(
            proc_copy.returncode,
            0,
            f"install.sh --copy failed:\nstdout={proc_copy.stdout}\nstderr={proc_copy.stderr}",
        )
        self.assertTrue((copy_target / "mcp_config.json").is_file())
        self.assertFalse((copy_target / ".git").exists())
        self.assertEqual(list(copy_target.rglob("__pycache__")), [])
        self.assertEqual(list(copy_target.rglob("*.pyc")), [])

        seeded_brain = fake_home / ".gemini" / "config" / "antigravity-agi" / "data" / "brain"
        self.assertTrue((seeded_brain / "index.md").is_file())
        self.assertTrue((seeded_brain / "principles.md").is_file())
        self.assertEqual(
            existing_note.read_text(encoding="utf-8"),
            "# User Note\n\n- Must survive reinstall\n",
        )
        self.assertIn("[[codebase/user-note]]", (seeded_brain / "index.md").read_text(encoding="utf-8"))

        # Running doctor.py directly against the installed copy must also leave zero bytecode junk
        proc_doc = subprocess.run(
            [sys.executable, "-B", str(copy_target / "scripts" / "doctor.py"), "--plugin-dir", str(copy_target)],
            text=True,
            capture_output=True,
            env={**install_env, "PYTHONDONTWRITEBYTECODE": "1"},
            timeout=30,
            check=False,
        )
        self.assertEqual(proc_doc.returncode, 0, proc_doc.stdout + proc_doc.stderr)
        self.assertEqual(list(copy_target.rglob("__pycache__")), [])
        self.assertEqual(list(copy_target.rglob("*.pyc")), [])

        symlink_target = self.tmp_dir / "installed_symlink"
        proc_sym = subprocess.run(
            ["bash", str(INSTALL_SCRIPT), "--symlink", "--target", str(symlink_target)],
            text=True,
            capture_output=True,
            env=install_env,
            timeout=45,
            check=False,
        )
        self.assertEqual(
            proc_sym.returncode,
            0,
            f"install.sh --symlink failed:\nstdout={proc_sym.stdout}\nstderr={proc_sym.stderr}",
        )
        self.assertTrue(symlink_target.is_symlink())
        self.assertEqual(symlink_target.resolve(), PLUGIN_ROOT.resolve())


if __name__ == "__main__":
    unittest.main()
