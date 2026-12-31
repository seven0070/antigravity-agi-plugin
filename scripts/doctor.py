#!/usr/bin/env python3
"""Health check & live end-to-end diagnostic doctor for the Antigravity AGI plugin."""

from __future__ import annotations

import argparse
import json
import os
import sqlite3
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import Any

sys.dont_write_bytecode = True

EXPECTED_PLUGIN_VERSION = "1.1.0"

EXPECTED_HOOK_EVENTS: tuple[str, ...] = (
    "SessionStart",
    "PreInvocation",
    "PreToolUse",
    "PostToolUse",
    "Stop",
)

EXPECTED_AGENTS: tuple[str, ...] = (
    "agi-architect",
    "agi-critic",
    "agi-evolver",
    "agi-researcher",
    "agi-verifier",
)

EXPECTED_SKILLS: tuple[str, ...] = (
    "agi-brain",
    "agi-cognitive-loop",
    "agi-council-orchestration",
    "agi-meditate",
    "agi-memory-graph",
    "agi-metacognitive-debugging",
    "agi-plan",
    "agi-reflect",
    "agi-review",
    "agi-ruminate",
    "agi-skill-evolution",
)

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

EXPECTED_TOOLS: tuple[str, ...] = (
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

EXPECTED_RESOURCES: tuple[str, ...] = (
    "agi://status",
    "agi://goals/active",
    "agi://memory/recent",
    "agi://graph/summary",
    "agi://brain/index",
    "agi://brain/principles",
)

MAX_RULES_BYTES = 24_000


def _check_manifests(plugin_dir: Path) -> tuple[bool, str, dict[str, Any]]:
    details: dict[str, Any] = {}
    errors: list[str] = []

    required_files = ("plugin.json", "mcp_config.json", "hooks.json")
    parsed: dict[str, Any] = {}
    for filename in required_files:
        fpath = plugin_dir / filename
        if not fpath.is_file():
            errors.append(f"Missing {filename} at plugin root")
            continue
        try:
            data = json.loads(fpath.read_text(encoding="utf-8"))
            if not isinstance(data, dict):
                errors.append(f"{filename} must parse as a JSON object")
                continue
            parsed[filename] = data
        except (OSError, json.JSONDecodeError) as exc:
            errors.append(f"Failed to parse {filename}: {exc}")

    if "plugin.json" in parsed:
        pj = parsed["plugin.json"]
        for key in ("name", "version", "description"):
            if not isinstance(pj.get(key), str) or not pj[key].strip():
                errors.append(f"plugin.json missing non-empty '{key}'")
        if pj.get("version") != EXPECTED_PLUGIN_VERSION:
            errors.append(
                f"plugin.json version must be {EXPECTED_PLUGIN_VERSION!r}, got {pj.get('version')!r}"
            )
        details["plugin_name"] = pj.get("name")
        details["plugin_version"] = pj.get("version")

    if "mcp_config.json" in parsed:
        mc = parsed["mcp_config.json"]
        servers = mc.get("mcpServers")
        if not isinstance(servers, dict) or not servers:
            errors.append("mcp_config.json missing non-empty 'mcpServers'")
        else:
            expected_ref = "${PLUGIN_ROOT}/server/mcp_server.py"
            found_ref = False
            for srv_cfg in servers.values():
                if isinstance(srv_cfg, dict):
                    args = srv_cfg.get("args")
                    if isinstance(args, list) and expected_ref in args:
                        found_ref = True
            if not found_ref:
                errors.append(f"mcp_config.json must reference {expected_ref}")
            mcp_script = plugin_dir / "server" / "mcp_server.py"
            if not mcp_script.is_file():
                errors.append(f"Missing MCP server script: {mcp_script}")
            details["mcp_server_script"] = str(mcp_script)

    if "hooks.json" in parsed:
        hj = parsed["hooks.json"]
        registered = set(hj.keys())
        missing_events = [e for e in EXPECTED_HOOK_EVENTS if e not in registered]
        if missing_events:
            errors.append(f"hooks.json missing lifecycle events: {missing_events}")

        script_paths: list[str] = []
        for event_name in EXPECTED_HOOK_EVENTS:
            entries = hj.get(event_name)
            if not isinstance(entries, list) or not entries:
                errors.append(f"hooks.json event '{event_name}' must be a non-empty list")
                continue
            for entry in entries:
                if not isinstance(entry, dict):
                    errors.append(f"hooks.json event '{event_name}' contains non-object entry")
                    continue
                nested = entry.get("hooks") if "hooks" in entry else [entry]
                if not isinstance(nested, list) or not nested:
                    errors.append(f"hooks.json event '{event_name}' has empty hooks list")
                    continue
                for hook_item in nested:
                    cmd = hook_item.get("command") if isinstance(hook_item, dict) else None
                    if not isinstance(cmd, str) or not cmd.strip():
                        errors.append(f"hooks.json event '{event_name}' missing command string")
                        continue
                    tokens = cmd.split()
                    script_tok = tokens[1] if len(tokens) >= 2 else tokens[0]
                    resolved = (plugin_dir / script_tok).resolve()
                    script_paths.append(script_tok)
                    if not resolved.is_file():
                        errors.append(f"hooks.json script not found for {event_name}: {script_tok}")
        details["hook_scripts"] = script_paths

    if errors:
        return False, "; ".join(errors), details
    return (
        True,
        f"plugin.json (v{EXPECTED_PLUGIN_VERSION}), mcp_config.json, and hooks.json valid with all scripts present",
        details,
    )


def _check_brain_template_and_notice(plugin_dir: Path) -> tuple[bool, str, dict[str, Any]]:
    errors: list[str] = []
    template_root = plugin_dir / "brain_template"
    notice_path = plugin_dir / "NOTICE"

    if not notice_path.is_file() or notice_path.stat().st_size == 0:
        errors.append("Missing or empty NOTICE at plugin root")

    required_template_files = [
        "index.md",
        "principles.md",
        "plans/index.md",
        *(f"principles/{name}" for name in EXPECTED_PRINCIPLES),
    ]
    present_files: list[str] = []
    missing_files: list[str] = []
    for rel in required_template_files:
        fpath = template_root / rel
        if fpath.is_file() and fpath.stat().st_size > 0:
            present_files.append(rel)
        else:
            missing_files.append(rel)

    if missing_files:
        errors.append(f"Missing brain_template files: {missing_files}")

    details = {
        "notice_present": notice_path.is_file(),
        "template_files_present": len(present_files),
        "principles_count": sum(1 for p in present_files if p.startswith("principles/")),
    }
    if errors:
        return False, "; ".join(errors), details
    return (
        True,
        f"NOTICE present and brain_template/ complete (index.md, principles.md, plans/index.md, all {len(EXPECTED_PRINCIPLES)} principles/*.md)",
        details,
    )


def _check_rules(plugin_dir: Path) -> tuple[bool, str, dict[str, Any]]:
    rules_path = plugin_dir / "rules" / "AGENTS.md"
    if not rules_path.is_file():
        return False, f"Missing {rules_path}", {}
    size = rules_path.stat().st_size
    details = {"path": str(rules_path), "bytes": size, "limit_bytes": MAX_RULES_BYTES}
    if size == 0:
        return False, "rules/AGENTS.md is empty", details
    if size >= MAX_RULES_BYTES:
        return False, f"rules/AGENTS.md is {size} bytes (must be < {MAX_RULES_BYTES})", details
    return True, f"rules/AGENTS.md present ({size} bytes < {MAX_RULES_BYTES})", details


def _parse_yaml_frontmatter(text: str) -> tuple[dict[str, Any] | None, list[str]]:
    """Lightweight stdlib YAML frontmatter parser supporting scalars, lists, and block scalars."""
    errors: list[str] = []
    lines = text.splitlines()
    if not lines or lines[0].strip() != "---":
        return None, ["Missing opening '---' delimiter"]

    closing_idx: int | None = None
    for idx in range(1, len(lines)):
        if lines[idx].strip() == "---":
            closing_idx = idx
            break
    if closing_idx is None:
        return None, ["Missing closing '---' delimiter"]

    fm: dict[str, Any] = {}
    fm_lines = lines[1:closing_idx]
    i = 0
    while i < len(fm_lines):
        raw = fm_lines[i]
        stripped = raw.strip()
        if not stripped or stripped.startswith("#"):
            i += 1
            continue
        if raw[0].isspace():
            errors.append(f"Unexpected indentation on line {i + 2}")
            i += 1
            continue
        if ":" not in raw:
            errors.append(f"Malformed frontmatter line {i + 2}: {raw!r}")
            i += 1
            continue
        key, val_part = raw.split(":", 1)
        key = key.strip()
        val = val_part.strip()
        if val in ("|", "|-", ">", ">-"):
            block: list[str] = []
            i += 1
            while i < len(fm_lines) and (fm_lines[i].strip() == "" or fm_lines[i][0].isspace()):
                block.append(fm_lines[i].strip())
                i += 1
            fm[key] = " ".join(b for b in block if b).strip()
            continue
        if val == "":
            items: list[str] = []
            j = i + 1
            while j < len(fm_lines):
                nxt = fm_lines[j]
                nxt_s = nxt.strip()
                if not nxt_s or nxt_s.startswith("#"):
                    j += 1
                    continue
                if nxt_s.startswith("- "):
                    items.append(nxt_s[2:].strip().strip("'\""))
                    j += 1
                else:
                    break
            fm[key] = items if items else ""
            i = j if items else i + 1
            continue
        if len(val) >= 2 and val[0] == val[-1] and val[0] in ("'", '"'):
            val = val[1:-1]
        fm[key] = val
        i += 1

    return fm, errors


def _check_agents_and_skills(plugin_dir: Path) -> tuple[bool, str, dict[str, Any]]:
    errors: list[str] = []
    found_agents: list[str] = []
    found_skills: list[str] = []

    for agent_name in EXPECTED_AGENTS:
        path = plugin_dir / "agents" / f"{agent_name}.md"
        if not path.is_file():
            errors.append(f"Missing agent file: agents/{agent_name}.md")
            continue
        fm, fm_errs = _parse_yaml_frontmatter(path.read_text(encoding="utf-8"))
        if fm is None or fm_errs:
            errors.append(f"Invalid frontmatter in agents/{agent_name}.md: {fm_errs}")
            continue
        if not isinstance(fm.get("name"), str) or not fm["name"].strip():
            errors.append(f"agents/{agent_name}.md missing 'name' in frontmatter")
        if not isinstance(fm.get("description"), str) or not fm["description"].strip():
            errors.append(f"agents/{agent_name}.md missing 'description' in frontmatter")
        found_agents.append(agent_name)

    for skill_name in EXPECTED_SKILLS:
        path = plugin_dir / "skills" / skill_name / "SKILL.md"
        if not path.is_file():
            errors.append(f"Missing skill file: skills/{skill_name}/SKILL.md")
            continue
        fm, fm_errs = _parse_yaml_frontmatter(path.read_text(encoding="utf-8"))
        if fm is None or fm_errs:
            errors.append(f"Invalid frontmatter in skills/{skill_name}/SKILL.md: {fm_errs}")
            continue
        if not isinstance(fm.get("name"), str) or not fm["name"].strip():
            errors.append(f"skills/{skill_name}/SKILL.md missing 'name' in frontmatter")
        if not isinstance(fm.get("description"), str) or not fm["description"].strip():
            errors.append(f"skills/{skill_name}/SKILL.md missing 'description' in frontmatter")
        found_skills.append(skill_name)

    details = {"agents": found_agents, "skills": found_skills}
    if errors:
        return False, "; ".join(errors), details
    return (
        True,
        f"All {len(found_agents)} agents and {len(found_skills)} skills valid with YAML frontmatter",
        details,
    )


def _check_sqlite_and_store(plugin_dir: Path) -> tuple[bool, str, dict[str, Any]]:
    details: dict[str, Any] = {
        "python_version": sys.version.split()[0],
        "sqlite_version": sqlite3.sqlite_version,
    }
    if str(plugin_dir) not in sys.path:
        sys.path.insert(0, str(plugin_dir))

    try:
        from core.memory import MemoryEngine
        from core.store import CognitiveStore
        from core.vault import BrainVaultEngine
    except Exception as exc:  # noqa: BLE001
        return False, f"Failed importing core store/memory/vault modules: {exc}", details

    try:
        with tempfile.TemporaryDirectory(prefix="agi_doctor_db_") as tmpdir:
            store = CognitiveStore(data_dir=tmpdir)
            conn = store.connect()
            try:
                mode = conn.execute("PRAGMA journal_mode").fetchone()[0]
                details["journal_mode"] = str(mode)
                conn.execute("SELECT COUNT(*) FROM memories_fts").fetchone()
            finally:
                conn.close()

            mem = MemoryEngine(store)
            created = mem.store_memory(
                "semantic",
                "Doctor FTS5 probe",
                "Verifying SQLite WAL and FTS5 porter unicode61 recall.",
                workspace="doctor-probe",
                tags=["doctor", "fts5"],
            )
            recalled = mem.recall("FTS5 porter recall", workspace="doctor-probe", limit=3)
            if not any(m["id"] == created["id"] for m in recalled):
                return False, "CognitiveStore FTS5 recall probe did not return stored record", details

            vault = BrainVaultEngine(store, template_dir=plugin_dir / "brain_template")
            init_res = vault.init_vault(seed_principles=True, force=False)
            details["vault_seeded_notes"] = int(init_res["total_notes"])
            if int(init_res["total_notes"]) < len(EXPECTED_PRINCIPLES) + 2:
                return (
                    False,
                    f"BrainVaultEngine seeded too few notes: {init_res['total_notes']}",
                    details,
                )
            vault.write_note(
                "codebase/doctor-probe.md",
                "# Doctor Probe\n\n- Linked to [[principles/prove-it-works]]\n",
                workspace="doctor-probe",
                sync_memory=True,
            )
            note = vault.read_note("codebase/doctor-probe")
            if "principles/prove-it-works" not in note.get("wikilinks", []):
                return False, "BrainVaultEngine read_note did not extract expected wikilinks", details
            audit = vault.audit_vault()
            if not audit.get("index_in_sync"):
                return False, "BrainVaultEngine audit_vault reported index out of sync", details
            details["vault_index_in_sync"] = True
    except Exception as exc:  # noqa: BLE001
        return False, f"SQLite/FTS5/BrainVault check failed: {exc}", details

    return (
        True,
        f"SQLite {sqlite3.sqlite_version} + FTS5 + CognitiveStore WAL + BrainVaultEngine probe succeeded",
        details,
    )


def _validate_hook_output(event: str, out: Any) -> str | None:
    if not isinstance(out, dict):
        return f"{event}: output is not a JSON object"
    keys = set(out.keys())
    if event == "SessionStart":
        if not (keys <= {"injectSteps"}):
            return f"SessionStart: unexpected keys {keys}"
        if "injectSteps" in out:
            steps = out["injectSteps"]
            if not isinstance(steps, list) or not steps:
                return "SessionStart: injectSteps must be a non-empty list"
            for st in steps:
                if not isinstance(st, dict) or set(st.keys()) != {"systemMessage"}:
                    return f"SessionStart: malformed injectStep {st!r}"
                inner = st["systemMessage"]
                if not isinstance(inner, dict) or set(inner.keys()) != {"systemMessage"}:
                    return f"SessionStart: malformed systemMessage {inner!r}"
    elif event == "PreInvocation":
        if not (keys <= {"injectSteps", "terminationBehavior"}):
            return f"PreInvocation: unexpected keys {keys}"
    elif event == "PreToolUse":
        if not (keys <= {"decision", "reason"}):
            return f"PreToolUse: unexpected keys {keys}"
        if out.get("decision") not in {"allow", "deny", "ask", "force_ask"}:
            return f"PreToolUse: invalid decision {out.get('decision')!r}"
    elif event == "PostToolUse":
        if out != {}:
            return f"PostToolUse: expected empty {{}}, got {out!r}"
    elif event == "Stop":
        if not (keys <= {"decision", "reason"}):
            return f"Stop: unexpected keys {keys}"
        if out.get("decision") not in {"allow", "continue"}:
            return f"Stop: invalid decision {out.get('decision')!r}"
    return None


def _check_hooks_smoke(plugin_dir: Path) -> tuple[bool, str, dict[str, Any]]:
    details: dict[str, Any] = {}
    errors: list[str] = []

    with tempfile.TemporaryDirectory(prefix="agi_doctor_hooks_") as tmpdir:
        tmp_path = Path(tmpdir)
        data_dir = tmp_path / "data"
        art_dir = tmp_path / "artifacts"
        ws_dir = tmp_path / "ws"
        data_dir.mkdir(parents=True, exist_ok=True)
        art_dir.mkdir(parents=True, exist_ok=True)
        ws_dir.mkdir(parents=True, exist_ok=True)

        env = dict(os.environ)
        env.pop("PLUGIN_DATA", None)
        env["AGI_DATA_DIR"] = str(data_dir)
        env["PYTHONDONTWRITEBYTECODE"] = "1"

        base_payload = {
            "conversationId": "doctor_conv_1",
            "workspacePaths": [str(ws_dir)],
            "transcriptPath": str(tmp_path / "transcript.jsonl"),
            "artifactDirectoryPath": str(art_dir),
            "modelName": "doctor-probe",
            "lastUserInput": "Check system status",
            "cwd": str(ws_dir),
        }

        probe_note = data_dir / "brain" / "codebase" / "doctor-hook-note.md"
        cases = [
            ("SessionStart", "hooks/session_start.py", {**base_payload, "hookEventName": "SessionStart"}),
            (
                "PreInvocation",
                "hooks/pre_invocation.py",
                {**base_payload, "hookEventName": "PreInvocation", "invocationNum": 0},
            ),
            (
                "PreToolUse",
                "hooks/pre_tool_use.py",
                {
                    **base_payload,
                    "hookEventName": "PreToolUse",
                    "toolCall": {"id": "tc_1", "name": "run_command", "args": {"CommandLine": "echo ok"}},
                },
            ),
            (
                "PostToolUse",
                "hooks/post_tool_use.py",
                {
                    **base_payload,
                    "hookEventName": "PostToolUse",
                    "toolCall": {
                        "id": "tc_2",
                        "name": "write_to_file",
                        "args": {"TargetFile": str(probe_note)},
                    },
                },
            ),
            (
                "Stop",
                "hooks/stop_gate.py",
                {
                    **base_payload,
                    "hookEventName": "Stop",
                    "terminationReason": "NO_TOOL_CALL",
                    "fullyIdle": True,
                    "continuationActive": False,
                },
            ),
        ]

        for event, rel_script, payload in cases:
            if event == "PostToolUse":
                probe_note.parent.mkdir(parents=True, exist_ok=True)
                probe_note.write_text("# Doctor Hook Note\n\n- Auto-indexed by PostToolUse\n", encoding="utf-8")

            script_path = plugin_dir / rel_script
            try:
                proc = subprocess.run(
                    [sys.executable, "-B", str(script_path)],
                    input=json.dumps(payload),
                    text=True,
                    capture_output=True,
                    cwd=str(plugin_dir),
                    env=env,
                    timeout=10,
                    check=False,
                )
            except Exception as exc:  # noqa: BLE001
                errors.append(f"{event}: failed to execute {rel_script}: {exc}")
                continue

            if proc.returncode != 0:
                errors.append(f"{event}: exit code {proc.returncode} (stderr={proc.stderr.strip()!r})")
                continue

            try:
                out = json.loads(proc.stdout)
            except json.JSONDecodeError as exc:
                errors.append(f"{event}: invalid JSON stdout {proc.stdout!r} ({exc})")
                continue

            schema_err = _validate_hook_output(event, out)
            if schema_err:
                errors.append(schema_err)
                continue

            if event == "SessionStart":
                boot_msg = out.get("injectSteps", [{}])[0].get("systemMessage", {}).get("systemMessage", "")
                if "Brain Vault Index:" not in boot_msg or "[[" not in boot_msg:
                    errors.append("SessionStart: missing Brain Vault Index wikilinks in boot message")
                    continue
                if len(boot_msg) > 2200:
                    errors.append(f"SessionStart: boot message exceeds 2200 chars ({len(boot_msg)})")
                    continue
            elif event == "PostToolUse":
                index_file = data_dir / "brain" / "index.md"
                if not index_file.is_file():
                    errors.append("PostToolUse: brain/index.md missing after auto-reindex probe")
                    continue
                index_text = index_file.read_text(encoding="utf-8")
                if "[[codebase/doctor-hook-note]]" not in index_text:
                    errors.append("PostToolUse: failed to auto-rebuild brain/index.md with [[codebase/doctor-hook-note]]")
                    continue
                details["post_tool_use_auto_reindex"] = "ok"

            details[event] = "ok"

    if errors:
        return False, "; ".join(errors), details
    return (
        True,
        "All 5 lifecycle hook subprocess smoke tests passed strict ProtoJSON validation (including Brain Vault auto-index)",
        details,
    )


def _check_mcp_server(plugin_dir: Path) -> tuple[bool, str, dict[str, Any]]:
    server_script = plugin_dir / "server" / "mcp_server.py"
    if not server_script.is_file():
        return False, f"Missing MCP server script: {server_script}", {}

    details: dict[str, Any] = {}
    with tempfile.TemporaryDirectory(prefix="agi_doctor_mcp_") as tmpdir:
        env = dict(os.environ)
        env.pop("PLUGIN_DATA", None)
        env["AGI_DATA_DIR"] = tmpdir
        env["PYTHONUNBUFFERED"] = "1"
        env["PYTHONDONTWRITEBYTECODE"] = "1"

        proc = subprocess.Popen(
            [sys.executable, "-B", "-u", str(server_script)],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            cwd=str(plugin_dir),
            env=env,
        )
        assert proc.stdin is not None and proc.stdout is not None and proc.stderr is not None

        def send(msg: dict[str, Any]) -> None:
            raw = (json.dumps(msg, separators=(",", ":")) + "\n").encode("utf-8")
            proc.stdin.write(raw)
            proc.stdin.flush()

        def recv() -> dict[str, Any]:
            line = proc.stdout.readline()
            if not line:
                stderr_out = proc.stderr.read().decode("utf-8", errors="replace")
                raise RuntimeError(f"Unexpected EOF from MCP server (stderr={stderr_out!r})")
            return json.loads(line.decode("utf-8"))

        try:
            # 1. initialize
            send(
                {
                    "jsonrpc": "2.0",
                    "id": 1,
                    "method": "initialize",
                    "params": {
                        "protocolVersion": "2025-03-26",
                        "capabilities": {},
                        "clientInfo": {"name": "agi-doctor", "version": EXPECTED_PLUGIN_VERSION},
                    },
                }
            )
            init_resp = recv()
            if init_resp.get("id") != 1 or "result" not in init_resp:
                return False, f"initialize failed: {init_resp!r}", details
            init_res = init_resp["result"]
            server_info = init_res.get("serverInfo", {})
            if server_info.get("name") != "antigravity-agi" or server_info.get("version") != EXPECTED_PLUGIN_VERSION:
                return False, f"Unexpected serverInfo: {server_info!r}", details
            details["protocolVersion"] = init_res.get("protocolVersion")
            details["serverVersion"] = server_info.get("version")

            # 2. notifications/initialized (no response)
            send({"jsonrpc": "2.0", "method": "notifications/initialized", "params": {}})

            # 3. ping
            send({"jsonrpc": "2.0", "id": 2, "method": "ping", "params": {}})
            ping_resp = recv()
            if ping_resp.get("id") != 2 or ping_resp.get("result") != {}:
                return False, f"ping failed: {ping_resp!r}", details

            # 4. tools/list
            send({"jsonrpc": "2.0", "id": 3, "method": "tools/list", "params": {}})
            tools_resp = recv()
            tools = tools_resp.get("result", {}).get("tools", [])
            tool_names = [t.get("name") for t in tools if isinstance(t, dict)]
            details["tool_count"] = len(tool_names)
            if set(tool_names) != set(EXPECTED_TOOLS) or len(tool_names) != len(EXPECTED_TOOLS):
                missing = sorted(set(EXPECTED_TOOLS) - set(tool_names))
                extra = sorted(set(tool_names) - set(EXPECTED_TOOLS))
                return (
                    False,
                    f"tools/list mismatch (count={len(tool_names)}, missing={missing}, extra={extra})",
                    details,
                )

            # 5. tools/call(cognitive_status)
            send(
                {
                    "jsonrpc": "2.0",
                    "id": 4,
                    "method": "tools/call",
                    "params": {"name": "cognitive_status", "arguments": {}},
                }
            )
            status_resp = recv()
            status_res = status_resp.get("result", {})
            if status_res.get("isError") is not False:
                return False, f"cognitive_status returned error: {status_resp!r}", details
            content = status_res.get("content", [])
            if not content or content[0].get("type") != "text":
                return False, f"cognitive_status malformed content: {status_res!r}", details
            status_payload = json.loads(content[0]["text"])
            for req_key in ("memory", "graph", "brain_vault"):
                if req_key not in status_payload:
                    return False, f"cognitive_status missing '{req_key}': {list(status_payload.keys())}", details

            # 6. resources/list
            send({"jsonrpc": "2.0", "id": 5, "method": "resources/list", "params": {}})
            res_list_resp = recv()
            resources = res_list_resp.get("result", {}).get("resources", [])
            res_uris = [r.get("uri") for r in resources if isinstance(r, dict)]
            details["resource_count"] = len(res_uris)
            if set(res_uris) != set(EXPECTED_RESOURCES) or len(res_uris) != len(EXPECTED_RESOURCES):
                return False, f"resources/list mismatch: got {res_uris}", details

            # 7. resources/read(agi://status, agi://brain/index, agi://brain/principles)
            resource_checks = [
                (6, "agi://status", "data_dir"),
                (7, "agi://brain/index", "wikilinks"),
                (8, "agi://brain/principles", "wikilinks"),
            ]
            for req_id, uri, required_key in resource_checks:
                send(
                    {
                        "jsonrpc": "2.0",
                        "id": req_id,
                        "method": "resources/read",
                        "params": {"uri": uri},
                    }
                )
                read_resp = recv()
                contents = read_resp.get("result", {}).get("contents", [])
                if not contents or contents[0].get("uri") != uri:
                    return False, f"resources/read({uri}) failed: {read_resp!r}", details
                parsed_res = json.loads(contents[0]["text"])
                if required_key not in parsed_res:
                    return False, f"{uri} missing {required_key}: {parsed_res!r}", details

            proc.stdin.close()
            proc.wait(timeout=10)
            if proc.returncode != 0:
                stderr_out = proc.stderr.read().decode("utf-8", errors="replace")
                return False, f"MCP server exited with code {proc.returncode}: {stderr_out}", details
        except Exception as exc:  # noqa: BLE001
            proc.kill()
            proc.wait(timeout=5)
            return False, f"MCP handshake failed: {exc}", details
        finally:
            try:
                if proc.poll() is None:
                    proc.kill()
                    proc.wait(timeout=5)
            except Exception:  # noqa: BLE001
                pass
            for stream in (proc.stdin, proc.stdout, proc.stderr):
                try:
                    if stream is not None and not stream.closed:
                        stream.close()
                except OSError:
                    pass

    return (
        True,
        "Live MCP stdio handshake passed (29 tools, cognitive_status, 6 resources, agi://status, agi://brain/index, agi://brain/principles)",
        details,
    )


def run_doctor(plugin_dir: Path) -> dict[str, Any]:
    checks_spec = [
        ("manifests_and_wiring", _check_manifests),
        ("brain_template_and_notice", _check_brain_template_and_notice),
        ("rules_agents_md", _check_rules),
        ("agents_and_skills_frontmatter", _check_agents_and_skills),
        ("sqlite_fts5_cognitive_store", _check_sqlite_and_store),
        ("hooks_subprocess_smoke", _check_hooks_smoke),
        ("mcp_server_live_handshake", _check_mcp_server),
    ]

    results: list[dict[str, Any]] = []
    all_passed = True
    for name, fn in checks_spec:
        passed, message, details = fn(plugin_dir)
        if not passed:
            all_passed = False
        results.append(
            {
                "check": name,
                "status": "PASS" if passed else "FAIL",
                "passed": passed,
                "message": message,
                "details": details,
            }
        )

    return {
        "plugin_dir": str(plugin_dir),
        "all_passed": all_passed,
        "checks": results,
    }


def main(argv: list[str] | None = None) -> int:
    default_plugin_dir = Path(__file__).resolve().parent.parent
    parser = argparse.ArgumentParser(
        description="Run Antigravity AGI plugin health and end-to-end verification checks."
    )
    parser.add_argument(
        "--plugin-dir",
        type=Path,
        default=default_plugin_dir,
        help="Path to the antigravity-agi plugin root directory.",
    )
    parser.add_argument(
        "--json",
        action="store_true",
        dest="as_json",
        help="Emit machine-readable JSON output.",
    )
    args = parser.parse_args(argv)
    plugin_dir = args.plugin_dir.expanduser().resolve()

    report = run_doctor(plugin_dir)

    if args.as_json:
        print(json.dumps(report, indent=2))
    else:
        print(f"Antigravity AGI Doctor — {report['plugin_dir']}")
        print("-" * 72)
        for item in report["checks"]:
            print(f"[{item['status']}] {item['check']}: {item['message']}")
        print("-" * 72)
        summary = "ALL CHECKS PASSED" if report["all_passed"] else "ONE OR MORE CHECKS FAILED"
        print(f"Result: {summary}")

    return 0 if report["all_passed"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
