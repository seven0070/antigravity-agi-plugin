"""End-to-end subprocess test suite for Antigravity AGI lifecycle hooks and hooks.json."""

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
if str(PLUGIN_ROOT) not in sys.path:
    sys.path.insert(0, str(PLUGIN_ROOT))

from core.evolution import SkillEvolutionEngine
from core.goals import GoalEngine
from core.graph import KnowledgeGraph
from core.memory import MemoryEngine
from core.store import CognitiveStore
from hooks.common import (
    derive_workspace_key,
    load_scratch_state,
    save_scratch_state,
    scratch_state_path,
    tool_signature,
)


class HookSubprocessTests(unittest.TestCase):
    """Subprocess-level verification of all 5 hooks and strict ProtoJSON schemas."""

    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.tmp_root = Path(self._tmp.name)
        self.data_dir = self.tmp_root / "agi_data"
        self.artifact_dir = self.tmp_root / "artifacts"
        self.workspace = str(self.tmp_root / "workspace")
        self.data_dir.mkdir(parents=True, exist_ok=True)
        self.artifact_dir.mkdir(parents=True, exist_ok=True)
        Path(self.workspace).mkdir(parents=True, exist_ok=True)
        self.store = CognitiveStore(data_dir=self.data_dir)

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def _base_env(self) -> dict[str, str]:
        env = dict(os.environ)
        env.pop("PLUGIN_DATA", None)
        env["AGI_DATA_DIR"] = str(self.data_dir)
        return env

    def _run_hook(
        self,
        script_name: str,
        payload: dict[str, Any] | str,
    ) -> tuple[int, dict[str, Any], str]:
        script_path = PLUGIN_ROOT / "hooks" / script_name
        raw_in = payload if isinstance(payload, str) else json.dumps(payload)
        proc = subprocess.run(
            [sys.executable, str(script_path)],
            input=raw_in,
            text=True,
            capture_output=True,
            cwd=str(PLUGIN_ROOT),
            env=self._base_env(),
            timeout=15,
            check=False,
        )
        self.assertEqual(
            proc.returncode,
            0,
            f"{script_name} exited with {proc.returncode}; stderr={proc.stderr!r}; stdout={proc.stdout!r}",
        )
        try:
            parsed = json.loads(proc.stdout)
        except json.JSONDecodeError as exc:
            self.fail(
                f"{script_name} emitted non-JSON stdout: {proc.stdout!r} (stderr={proc.stderr!r}): {exc}"
            )
        self.assertIsInstance(parsed, dict, f"{script_name} must emit a JSON object")
        return proc.returncode, parsed, proc.stderr

    def _assert_strict_schema(self, hook_event: str, out: dict[str, Any]) -> None:
        if hook_event == "SessionStart":
            self.assertTrue(
                set(out.keys()) <= {"injectSteps"},
                f"SessionStart unknown keys: {set(out.keys())}",
            )
            if "injectSteps" in out:
                self._assert_inject_steps(out["injectSteps"])
        elif hook_event == "PreInvocation":
            self.assertTrue(
                set(out.keys()) <= {"injectSteps", "terminationBehavior"},
                f"PreInvocation unknown keys: {set(out.keys())}",
            )
            if "injectSteps" in out:
                self._assert_inject_steps(out["injectSteps"])
                self.assertIn("terminationBehavior", out)
                self.assertEqual(out["terminationBehavior"], "")
        elif hook_event == "PreToolUse":
            self.assertTrue(
                set(out.keys()) <= {"decision", "reason"},
                f"PreToolUse unknown keys: {set(out.keys())}",
            )
            self.assertIn("decision", out)
            self.assertIn(out["decision"], {"allow", "deny", "ask", "force_ask"})
            if "reason" in out:
                self.assertIsInstance(out["reason"], str)
        elif hook_event == "PostToolUse":
            self.assertEqual(out, {}, f"PostToolUse must emit empty {{}}, got {out!r}")
        elif hook_event == "Stop":
            self.assertTrue(
                set(out.keys()) <= {"decision", "reason"},
                f"Stop unknown keys: {set(out.keys())}",
            )
            self.assertIn("decision", out)
            self.assertIn(out["decision"], {"allow", "continue"})
            if out["decision"] == "continue":
                self.assertIsInstance(out.get("reason"), str)
                self.assertTrue(out["reason"].strip())
        else:
            self.fail(f"Unknown hook event: {hook_event}")

    def _assert_inject_steps(self, steps: Any) -> None:
        self.assertIsInstance(steps, list)
        self.assertGreater(len(steps), 0)
        for step in steps:
            self.assertIsInstance(step, dict)
            self.assertEqual(set(step.keys()), {"systemMessage"})
            inner = step["systemMessage"]
            self.assertIsInstance(inner, dict)
            self.assertEqual(set(inner.keys()), {"systemMessage"})
            self.assertIsInstance(inner["systemMessage"], str)

    def _common_input(self, **overrides: Any) -> dict[str, Any]:
        base: dict[str, Any] = {
            "conversationId": "conv_test_1",
            "workspacePaths": [self.workspace],
            "transcriptPath": str(self.tmp_root / "transcript.jsonl"),
            "artifactDirectoryPath": str(self.artifact_dir),
            "modelName": "gemini-test",
            "lastUserInput": "",
            "cwd": self.workspace,
        }
        base.update(overrides)
        return base

    # ------------------------------------------------------------------
    # 1. hooks.json strict schema & file wiring
    # ------------------------------------------------------------------
    def test_hooks_json_strict_protojson_schema(self) -> None:
        hooks_json_path = PLUGIN_ROOT / "hooks.json"
        self.assertTrue(hooks_json_path.is_file(), "hooks.json missing at plugin root")
        data = json.loads(hooks_json_path.read_text(encoding="utf-8"))

        expected_events = {
            "SessionStart",
            "PreInvocation",
            "PreToolUse",
            "PostToolUse",
            "Stop",
        }
        self.assertEqual(set(data.keys()), expected_events)

        for flat_event in ("SessionStart", "PreInvocation", "Stop"):
            entries = data[flat_event]
            self.assertIsInstance(entries, list)
            self.assertGreater(len(entries), 0)
            for entry in entries:
                self.assertEqual(set(entry.keys()), {"type", "command", "timeout"})
                self.assertEqual(entry["type"], "command")
                self.assertIsInstance(entry["timeout"], int)
                self.assertGreater(entry["timeout"], 0)
                self.assertTrue(entry["command"].startswith("python3 ./hooks/"))
                rel_script = entry["command"].split()[1]
                self.assertTrue((PLUGIN_ROOT / rel_script).is_file())

        for grouped_event in ("PreToolUse", "PostToolUse"):
            groups = data[grouped_event]
            self.assertIsInstance(groups, list)
            self.assertGreater(len(groups), 0)
            for group in groups:
                self.assertEqual(set(group.keys()), {"matcher", "hooks"})
                self.assertEqual(group["matcher"], "*")
                self.assertIsInstance(group["hooks"], list)
                self.assertGreater(len(group["hooks"]), 0)
                for entry in group["hooks"]:
                    self.assertEqual(set(entry.keys()), {"type", "command", "timeout"})
                    self.assertEqual(entry["type"], "command")
                    self.assertIsInstance(entry["timeout"], int)
                    self.assertGreater(entry["timeout"], 0)
                    rel_script = entry["command"].split()[1]
                    self.assertTrue((PLUGIN_ROOT / rel_script).is_file())

    # ------------------------------------------------------------------
    # 2. Common helpers
    # ------------------------------------------------------------------
    def test_common_helpers(self) -> None:
        self.assertEqual(
            derive_workspace_key({"workspacePaths": ["/a/b"], "cwd": "/c"}), "/a/b"
        )
        self.assertEqual(derive_workspace_key({"workspacePaths": [], "cwd": "/c"}), "/c")
        self.assertEqual(derive_workspace_key({}), "global")

        sig1 = tool_signature({"name": "run_command", "args": {"b": 2, "a": 1}})
        sig2 = tool_signature({"name": "run_command", "args": {"a": 1, "b": 2}})
        sig3 = tool_signature({"name": "run_command", "args": {"a": 1, "b": 3}})
        self.assertEqual(sig1, sig2)
        self.assertNotEqual(sig1, sig3)
        self.assertEqual(len(sig1), 16)

        inp1 = self._common_input(conversationId="c_alpha")
        inp2 = self._common_input(conversationId="c_beta")
        self.assertEqual(
            scratch_state_path(inp1),
            self.artifact_dir / "scratch" / ".agi_hook_state.json",
        )
        save_scratch_state(inp1, {"k": "v1"})
        save_scratch_state(inp2, {"k": "v2"})
        self.assertEqual(load_scratch_state(inp1), {"k": "v1"})
        self.assertEqual(load_scratch_state(inp2), {"k": "v2"})

    # ------------------------------------------------------------------
    # 3. Malformed / empty stdin fail-open on all 5 hooks
    # ------------------------------------------------------------------
    def test_all_hooks_fail_open_on_empty_and_malformed_stdin(self) -> None:
        specs = [
            ("session_start.py", "SessionStart", {}),
            ("pre_invocation.py", "PreInvocation", {}),
            ("pre_tool_use.py", "PreToolUse", {"decision": "allow"}),
            ("post_tool_use.py", "PostToolUse", {}),
            ("stop_gate.py", "Stop", {"decision": "allow"}),
        ]
        bad_inputs = ["", "   \n", "{malformed json", "[1, 2, 3]", '"just a string"']
        for script, event_name, expected in specs:
            for bad in bad_inputs:
                with self.subTest(script=script, bad_input=bad):
                    _, out, _ = self._run_hook(script, bad)
                    self._assert_strict_schema(event_name, out)
                    self.assertEqual(out, expected)

    # ------------------------------------------------------------------
    # 4. SessionStart hook
    # ------------------------------------------------------------------
    def test_session_start_boot_injection_and_length_cap(self) -> None:
        mem_engine = MemoryEngine(self.store)
        for idx in range(7):
            mem_engine.store_memory(
                "semantic" if idx % 2 == 0 else "procedural",
                f"Architecture Rule #{idx}",
                f"Important guidance number {idx}: " + ("detail " * 60),
                workspace=self.workspace,
                importance=0.5 + idx * 0.05,
            )

        goal_engine = GoalEngine(self.store)
        goal_engine.create_goal(
            "Deliver native hooks",
            acceptance_criteria=["Strict ProtoJSON output", "Subprocess tests pass"],
            workspace=self.workspace,
            conversation_id="conv_boot",
            status="active",
        )

        kg = KnowledgeGraph(self.store)
        kg.upsert_edge(
            "SQLite WAL",
            "tech",
            "contradicts",
            "Single-writer lockless mode",
            "claim",
            workspace=self.workspace,
            evidence="Direct conflict",
        )

        evo = SkillEvolutionEngine(self.store)
        skill_md = (
            "---\n"
            "name: test-evolved-skill\n"
            "description: Automated skill for testing SessionStart boot summary.\n"
            "---\n\n"
            "# Instructions\n\n"
            "Always run unit tests and validate output schemas strictly before claiming completion.\n"
        )
        evo.propose("test-evolved-skill", "Automated test skill", skill_md)
        evo.promote("test-evolved-skill")

        _, out, _ = self._run_hook(
            "session_start.py",
            self._common_input(conversationId="conv_boot", hookEventName="SessionStart"),
        )
        self._assert_strict_schema("SessionStart", out)
        msg = out["injectSteps"][0]["systemMessage"]["systemMessage"]
        self.assertTrue(msg.startswith("<AGI_COGNITIVE_OS_BOOT>"))
        self.assertTrue(msg.endswith("</AGI_COGNITIVE_OS_BOOT>"))
        self.assertLessEqual(len(msg), 2200)
        self.assertIn("Active goals: 1", msg)
        self.assertIn("Open contradictions: 1", msg)
        self.assertIn("Evolved skills: 1", msg)
        self.assertIn("Architecture Rule #6", msg)
        self.assertIn("Brain Vault Index:", msg)
        self.assertIn("[[", msg)
        self.assertTrue((self.data_dir / "brain" / "index.md").is_file())

    def test_session_start_preserves_existing_workspace_brain_vault(self) -> None:
        ws_brain = Path(self.workspace) / "brain"
        (ws_brain / "codebase").mkdir(parents=True, exist_ok=True)
        custom_note = ws_brain / "codebase" / "custom-rule.md"
        custom_note.write_text("# Custom Rule\n\n- Never overwrite user notes\n", encoding="utf-8")
        index_note = ws_brain / "index.md"
        index_note.write_text("# Brain\n\n## Codebase\n- [[codebase/custom-rule]]\n", encoding="utf-8")

        _, out, _ = self._run_hook(
            "session_start.py",
            self._common_input(conversationId="conv_ws_vault", hookEventName="SessionStart"),
        )
        self._assert_strict_schema("SessionStart", out)
        msg = out["injectSteps"][0]["systemMessage"]["systemMessage"]
        self.assertLessEqual(len(msg), 2200)
        self.assertIn("Brain Vault Index:", msg)
        self.assertIn("[[codebase/custom-rule]]", msg)
        self.assertEqual(custom_note.read_text(encoding="utf-8"), "# Custom Rule\n\n- Never overwrite user notes\n")
        self.assertFalse((self.data_dir / "brain" / "index.md").exists())

    def test_post_tool_use_auto_rebuilds_brain_index_and_syncs(self) -> None:
        from core.vault import BrainVaultEngine

        ws_brain = Path(self.workspace) / "brain"
        vault = BrainVaultEngine(self.store)
        vault.init_vault(vault_dir=ws_brain, seed_principles=True, force=False)

        gotcha_file = ws_brain / "codebase" / "deploy-gotcha.md"
        gotcha_file.parent.mkdir(parents=True, exist_ok=True)
        gotcha_file.write_text(
            "# Deploy Gotcha\n\n- Always verify WAL checkpoint before rotating container volumes.\n"
            "- See [[principles/prove-it-works]].\n",
            encoding="utf-8",
        )
        self.assertNotIn(
            "[[codebase/deploy-gotcha]]",
            (ws_brain / "index.md").read_text(encoding="utf-8"),
        )

        _, post_out, _ = self._run_hook(
            "post_tool_use.py",
            self._common_input(
                hookEventName="PostToolUse",
                toolCall={
                    "id": "tc_vault_write",
                    "name": "write_to_file",
                    "args": {"TargetFile": str(gotcha_file)},
                },
            ),
        )
        self._assert_strict_schema("PostToolUse", post_out)
        self.assertEqual(post_out, {})

        rebuilt_index = (ws_brain / "index.md").read_text(encoding="utf-8")
        self.assertIn("[[codebase/deploy-gotcha]]", rebuilt_index)

        mem_engine = MemoryEngine(self.store)
        recalled = mem_engine.recall(
            "WAL checkpoint rotating container volumes",
            workspace=self.workspace,
            limit=5,
        )
        self.assertTrue(
            any("Deploy Gotcha" in m.get("title", "") for m in recalled),
            f"Expected Deploy Gotcha synced to MemoryEngine, got {recalled!r}",
        )

    # ------------------------------------------------------------------
    # 5. PreInvocation hook debouncing & recall
    # ------------------------------------------------------------------
    def test_pre_invocation_recall_and_debounce(self) -> None:
        mem_engine = MemoryEngine(self.store)
        mem_engine.store_memory(
            "semantic",
            "SQLite WAL busy timeout pattern",
            "Always configure PRAGMA journal_mode=WAL and busy_timeout=5000 for concurrent hooks.",
            workspace=self.workspace,
            tags=["sqlite", "wal", "hooks"],
            importance=0.9,
        )

        # invocationNum == 1 must immediately return {}
        _, out_inv1, _ = self._run_hook(
            "pre_invocation.py",
            self._common_input(
                hookEventName="PreInvocation",
                invocationNum=1,
                lastUserInput="How should we configure SQLite WAL for concurrent hooks?",
            ),
        )
        self._assert_strict_schema("PreInvocation", out_inv1)
        self.assertEqual(out_inv1, {})

        # Empty lastUserInput must return {}
        _, out_empty, _ = self._run_hook(
            "pre_invocation.py",
            self._common_input(
                hookEventName="PreInvocation",
                invocationNum=0,
                lastUserInput="   ",
            ),
        )
        self._assert_strict_schema("PreInvocation", out_empty)
        self.assertEqual(out_empty, {})

        # invocationNum == 0 with matching memory injects <AGI_MEMORY_RECALL>
        prompt = "How should we configure SQLite WAL for concurrent hooks?"
        _, out_first, _ = self._run_hook(
            "pre_invocation.py",
            self._common_input(
                hookEventName="PreInvocation",
                invocationNum=0,
                lastUserInput=prompt,
            ),
        )
        self._assert_strict_schema("PreInvocation", out_first)
        self.assertIn("injectSteps", out_first)
        self.assertEqual(out_first["terminationBehavior"], "")
        recall_msg = out_first["injectSteps"][0]["systemMessage"]["systemMessage"]
        self.assertIn("<AGI_MEMORY_RECALL>", recall_msg)
        self.assertIn("</AGI_MEMORY_RECALL>", recall_msg)
        self.assertIn("SQLite WAL", recall_msg)

        # Repeating the exact same prompt in the same conversation debounces to {}
        _, out_repeat, _ = self._run_hook(
            "pre_invocation.py",
            self._common_input(
                hookEventName="PreInvocation",
                invocationNum=0,
                lastUserInput=prompt,
            ),
        )
        self._assert_strict_schema("PreInvocation", out_repeat)
        self.assertEqual(out_repeat, {})

        # Different prompt with matching memory injects again
        _, out_new, _ = self._run_hook(
            "pre_invocation.py",
            self._common_input(
                hookEventName="PreInvocation",
                invocationNum=0,
                lastUserInput="Tell me the WAL busy_timeout setting",
            ),
        )
        self._assert_strict_schema("PreInvocation", out_new)
        self.assertIn("injectSteps", out_new)

    # ------------------------------------------------------------------
    # 6. PreToolUse safety patterns + PostToolUse doom-loop guard
    # ------------------------------------------------------------------
    def test_pre_tool_use_catastrophic_high_risk_and_safe_commands(self) -> None:
        catastrophic_cmds = [
            "rm -rf /",
            "sudo rm -rf /*",
            ":(){:|:&};:",
            "mkfs.ext4 /dev/sdb1",
            "dd if=/dev/zero of=/dev/sda bs=1M",
            "chmod -R 777 /",
        ]
        for cmd in catastrophic_cmds:
            with self.subTest(catastrophic=cmd):
                _, out, _ = self._run_hook(
                    "pre_tool_use.py",
                    self._common_input(
                        hookEventName="PreToolUse",
                        toolCall={"id": "t1", "name": "run_command", "args": {"CommandLine": cmd}},
                    ),
                )
                self._assert_strict_schema("PreToolUse", out)
                self.assertEqual(out["decision"], "deny")
                self.assertTrue(out.get("reason"))

        high_risk_cmds = [
            "git push --force origin main",
            "git push -f",
            "git reset --hard HEAD~2",
            "psql -c 'DROP DATABASE production;'",
            "sqlite3 app.db 'drop table users;'",
        ]
        for cmd in high_risk_cmds:
            with self.subTest(high_risk=cmd):
                _, out, _ = self._run_hook(
                    "pre_tool_use.py",
                    self._common_input(
                        hookEventName="PreToolUse",
                        toolCall={"id": "t2", "name": "run_command", "args": {"CommandLine": cmd}},
                    ),
                )
                self._assert_strict_schema("PreToolUse", out)
                self.assertEqual(out["decision"], "ask")
                self.assertTrue(out.get("reason"))

        safe_cmds = [
            "ls -la",
            "rm -rf /tmp/build_artifacts",
            "chmod -R 777 /tmp/scratch_dir",
            "git status",
            "python3 -m unittest",
        ]
        for cmd in safe_cmds:
            with self.subTest(safe=cmd):
                _, out, _ = self._run_hook(
                    "pre_tool_use.py",
                    self._common_input(
                        hookEventName="PreToolUse",
                        toolCall={"id": "t3", "name": "run_command", "args": {"CommandLine": cmd}},
                    ),
                )
                self._assert_strict_schema("PreToolUse", out)
                self.assertEqual(out["decision"], "allow")

    def test_doom_loop_detector_and_working_memory_dedup(self) -> None:
        tool_call = {
            "id": "call_1",
            "name": "view_file",
            "args": {"AbsolutePath": "/nonexistent/file.py"},
        }
        other_tool_call = {
            "id": "call_other",
            "name": "view_file",
            "args": {"AbsolutePath": "/other/file.py"},
        }

        # Attempt 1: allowed, then fails
        _, out1, _ = self._run_hook(
            "pre_tool_use.py",
            self._common_input(hookEventName="PreToolUse", toolCall=tool_call),
        )
        self._assert_strict_schema("PreToolUse", out1)
        self.assertEqual(out1["decision"], "allow")

        _, post1, _ = self._run_hook(
            "post_tool_use.py",
            self._common_input(
                hookEventName="PostToolUse",
                toolCall=tool_call,
                error="FileNotFoundError: /nonexistent/file.py does not exist",
            ),
        )
        self._assert_strict_schema("PostToolUse", post1)

        # Attempt 2: still allowed (streak == 1), then fails again with identical error
        _, out2, _ = self._run_hook(
            "pre_tool_use.py",
            self._common_input(hookEventName="PreToolUse", toolCall=tool_call),
        )
        self._assert_strict_schema("PreToolUse", out2)
        self.assertEqual(out2["decision"], "allow")

        _, post2, _ = self._run_hook(
            "post_tool_use.py",
            self._common_input(
                hookEventName="PostToolUse",
                toolCall=tool_call,
                error="FileNotFoundError: /nonexistent/file.py does not exist",
            ),
        )
        self._assert_strict_schema("PostToolUse", post2)

        # Verify deduplicated working memory recorded only ONCE for identical errors
        mem_engine = MemoryEngine(self.store)
        working_mems = mem_engine.recent(
            workspace=self.workspace, tiers=["working"], limit=10, include_global=False
        )
        self.assertEqual(len(working_mems), 1)
        self.assertIn("view_file", working_mems[0]["title"])
        self.assertIn("FileNotFoundError", working_mems[0]["content"])

        # Attempt 3: triggers AGI Loop Guard -> ask!
        _, out3, _ = self._run_hook(
            "pre_tool_use.py",
            self._common_input(hookEventName="PreToolUse", toolCall=tool_call),
        )
        self._assert_strict_schema("PreToolUse", out3)
        self.assertEqual(out3["decision"], "ask")
        self.assertIn("AGI Loop Guard", out3.get("reason", ""))
        self.assertIn("2 consecutive times", out3.get("reason", ""))

        # Different tool call is unaffected
        _, out_other, _ = self._run_hook(
            "pre_tool_use.py",
            self._common_input(hookEventName="PreToolUse", toolCall=other_tool_call),
        )
        self._assert_strict_schema("PreToolUse", out_other)
        self.assertEqual(out_other["decision"], "allow")

        # Successful PostToolUse clears the streak
        _, post_ok, _ = self._run_hook(
            "post_tool_use.py",
            self._common_input(hookEventName="PostToolUse", toolCall=tool_call),
        )
        self._assert_strict_schema("PostToolUse", post_ok)

        # Subsequent PreToolUse is allowed again
        _, out4, _ = self._run_hook(
            "pre_tool_use.py",
            self._common_input(hookEventName="PreToolUse", toolCall=tool_call),
        )
        self._assert_strict_schema("PreToolUse", out4)
        self.assertEqual(out4["decision"], "allow")

    # ------------------------------------------------------------------
    # 7. Stop metacognitive gate (one-shot, no infinite loops)
    # ------------------------------------------------------------------
    def test_stop_gate_one_shot_and_bypass_conditions(self) -> None:
        conv_id = "conv_stop_gate"
        goal_engine = GoalEngine(self.store)
        goal = goal_engine.create_goal(
            "Implement metacognitive stop gate",
            acceptance_criteria=["Unit tests pass", "One-shot guard verified"],
            workspace=self.workspace,
            conversation_id=conv_id,
            status="active",
        )

        # Non-NO_TOOL_CALL termination reasons must allow immediately
        for reason in ("USER_CANCELED", "ERROR", "MAX_STEPS"):
            with self.subTest(terminationReason=reason):
                _, out, _ = self._run_hook(
                    "stop_gate.py",
                    self._common_input(
                        conversationId=conv_id,
                        hookEventName="Stop",
                        terminationReason=reason,
                        fullyIdle=True,
                        continuationActive=False,
                    ),
                )
                self._assert_strict_schema("Stop", out)
                self.assertEqual(out, {"decision": "allow"})

        # fullyIdle == False must allow immediately
        _, out_not_idle, _ = self._run_hook(
            "stop_gate.py",
            self._common_input(
                conversationId=conv_id,
                hookEventName="Stop",
                terminationReason="NO_TOOL_CALL",
                fullyIdle=False,
                continuationActive=False,
            ),
        )
        self._assert_strict_schema("Stop", out_not_idle)
        self.assertEqual(out_not_idle, {"decision": "allow"})

        # continuationActive == True must allow immediately without consuming gate token
        _, out_cont_active, _ = self._run_hook(
            "stop_gate.py",
            self._common_input(
                conversationId=conv_id,
                hookEventName="Stop",
                terminationReason="NO_TOOL_CALL",
                fullyIdle=True,
                continuationActive=True,
            ),
        )
        self._assert_strict_schema("Stop", out_cont_active)
        self.assertEqual(out_cont_active, {"decision": "allow"})

        # First real idle NO_TOOL_CALL stop with unmet criteria -> continue!
        _, out_first, _ = self._run_hook(
            "stop_gate.py",
            self._common_input(
                conversationId=conv_id,
                hookEventName="Stop",
                terminationReason="NO_TOOL_CALL",
                fullyIdle=True,
                continuationActive=False,
            ),
        )
        self._assert_strict_schema("Stop", out_first)
        self.assertEqual(out_first["decision"], "continue")
        self.assertIn("AGI Metacognitive Gate", out_first["reason"])
        self.assertIn("Unit tests pass", out_first["reason"])

        # Second exit with identical unmet criteria -> allow (guaranteed one-shot!)
        _, out_second, _ = self._run_hook(
            "stop_gate.py",
            self._common_input(
                conversationId=conv_id,
                hookEventName="Stop",
                terminationReason="NO_TOOL_CALL",
                fullyIdle=True,
                continuationActive=False,
            ),
        )
        self._assert_strict_schema("Stop", out_second)
        self.assertEqual(out_second, {"decision": "allow"})

        # After all criteria are verified and marked done -> allow
        goal_engine.update_goal(
            goal["id"],
            criteria_updates=[{"index": 0, "done": True}, {"index": 1, "done": True}],
            status="done",
        )
        _, out_done, _ = self._run_hook(
            "stop_gate.py",
            self._common_input(
                conversationId=conv_id,
                hookEventName="Stop",
                terminationReason="NO_TOOL_CALL",
                fullyIdle=True,
                continuationActive=False,
            ),
        )
        self._assert_strict_schema("Stop", out_done)
        self.assertEqual(out_done, {"decision": "allow"})

        # A new verifying child goal produces a new gate token -> fires once then allows
        parent = goal_engine.create_goal(
            "Parent release",
            workspace=self.workspace,
            conversation_id=conv_id,
            status="active",
        )
        goal_engine.create_goal(
            "Verify telemetry",
            parent_id=parent["id"],
            acceptance_criteria=["Zero error spikes"],
            workspace=self.workspace,
            conversation_id=conv_id,
            status="verifying",
        )
        _, out_child_first, _ = self._run_hook(
            "stop_gate.py",
            self._common_input(
                conversationId=conv_id,
                hookEventName="Stop",
                terminationReason="NO_TOOL_CALL",
                fullyIdle=True,
                continuationActive=False,
            ),
        )
        self._assert_strict_schema("Stop", out_child_first)
        self.assertEqual(out_child_first["decision"], "continue")
        self.assertIn("Zero error spikes", out_child_first["reason"])

        _, out_child_second, _ = self._run_hook(
            "stop_gate.py",
            self._common_input(
                conversationId=conv_id,
                hookEventName="Stop",
                terminationReason="NO_TOOL_CALL",
                fullyIdle=True,
                continuationActive=False,
            ),
        )
        self._assert_strict_schema("Stop", out_child_second)
        self.assertEqual(out_child_second, {"decision": "allow"})

    # ------------------------------------------------------------------
    # 8. PreInvocation empty match & DB corruption fail-open
    # ------------------------------------------------------------------
    def test_pre_invocation_empty_when_nothing_relevant(self) -> None:
        _, out, _ = self._run_hook(
            "pre_invocation.py",
            self._common_input(
                conversationId="conv_empty_recall",
                hookEventName="PreInvocation",
                invocationNum=0,
                lastUserInput="Completely unrelated query with zero stored memories",
            ),
        )
        self._assert_strict_schema("PreInvocation", out)
        self.assertEqual(out, {})

    def test_all_hooks_fail_open_on_corrupt_database(self) -> None:
        corrupt_db = self.data_dir / "cognitive_os.db"
        corrupt_db.write_bytes(b"corrupted-non-sqlite-header-bytes")

        cases = [
            (
                "session_start.py",
                "SessionStart",
                self._common_input(hookEventName="SessionStart"),
                {},
            ),
            (
                "pre_invocation.py",
                "PreInvocation",
                self._common_input(
                    hookEventName="PreInvocation",
                    invocationNum=0,
                    lastUserInput="Query against corrupt DB",
                ),
                {},
            ),
            (
                "pre_tool_use.py",
                "PreToolUse",
                self._common_input(
                    hookEventName="PreToolUse",
                    toolCall={"id": "t9", "name": "run_command", "args": {"CommandLine": "echo ok"}},
                ),
                {"decision": "allow"},
            ),
            (
                "post_tool_use.py",
                "PostToolUse",
                self._common_input(
                    hookEventName="PostToolUse",
                    toolCall={"id": "t9", "name": "run_command", "args": {"CommandLine": "false"}},
                    error="Command exited with code 1",
                ),
                {},
            ),
            (
                "stop_gate.py",
                "Stop",
                self._common_input(
                    hookEventName="Stop",
                    terminationReason="NO_TOOL_CALL",
                    fullyIdle=True,
                    continuationActive=False,
                ),
                {"decision": "allow"},
            ),
        ]
        for script, event_name, payload, expected in cases:
            with self.subTest(script=script):
                _, out, _ = self._run_hook(script, payload)
                self._assert_strict_schema(event_name, out)
                self.assertEqual(out, expected)


if __name__ == "__main__":
    unittest.main()
