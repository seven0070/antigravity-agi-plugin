#!/usr/bin/env python3
"""Pure-stdlib Stdio JSON-RPC 2.0 MCP server for the Antigravity AGI Cognitive OS.

Supports both newline-delimited JSON-RPC 2.0 (MCP 2024-11-05 / 2025-03-26) and
LSP-style ``Content-Length: N\\r\\n\\r\\n`` framing, replying in the same framing
style used by the client.
"""

from __future__ import annotations

import json
import os
import sys
from pathlib import Path
from typing import Any, BinaryIO, Callable

PLUGIN_ROOT = Path(__file__).resolve().parent.parent
if str(PLUGIN_ROOT) not in sys.path:
    sys.path.insert(0, str(PLUGIN_ROOT))

from core.adapters import optional_external_reason
from core.blackboard import VALID_ENTRY_TYPES, VALID_STATUSES, BlackboardEngine
from core.evolution import SkillEvolutionEngine
from core.goals import VALID_GOAL_STATUSES, GoalEngine
from core.graph import KnowledgeGraph
from core.memory import VALID_TIERS, MemoryEngine
from core.store import CognitiveStore

SERVER_NAME = "antigravity-agi"
SERVER_VERSION = "1.0.0"
DEFAULT_PROTOCOL_VERSION = "2025-03-26"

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
)

EXPECTED_RESOURCES: tuple[str, ...] = (
    "agi://status",
    "agi://goals/active",
    "agi://memory/recent",
    "agi://graph/summary",
)


def _tool_definitions() -> list[dict[str, Any]]:
    """Return MCP tool definitions with JSON Schemas for all 23 cognitive tools."""
    return [
        {
            "name": "memory_store",
            "description": (
                "Store a persistent memory in one of the 4 cognitive tiers "
                "(working, episodic, semantic, procedural) and index it in FTS5."
            ),
            "inputSchema": {
                "type": "object",
                "properties": {
                    "tier": {
                        "type": "string",
                        "enum": list(VALID_TIERS),
                        "description": "Cognitive memory tier.",
                    },
                    "title": {
                        "type": "string",
                        "description": "Concise title summarizing the memory.",
                    },
                    "content": {
                        "type": "string",
                        "description": "Detailed memory payload (never include secrets or raw PII).",
                    },
                    "workspace": {
                        "type": "string",
                        "default": "global",
                        "description": "Workspace scope path or 'global'.",
                    },
                    "tags": {
                        "type": "array",
                        "items": {"type": "string"},
                        "description": "Optional search tags.",
                    },
                    "importance": {
                        "type": "number",
                        "minimum": 0.0,
                        "maximum": 1.0,
                        "default": 0.5,
                        "description": "Importance weight in [0.0, 1.0].",
                    },
                    "confidence": {
                        "type": "number",
                        "minimum": 0.0,
                        "maximum": 1.0,
                        "default": 0.8,
                        "description": "Epistemic confidence in [0.0, 1.0].",
                    },
                    "source": {
                        "type": "string",
                        "default": "agent",
                        "description": "Origin identifier for the memory.",
                    },
                },
                "required": ["tier", "title", "content"],
                "additionalProperties": False,
            },
        },
        {
            "name": "memory_recall",
            "description": (
                "Hybrid memory recall combining SQLite FTS5 BM25, TF-IDF cosine, "
                "Ebbinghaus recency/access reinforcement, importance, and 1-hop KG expansion."
            ),
            "inputSchema": {
                "type": "object",
                "properties": {
                    "query": {
                        "type": "string",
                        "description": "Free-text search query (safely sanitized for FTS5).",
                    },
                    "workspace": {
                        "type": "string",
                        "description": "Optional workspace scope filter.",
                    },
                    "tiers": {
                        "type": "array",
                        "items": {"type": "string", "enum": list(VALID_TIERS)},
                        "description": "Optional subset of memory tiers to search.",
                    },
                    "limit": {
                        "type": "integer",
                        "minimum": 1,
                        "default": 8,
                        "description": "Maximum memories to return.",
                    },
                    "include_global": {
                        "type": "boolean",
                        "default": True,
                        "description": "Include 'global' memories when workspace is set.",
                    },
                    "expand_graph": {
                        "type": "boolean",
                        "default": True,
                        "description": "Boost memories matching 1-hop Knowledge Graph neighbors.",
                    },
                },
                "required": ["query"],
                "additionalProperties": False,
            },
        },
        {
            "name": "memory_consolidate",
            "description": (
                "Deduplicate near-identical episodic memories (Jaccard > 0.85), "
                "promote recurring patterns to semantic/procedural tiers, and prune stale working memories."
            ),
            "inputSchema": {
                "type": "object",
                "properties": {
                    "workspace": {
                        "type": "string",
                        "description": "Optional workspace scope; consolidates all workspaces if omitted.",
                    },
                    "working_ttl_hours": {
                        "type": "number",
                        "minimum": 0.0,
                        "default": 24.0,
                        "description": "TTL in hours for pruning low-importance (< 0.7) working memories.",
                    },
                },
                "additionalProperties": False,
            },
        },
        {
            "name": "memory_forget",
            "description": "Soft-supersede or hard-delete a memory record by ID.",
            "inputSchema": {
                "type": "object",
                "properties": {
                    "memory_id": {
                        "type": "string",
                        "description": "ID of the memory to supersede or delete.",
                    },
                    "hard_delete": {
                        "type": "boolean",
                        "default": False,
                        "description": "If true, permanently delete instead of soft-superseding.",
                    },
                    "superseded_by": {
                        "type": "string",
                        "description": "Optional replacement memory ID or reason marker.",
                    },
                },
                "required": ["memory_id"],
                "additionalProperties": False,
            },
        },
        {
            "name": "graph_upsert_node",
            "description": "Insert or update a canonicalized entity node in the typed Knowledge Graph.",
            "inputSchema": {
                "type": "object",
                "properties": {
                    "kind": {
                        "type": "string",
                        "description": "Entity type (e.g., module, service, invariant, concept, bug).",
                    },
                    "name": {
                        "type": "string",
                        "description": "Human-readable entity name (canonicalized for deduplication).",
                    },
                    "workspace": {
                        "type": "string",
                        "default": "global",
                        "description": "Workspace scope path or 'global'.",
                    },
                    "attributes": {
                        "type": "object",
                        "description": "Key-value attributes merged on update.",
                    },
                    "confidence": {
                        "type": "number",
                        "minimum": 0.0,
                        "maximum": 1.0,
                        "default": 0.8,
                        "description": "Confidence score in [0.0, 1.0].",
                    },
                },
                "required": ["kind", "name"],
                "additionalProperties": False,
            },
        },
        {
            "name": "graph_upsert_edge",
            "description": (
                "Auto-upsert source and destination entity nodes and insert or update "
                "a typed directed relationship edge in the Knowledge Graph."
            ),
            "inputSchema": {
                "type": "object",
                "properties": {
                    "src_name": {"type": "string", "description": "Source entity name."},
                    "src_kind": {"type": "string", "description": "Source entity kind."},
                    "relation": {
                        "type": "string",
                        "description": "Relationship label (e.g., depends_on, implements, contradicts).",
                    },
                    "dst_name": {"type": "string", "description": "Destination entity name."},
                    "dst_kind": {"type": "string", "description": "Destination entity kind."},
                    "workspace": {
                        "type": "string",
                        "default": "global",
                        "description": "Workspace scope path or 'global'.",
                    },
                    "weight": {
                        "type": "number",
                        "minimum": 0.0,
                        "default": 1.0,
                        "description": "Edge weight (>= 0.0).",
                    },
                    "evidence": {
                        "type": "string",
                        "default": "",
                        "description": "Supporting citation or evidence text.",
                    },
                },
                "required": ["src_name", "src_kind", "relation", "dst_name", "dst_kind"],
                "additionalProperties": False,
            },
        },
        {
            "name": "graph_query",
            "description": "Run a multi-hop BFS neighborhood traversal around a Knowledge Graph entity.",
            "inputSchema": {
                "type": "object",
                "properties": {
                    "entity_name": {
                        "type": "string",
                        "description": "Entity name to start BFS traversal from.",
                    },
                    "workspace": {
                        "type": "string",
                        "description": "Optional workspace scope (falls back to 'global').",
                    },
                    "max_hops": {
                        "type": "integer",
                        "minimum": 1,
                        "default": 2,
                        "description": "Maximum hop depth.",
                    },
                    "relation_filter": {
                        "oneOf": [
                            {"type": "string"},
                            {"type": "array", "items": {"type": "string"}},
                        ],
                        "description": "Optional single relation or list of relations to traverse.",
                    },
                    "limit": {
                        "type": "integer",
                        "minimum": 1,
                        "default": 25,
                        "description": "Maximum nodes to visit.",
                    },
                },
                "required": ["entity_name"],
                "additionalProperties": False,
            },
        },
        {
            "name": "graph_contradictions",
            "description": (
                "Detect explicit contradiction edges in the Knowledge Graph and "
                "conflicting active semantic memories."
            ),
            "inputSchema": {
                "type": "object",
                "properties": {
                    "workspace": {
                        "type": "string",
                        "description": "Optional workspace filter.",
                    },
                },
                "additionalProperties": False,
            },
        },
        {
            "name": "goal_create",
            "description": "Create a goal node in the persistent metacognitive Goal DAG.",
            "inputSchema": {
                "type": "object",
                "properties": {
                    "title": {"type": "string", "description": "Concise goal title."},
                    "description": {"type": "string", "default": "", "description": "Detailed goal context."},
                    "acceptance_criteria": {
                        "type": "array",
                        "items": {
                            "oneOf": [
                                {"type": "string"},
                                {
                                    "type": "object",
                                    "properties": {
                                        "text": {"type": "string"},
                                        "done": {"type": "boolean"},
                                    },
                                    "required": ["text"],
                                },
                            ]
                        },
                        "description": "Binary-verifiable acceptance criteria.",
                    },
                    "verification_command": {
                        "type": "string",
                        "description": "Executable command to verify this goal.",
                    },
                    "parent_id": {"type": "string", "description": "Optional parent goal ID."},
                    "depends_on": {
                        "type": "array",
                        "items": {"type": "string"},
                        "description": "List of prerequisite goal IDs that must be done first.",
                    },
                    "workspace": {"type": "string", "default": "global"},
                    "conversation_id": {"type": "string", "description": "Optional conversation ID."},
                    "priority": {"type": "integer", "default": 5, "description": "Higher priority executes first."},
                    "status": {
                        "type": "string",
                        "enum": list(VALID_GOAL_STATUSES),
                        "default": "active",
                    },
                },
                "required": ["title"],
                "additionalProperties": False,
            },
        },
        {
            "name": "goal_update",
            "description": (
                "Update goal status, confidence, acceptance criteria, or notes. "
                "Enforces unmet dependencies and acceptance criteria before marking 'done' unless force=true."
            ),
            "inputSchema": {
                "type": "object",
                "properties": {
                    "goal_id": {"type": "string", "description": "Goal ID to update."},
                    "status": {"type": "string", "enum": list(VALID_GOAL_STATUSES)},
                    "confidence": {"type": "number", "minimum": 0.0, "maximum": 1.0},
                    "criteria_updates": {
                        "type": "array",
                        "items": {
                            "type": "object",
                            "properties": {
                                "index": {"type": "integer", "minimum": 0},
                                "text": {"type": "string"},
                                "done": {"type": "boolean"},
                            },
                            "required": ["done"],
                        },
                        "description": "List of criterion completion updates by index or text.",
                    },
                    "notes": {"type": "string", "description": "Verification notes or blocker rationale."},
                    "force": {
                        "type": "boolean",
                        "default": False,
                        "description": "Bypass unmet dependency/criteria checks when setting status='done'.",
                    },
                },
                "required": ["goal_id"],
                "additionalProperties": False,
            },
        },
        {
            "name": "goal_tree",
            "description": "Return nested Goal DAG trees ordered by priority DESC, created_at ASC.",
            "inputSchema": {
                "type": "object",
                "properties": {
                    "workspace": {"type": "string", "description": "Optional workspace filter."},
                    "conversation_id": {"type": "string", "description": "Optional conversation ID filter."},
                    "include_done": {
                        "type": "boolean",
                        "default": False,
                        "description": "Include completed ('done') goals.",
                    },
                },
                "additionalProperties": False,
            },
        },
        {
            "name": "hypothesis_record",
            "description": "Record a falsifiable hypothesis optionally linked to a goal.",
            "inputSchema": {
                "type": "object",
                "properties": {
                    "statement": {"type": "string", "description": "Falsifiable claim or root-cause hypothesis."},
                    "goal_id": {"type": "string", "description": "Optional linked goal ID."},
                    "workspace": {"type": "string", "default": "global"},
                    "predictions": {
                        "type": "array",
                        "items": {"type": "string"},
                        "description": "Observable predictions if the hypothesis holds.",
                    },
                    "falsification_test": {
                        "type": "string",
                        "default": "",
                        "description": "Concrete experiment or test that would disprove this claim.",
                    },
                    "confidence": {
                        "type": "number",
                        "minimum": 0.01,
                        "maximum": 0.99,
                        "default": 0.5,
                    },
                },
                "required": ["statement"],
                "additionalProperties": False,
            },
        },
        {
            "name": "hypothesis_evaluate",
            "description": (
                "Append empirical evidence to a hypothesis and update bounded confidence "
                "(>= 0.85 -> supported, <= 0.15 -> refuted)."
            ),
            "inputSchema": {
                "type": "object",
                "properties": {
                    "hypothesis_id": {"type": "string", "description": "Hypothesis ID to evaluate."},
                    "evidence": {"type": "string", "description": "Observed empirical evidence."},
                    "supports": {
                        "type": "boolean",
                        "description": "True if evidence supports the hypothesis, False if it refutes it.",
                    },
                    "confidence_delta": {
                        "type": "number",
                        "minimum": 0.0,
                        "maximum": 1.0,
                        "default": 0.2,
                        "description": "Magnitude of confidence adjustment.",
                    },
                },
                "required": ["hypothesis_id", "evidence", "supports"],
                "additionalProperties": False,
            },
        },
        {
            "name": "blackboard_post",
            "description": "Post a structured deliberation entry to a shared multi-agent blackboard topic.",
            "inputSchema": {
                "type": "object",
                "properties": {
                    "topic": {"type": "string", "description": "Shared deliberation topic key."},
                    "author": {"type": "string", "description": "Agent or role posting the entry."},
                    "entry_type": {
                        "type": "string",
                        "enum": list(VALID_ENTRY_TYPES),
                        "description": "Structured entry classification.",
                    },
                    "content": {"type": "string", "description": "Entry body."},
                    "workspace": {"type": "string", "default": "global"},
                    "parent_id": {"type": "string", "description": "Optional parent blackboard entry ID."},
                    "metadata": {"type": "object", "description": "Optional structured metadata."},
                },
                "required": ["topic", "author", "entry_type", "content"],
                "additionalProperties": False,
            },
        },
        {
            "name": "blackboard_read",
            "description": "Read structured blackboard entries filtered by topic, workspace, and status.",
            "inputSchema": {
                "type": "object",
                "properties": {
                    "topic": {"type": "string", "description": "Optional topic filter."},
                    "workspace": {"type": "string", "description": "Optional workspace filter."},
                    "status": {"type": "string", "enum": list(VALID_STATUSES)},
                    "limit": {"type": "integer", "minimum": 1, "default": 30},
                },
                "additionalProperties": False,
            },
        },
        {
            "name": "blackboard_resolve",
            "description": (
                "Mark open entries on a blackboard topic resolved, record a final decision entry, "
                "and optionally mirror the decision into semantic memory."
            ),
            "inputSchema": {
                "type": "object",
                "properties": {
                    "topic": {"type": "string", "description": "Blackboard topic to resolve."},
                    "decision_summary": {"type": "string", "description": "Final decision summary."},
                    "author": {"type": "string", "default": "coordinator"},
                    "workspace": {"type": "string", "default": "global"},
                    "mirror_to_memory": {"type": "boolean", "default": True},
                },
                "required": ["topic", "decision_summary"],
                "additionalProperties": False,
            },
        },
        {
            "name": "skill_propose",
            "description": (
                "Validate a candidate SKILL.md specification, stage valid versions on disk, "
                "and record the versioned entry in SQLite."
            ),
            "inputSchema": {
                "type": "object",
                "properties": {
                    "name": {"type": "string", "description": "Skill slug (lowercase alphanumeric + hyphens)."},
                    "description": {"type": "string", "description": "Skill description."},
                    "content": {"type": "string", "description": "Full SKILL.md content including YAML frontmatter."},
                    "source_episodes": {
                        "type": "array",
                        "items": {"type": "string"},
                        "description": "Optional source episodic memory IDs.",
                    },
                },
                "required": ["name", "description", "content"],
                "additionalProperties": False,
            },
        },
        {
            "name": "skill_validate",
            "description": (
                "Validate a candidate skill slug, YAML frontmatter, body substance, "
                "and security rules without persisting it."
            ),
            "inputSchema": {
                "type": "object",
                "properties": {
                    "name": {"type": "string", "description": "Candidate skill slug."},
                    "content": {"type": "string", "description": "Full SKILL.md content to validate."},
                },
                "required": ["name", "content"],
                "additionalProperties": False,
            },
        },
        {
            "name": "skill_promote",
            "description": "Atomically promote a validated staged or rolled-back skill version to disk.",
            "inputSchema": {
                "type": "object",
                "properties": {
                    "name": {"type": "string", "description": "Skill slug to promote."},
                    "version": {"type": "integer", "minimum": 1, "description": "Optional version number."},
                    "target_skills_dir": {
                        "type": "string",
                        "description": "Optional target directory (defaults to <data_dir>/evolved_skills).",
                    },
                },
                "required": ["name"],
                "additionalProperties": False,
            },
        },
        {
            "name": "skill_rollback",
            "description": "Atomically roll back a promoted skill to a previous version or cleanly remove v1.",
            "inputSchema": {
                "type": "object",
                "properties": {
                    "name": {"type": "string", "description": "Skill slug to roll back."},
                    "target_version": {
                        "type": "integer",
                        "minimum": 1,
                        "description": "Optional explicit prior version to restore.",
                    },
                    "target_skills_dir": {
                        "type": "string",
                        "description": "Optional target directory override.",
                    },
                },
                "required": ["name"],
                "additionalProperties": False,
            },
        },
        {
            "name": "skill_telemetry",
            "description": (
                "Record execution outcome telemetry for an evolved skill and flag "
                "degraded skills (needs_attention when total >= 3 and failure_rate > 0.4)."
            ),
            "inputSchema": {
                "type": "object",
                "properties": {
                    "name": {"type": "string", "description": "Skill slug."},
                    "success": {"type": "boolean", "description": "Whether the skill execution succeeded."},
                    "notes": {"type": "string", "default": "", "description": "Optional telemetry notes."},
                },
                "required": ["name", "success"],
                "additionalProperties": False,
            },
        },
        {
            "name": "cognitive_status",
            "description": (
                "Return aggregated Cognitive OS health metrics: storage paths, memory stats, "
                "graph summary, active goals count, open blackboard count, evolved skills summary, "
                "and optional external adapter availability booleans (never exposing keys)."
            ),
            "inputSchema": {
                "type": "object",
                "properties": {
                    "workspace": {
                        "type": "string",
                        "description": "Optional workspace filter.",
                    },
                },
                "additionalProperties": False,
            },
        },
        {
            "name": "external_reason",
            "description": (
                "Optional second-opinion reasoning via configured Gemini or NVIDIA NIM APIs; "
                "degrades cleanly offline when no API keys are configured."
            ),
            "inputSchema": {
                "type": "object",
                "properties": {
                    "prompt": {"type": "string", "description": "Reasoning prompt."},
                    "system": {"type": "string", "default": "", "description": "Optional system prompt."},
                    "provider": {
                        "type": "string",
                        "enum": ["auto", "gemini", "nvidia"],
                        "default": "auto",
                    },
                    "model": {"type": "string", "description": "Optional model override."},
                    "timeout_sec": {
                        "type": "integer",
                        "minimum": 1,
                        "maximum": 120,
                        "default": 30,
                    },
                },
                "required": ["prompt"],
                "additionalProperties": False,
            },
        },
    ]


def _resource_definitions() -> list[dict[str, Any]]:
    """Return MCP resource definitions for all 4 cognitive resources."""
    return [
        {
            "uri": "agi://status",
            "name": "Cognitive OS Status",
            "description": (
                "Live Cognitive OS health snapshot across memory tiers, knowledge graph, "
                "active goals, open blackboard entries, evolved skills, and optional adapter readiness."
            ),
            "mimeType": "application/json",
        },
        {
            "uri": "agi://goals/active",
            "name": "Active Goal DAG",
            "description": (
                "Current nested Goal DAG of unfinished (pending, active, blocked, verifying) "
                "goals and unmet acceptance criteria."
            ),
            "mimeType": "application/json",
        },
        {
            "uri": "agi://memory/recent",
            "name": "Recent Memories",
            "description": "Most recently updated active memories across all cognitive tiers.",
            "mimeType": "application/json",
        },
        {
            "uri": "agi://graph/summary",
            "name": "Knowledge Graph Summary",
            "description": "Knowledge Graph node/edge distributions, top hub entities, and open contradictions.",
            "mimeType": "application/json",
        },
    ]


def _count_tree_nodes(tree: list[dict[str, Any]]) -> int:
    total = 0
    for node in tree:
        total += 1
        children = node.get("children")
        if isinstance(children, list) and children:
            total += _count_tree_nodes(children)
    return total


def _require_str(args: dict[str, Any], key: str) -> str:
    if key not in args or not isinstance(args[key], str):
        raise ValueError(f"Missing or invalid required string parameter: {key!r}")
    return args[key]


def _require_bool(args: dict[str, Any], key: str) -> bool:
    if key not in args or not isinstance(args[key], bool):
        raise ValueError(f"Missing or invalid required boolean parameter: {key!r}")
    return args[key]


def _opt_str(args: dict[str, Any], key: str, default: str | None = None) -> str | None:
    val = args.get(key)
    if val is None:
        return default
    if not isinstance(val, str):
        raise ValueError(f"Parameter {key!r} must be a string")
    return val


def _opt_int(args: dict[str, Any], key: str, default: int | None = None) -> int | None:
    val = args.get(key)
    if val is None:
        return default
    if isinstance(val, bool) or not isinstance(val, int):
        raise ValueError(f"Parameter {key!r} must be an integer")
    return val


def _opt_float(args: dict[str, Any], key: str, default: float | None = None) -> float | None:
    val = args.get(key)
    if val is None:
        return default
    if isinstance(val, bool) or not isinstance(val, (int, float)):
        raise ValueError(f"Parameter {key!r} must be a number")
    return float(val)


def _opt_bool(args: dict[str, Any], key: str, default: bool) -> bool:
    val = args.get(key)
    if val is None:
        return default
    if not isinstance(val, bool):
        raise ValueError(f"Parameter {key!r} must be a boolean")
    return val


class MCPServer:
    """Pure-stdlib JSON-RPC 2.0 MCP server for Antigravity AGI."""

    def __init__(self, store: CognitiveStore | None = None) -> None:
        self.store = store if store is not None else CognitiveStore()
        self.memory = MemoryEngine(self.store)
        self.graph = KnowledgeGraph(self.store)
        self.goals = GoalEngine(self.store)
        self.blackboard = BlackboardEngine(self.store)
        self.evolution = SkillEvolutionEngine(self.store)
        self._tools_schema = _tool_definitions()
        self._resources_schema = _resource_definitions()
        self._tool_handlers: dict[str, Callable[[dict[str, Any]], Any]] = {
            "memory_store": self._tool_memory_store,
            "memory_recall": self._tool_memory_recall,
            "memory_consolidate": self._tool_memory_consolidate,
            "memory_forget": self._tool_memory_forget,
            "graph_upsert_node": self._tool_graph_upsert_node,
            "graph_upsert_edge": self._tool_graph_upsert_edge,
            "graph_query": self._tool_graph_query,
            "graph_contradictions": self._tool_graph_contradictions,
            "goal_create": self._tool_goal_create,
            "goal_update": self._tool_goal_update,
            "goal_tree": self._tool_goal_tree,
            "hypothesis_record": self._tool_hypothesis_record,
            "hypothesis_evaluate": self._tool_hypothesis_evaluate,
            "blackboard_post": self._tool_blackboard_post,
            "blackboard_read": self._tool_blackboard_read,
            "blackboard_resolve": self._tool_blackboard_resolve,
            "skill_propose": self._tool_skill_propose,
            "skill_validate": self._tool_skill_validate,
            "skill_promote": self._tool_skill_promote,
            "skill_rollback": self._tool_skill_rollback,
            "skill_telemetry": self._tool_skill_telemetry,
            "cognitive_status": self._tool_cognitive_status,
            "external_reason": self._tool_external_reason,
        }

    # ------------------------------------------------------------------
    # Tool implementations (23 tools)
    # ------------------------------------------------------------------
    def _tool_memory_store(self, args: dict[str, Any]) -> Any:
        tier = _require_str(args, "tier")
        title = _require_str(args, "title")
        content = _require_str(args, "content")
        workspace = _opt_str(args, "workspace", "global") or "global"
        tags = args.get("tags")
        if tags is not None and not isinstance(tags, list):
            raise ValueError("Parameter 'tags' must be an array of strings")
        importance = _opt_float(args, "importance", 0.5)
        confidence = _opt_float(args, "confidence", 0.8)
        source = _opt_str(args, "source", "agent") or "agent"
        return self.memory.store_memory(
            tier,
            title,
            content,
            workspace=workspace,
            tags=tags,
            importance=0.5 if importance is None else importance,
            confidence=0.8 if confidence is None else confidence,
            source=source,
        )

    def _tool_memory_recall(self, args: dict[str, Any]) -> Any:
        query = _require_str(args, "query")
        workspace = _opt_str(args, "workspace")
        tiers = args.get("tiers")
        if tiers is not None and not isinstance(tiers, list):
            raise ValueError("Parameter 'tiers' must be an array of strings")
        limit = _opt_int(args, "limit", 8)
        include_global = _opt_bool(args, "include_global", True)
        expand_graph = _opt_bool(args, "expand_graph", True)
        return self.memory.recall(
            query,
            workspace=workspace,
            tiers=tiers,
            limit=8 if limit is None else limit,
            include_global=include_global,
            expand_graph=expand_graph,
        )

    def _tool_memory_consolidate(self, args: dict[str, Any]) -> Any:
        workspace = _opt_str(args, "workspace")
        working_ttl_hours = _opt_float(args, "working_ttl_hours", 24.0)
        return self.memory.consolidate(
            workspace=workspace,
            working_ttl_hours=24.0 if working_ttl_hours is None else working_ttl_hours,
        )

    def _tool_memory_forget(self, args: dict[str, Any]) -> Any:
        memory_id = _require_str(args, "memory_id")
        hard_delete = _opt_bool(args, "hard_delete", False)
        superseded_by = _opt_str(args, "superseded_by")
        return self.memory.forget(
            memory_id,
            hard_delete=hard_delete,
            superseded_by=superseded_by,
        )

    def _tool_graph_upsert_node(self, args: dict[str, Any]) -> Any:
        kind = _require_str(args, "kind")
        name = _require_str(args, "name")
        workspace = _opt_str(args, "workspace", "global") or "global"
        attributes = args.get("attributes")
        if attributes is not None and not isinstance(attributes, dict):
            raise ValueError("Parameter 'attributes' must be a JSON object")
        confidence = _opt_float(args, "confidence", 0.8)
        return self.graph.upsert_node(
            kind,
            name,
            workspace=workspace,
            attributes=attributes,
            confidence=0.8 if confidence is None else confidence,
        )

    def _tool_graph_upsert_edge(self, args: dict[str, Any]) -> Any:
        src_name = _require_str(args, "src_name")
        src_kind = _require_str(args, "src_kind")
        relation = _require_str(args, "relation")
        dst_name = _require_str(args, "dst_name")
        dst_kind = _require_str(args, "dst_kind")
        workspace = _opt_str(args, "workspace", "global") or "global"
        weight = _opt_float(args, "weight", 1.0)
        evidence = _opt_str(args, "evidence", "") or ""
        return self.graph.upsert_edge(
            src_name,
            src_kind,
            relation,
            dst_name,
            dst_kind,
            workspace=workspace,
            weight=1.0 if weight is None else weight,
            evidence=evidence,
        )

    def _tool_graph_query(self, args: dict[str, Any]) -> Any:
        entity_name = _require_str(args, "entity_name")
        workspace = _opt_str(args, "workspace")
        max_hops = _opt_int(args, "max_hops", 2)
        relation_filter = args.get("relation_filter")
        if relation_filter is not None and not isinstance(relation_filter, (str, list)):
            raise ValueError("Parameter 'relation_filter' must be a string or list of strings")
        limit = _opt_int(args, "limit", 25)
        return self.graph.query_neighborhood(
            entity_name,
            workspace=workspace,
            max_hops=2 if max_hops is None else max_hops,
            relation_filter=relation_filter,
            limit=25 if limit is None else limit,
        )

    def _tool_graph_contradictions(self, args: dict[str, Any]) -> Any:
        workspace = _opt_str(args, "workspace")
        return self.graph.find_contradictions(workspace=workspace)

    def _tool_goal_create(self, args: dict[str, Any]) -> Any:
        title = _require_str(args, "title")
        description = _opt_str(args, "description", "") or ""
        acceptance_criteria = args.get("acceptance_criteria")
        verification_command = _opt_str(args, "verification_command")
        parent_id = _opt_str(args, "parent_id")
        depends_on = args.get("depends_on")
        workspace = _opt_str(args, "workspace", "global") or "global"
        conversation_id = _opt_str(args, "conversation_id")
        priority = _opt_int(args, "priority", 5)
        status = _opt_str(args, "status", "active") or "active"
        return self.goals.create_goal(
            title,
            description=description,
            acceptance_criteria=acceptance_criteria,
            verification_command=verification_command,
            parent_id=parent_id,
            depends_on=depends_on,
            workspace=workspace,
            conversation_id=conversation_id,
            priority=5 if priority is None else priority,
            status=status,
        )

    def _tool_goal_update(self, args: dict[str, Any]) -> Any:
        goal_id = _require_str(args, "goal_id")
        status = _opt_str(args, "status")
        confidence = _opt_float(args, "confidence")
        criteria_updates = args.get("criteria_updates")
        if criteria_updates is not None and not isinstance(criteria_updates, list):
            raise ValueError("Parameter 'criteria_updates' must be a list of objects")
        notes = _opt_str(args, "notes")
        force = _opt_bool(args, "force", False)
        return self.goals.update_goal(
            goal_id,
            status=status,
            confidence=confidence,
            criteria_updates=criteria_updates,
            notes=notes,
            force=force,
        )

    def _tool_goal_tree(self, args: dict[str, Any]) -> Any:
        workspace = _opt_str(args, "workspace")
        conversation_id = _opt_str(args, "conversation_id")
        include_done = _opt_bool(args, "include_done", False)
        return self.goals.get_goal_tree(
            workspace=workspace,
            conversation_id=conversation_id,
            include_done=include_done,
        )

    def _tool_hypothesis_record(self, args: dict[str, Any]) -> Any:
        statement = _require_str(args, "statement")
        goal_id = _opt_str(args, "goal_id")
        workspace = _opt_str(args, "workspace", "global") or "global"
        predictions = args.get("predictions")
        falsification_test = _opt_str(args, "falsification_test", "") or ""
        confidence = _opt_float(args, "confidence", 0.5)
        return self.goals.record_hypothesis(
            statement,
            goal_id=goal_id,
            workspace=workspace,
            predictions=predictions,
            falsification_test=falsification_test,
            confidence=0.5 if confidence is None else confidence,
        )

    def _tool_hypothesis_evaluate(self, args: dict[str, Any]) -> Any:
        hypothesis_id = _require_str(args, "hypothesis_id")
        evidence = _require_str(args, "evidence")
        supports = _require_bool(args, "supports")
        confidence_delta = _opt_float(args, "confidence_delta", 0.2)
        return self.goals.evaluate_hypothesis(
            hypothesis_id,
            evidence=evidence,
            supports=supports,
            confidence_delta=0.2 if confidence_delta is None else confidence_delta,
        )

    def _tool_blackboard_post(self, args: dict[str, Any]) -> Any:
        topic = _require_str(args, "topic")
        author = _require_str(args, "author")
        entry_type = _require_str(args, "entry_type")
        content = _require_str(args, "content")
        workspace = _opt_str(args, "workspace", "global") or "global"
        parent_id = _opt_str(args, "parent_id")
        metadata = args.get("metadata")
        if metadata is not None and not isinstance(metadata, dict):
            raise ValueError("Parameter 'metadata' must be a JSON object")
        return self.blackboard.post(
            topic,
            author,
            entry_type,
            content,
            workspace=workspace,
            parent_id=parent_id,
            metadata=metadata,
        )

    def _tool_blackboard_read(self, args: dict[str, Any]) -> Any:
        topic = _opt_str(args, "topic")
        workspace = _opt_str(args, "workspace")
        status = _opt_str(args, "status")
        limit = _opt_int(args, "limit", 30)
        return self.blackboard.read(
            topic=topic,
            workspace=workspace,
            status=status,
            limit=30 if limit is None else limit,
        )

    def _tool_blackboard_resolve(self, args: dict[str, Any]) -> Any:
        topic = _require_str(args, "topic")
        decision_summary = _require_str(args, "decision_summary")
        author = _opt_str(args, "author", "coordinator") or "coordinator"
        workspace = _opt_str(args, "workspace", "global") or "global"
        mirror_to_memory = _opt_bool(args, "mirror_to_memory", True)
        return self.blackboard.resolve(
            topic,
            decision_summary,
            author=author,
            workspace=workspace,
            mirror_to_memory=mirror_to_memory,
        )

    def _tool_skill_propose(self, args: dict[str, Any]) -> Any:
        name = _require_str(args, "name")
        description = _require_str(args, "description")
        content = _require_str(args, "content")
        source_episodes = args.get("source_episodes")
        if source_episodes is not None and not isinstance(source_episodes, list):
            raise ValueError("Parameter 'source_episodes' must be an array of strings")
        return self.evolution.propose(
            name,
            description,
            content,
            source_episodes=source_episodes,
        )

    def _tool_skill_validate(self, args: dict[str, Any]) -> Any:
        name = _require_str(args, "name")
        content = _require_str(args, "content")
        return self.evolution.validate_skill_spec(name, content)

    def _tool_skill_promote(self, args: dict[str, Any]) -> Any:
        name = _require_str(args, "name")
        version = _opt_int(args, "version")
        target_skills_dir = _opt_str(args, "target_skills_dir")
        return self.evolution.promote(
            name,
            version=version,
            target_skills_dir=target_skills_dir,
        )

    def _tool_skill_rollback(self, args: dict[str, Any]) -> Any:
        name = _require_str(args, "name")
        target_version = _opt_int(args, "target_version")
        target_skills_dir = _opt_str(args, "target_skills_dir")
        return self.evolution.rollback(
            name,
            target_version=target_version,
            target_skills_dir=target_skills_dir,
        )

    def _tool_skill_telemetry(self, args: dict[str, Any]) -> Any:
        name = _require_str(args, "name")
        success = _require_bool(args, "success")
        notes = _opt_str(args, "notes", "") or ""
        return self.evolution.record_telemetry(name, success=success, notes=notes)

    def _build_status(self, workspace: str | None = None) -> dict[str, Any]:
        ws = workspace.strip() if isinstance(workspace, str) and workspace.strip() else None
        mem_stats = self.memory.stats(workspace=ws)
        graph_summary = self.graph.summary(workspace=ws)
        contradictions = self.graph.find_contradictions(workspace=ws)
        goal_tree = self.goals.get_goal_tree(workspace=ws, include_done=False)
        active_goals_count = _count_tree_nodes(goal_tree)
        hyps = self.goals.list_hypotheses(workspace=ws)
        hyp_counts = {"open": 0, "supported": 0, "refuted": 0}
        for h in hyps:
            st = h.get("status", "open")
            if st in hyp_counts:
                hyp_counts[st] += 1

        conn = self.store.connect()
        try:
            if ws:
                row = conn.execute(
                    "SELECT COUNT(*) AS cnt FROM blackboard_entries WHERE status = 'open' AND workspace = ?",
                    (ws,),
                ).fetchone()
            else:
                row = conn.execute(
                    "SELECT COUNT(*) AS cnt FROM blackboard_entries WHERE status = 'open'"
                ).fetchone()
            open_bb_count = int(row["cnt"]) if row is not None else 0
        finally:
            conn.close()

        all_skills = self.evolution.list_skills()
        skill_by_status = {
            "draft": 0,
            "staged": 0,
            "promoted": 0,
            "rolled_back": 0,
            "rejected": 0,
        }
        promoted_names: list[str] = []
        needs_attention_names: list[str] = []
        for sk in all_skills:
            st = sk.get("status", "")
            if st in skill_by_status:
                skill_by_status[st] += 1
            if st == "promoted":
                promoted_names.append(sk["name"])
            if sk.get("needs_attention"):
                needs_attention_names.append(f"{sk['name']}@v{sk['version']}")

        return {
            "server": {"name": SERVER_NAME, "version": SERVER_VERSION},
            "workspace": ws or "all",
            "data_dir": str(self.store.data_dir),
            "db_path": str(self.store.db_path),
            "memory": mem_stats,
            "graph": graph_summary,
            "contradictions_count": len(contradictions),
            "active_goals_count": active_goals_count,
            "hypotheses": {
                "total": len(hyps),
                **hyp_counts,
            },
            "open_blackboard_count": open_bb_count,
            "evolved_skills": {
                "total_versions": len(all_skills),
                "by_status": skill_by_status,
                "promoted_names": sorted(set(promoted_names)),
                "needs_attention": needs_attention_names,
            },
            "adapters": {
                "gemini_available": bool(os.environ.get("GEMINI_API_KEY", "").strip()),
                "nvidia_available": bool(os.environ.get("NVIDIA_API_KEY", "").strip()),
            },
        }

    def _tool_cognitive_status(self, args: dict[str, Any]) -> Any:
        workspace = _opt_str(args, "workspace")
        return self._build_status(workspace=workspace)

    def _tool_external_reason(self, args: dict[str, Any]) -> Any:
        prompt = _require_str(args, "prompt")
        system = _opt_str(args, "system", "") or ""
        provider = _opt_str(args, "provider", "auto") or "auto"
        model = _opt_str(args, "model")
        timeout_sec = _opt_int(args, "timeout_sec", 30)
        return optional_external_reason(
            prompt,
            system=system,
            provider=provider,
            model=model,
            timeout_sec=30 if timeout_sec is None else timeout_sec,
        )

    # ------------------------------------------------------------------
    # Resource readers (4 resources)
    # ------------------------------------------------------------------
    def _read_resource(self, uri: str) -> Any:
        if uri == "agi://status":
            return self._build_status()
        if uri == "agi://goals/active":
            tree = self.goals.get_goal_tree(include_done=False)
            return {
                "active_count": _count_tree_nodes(tree),
                "goals": tree,
            }
        if uri == "agi://memory/recent":
            recent = self.memory.recent(limit=20)
            return {
                "count": len(recent),
                "memories": recent,
            }
        if uri == "agi://graph/summary":
            summary = self.graph.summary()
            contradictions = self.graph.find_contradictions()
            return {
                **summary,
                "contradictions_count": len(contradictions),
                "contradictions": contradictions,
            }
        raise KeyError(f"Unknown resource URI: {uri}")

    # ------------------------------------------------------------------
    # JSON-RPC 2.0 request router
    # ------------------------------------------------------------------
    def handle_message(self, message: Any) -> dict[str, Any] | None:
        """Process a single decoded JSON-RPC 2.0 message and return a response or None."""
        if not isinstance(message, dict):
            return _jsonrpc_error(None, -32600, "Invalid Request: expected JSON object")

        has_id = "id" in message
        req_id = message.get("id")
        method = message.get("method")
        params = message.get("params")

        if not isinstance(method, str) or not method:
            if not has_id:
                return None
            return _jsonrpc_error(req_id, -32600, "Invalid Request: missing method")

        # Notifications MUST NOT produce a response.
        if not has_id:
            return None

        if params is None:
            params = {}
        elif not isinstance(params, dict):
            return _jsonrpc_error(req_id, -32602, "Invalid params: expected JSON object")

        if method == "initialize":
            client_proto = params.get("protocolVersion")
            negotiated = (
                client_proto
                if isinstance(client_proto, str) and client_proto.strip()
                else DEFAULT_PROTOCOL_VERSION
            )
            return _jsonrpc_result(
                req_id,
                {
                    "protocolVersion": negotiated,
                    "capabilities": {
                        "tools": {},
                        "resources": {},
                    },
                    "serverInfo": {
                        "name": SERVER_NAME,
                        "version": SERVER_VERSION,
                    },
                },
            )

        if method == "ping":
            return _jsonrpc_result(req_id, {})

        if method == "tools/list":
            return _jsonrpc_result(req_id, {"tools": self._tools_schema})

        if method == "tools/call":
            tool_name = params.get("name")
            arguments = params.get("arguments", {})
            if not isinstance(tool_name, str) or not tool_name.strip():
                return _jsonrpc_error(req_id, -32602, "Invalid params: 'name' must be a non-empty string")
            if arguments is None:
                arguments = {}
            if not isinstance(arguments, dict):
                return _jsonrpc_error(req_id, -32602, "Invalid params: 'arguments' must be an object")

            handler = self._tool_handlers.get(tool_name)
            if handler is None:
                return _jsonrpc_error(req_id, -32601, f"Unknown tool: {tool_name}")

            try:
                result = handler(arguments)
                return _jsonrpc_result(
                    req_id,
                    {
                        "content": [
                            {
                                "type": "text",
                                "text": json.dumps(result, indent=2, ensure_ascii=False),
                            }
                        ],
                        "isError": False,
                    },
                )
            except Exception as exc:  # noqa: BLE001
                return _jsonrpc_result(
                    req_id,
                    {
                        "content": [
                            {
                                "type": "text",
                                "text": json.dumps(
                                    {"error": f"{type(exc).__name__}: {exc}"},
                                    indent=2,
                                    ensure_ascii=False,
                                ),
                            }
                        ],
                        "isError": True,
                    },
                )

        if method == "resources/list":
            return _jsonrpc_result(req_id, {"resources": self._resources_schema})

        if method == "resources/read":
            uri = params.get("uri")
            if not isinstance(uri, str) or not uri.strip():
                return _jsonrpc_error(req_id, -32602, "Invalid params: 'uri' must be a non-empty string")
            try:
                data = self._read_resource(uri)
            except KeyError as exc:
                return _jsonrpc_error(req_id, -32602, str(exc))
            except Exception as exc:  # noqa: BLE001
                return _jsonrpc_error(req_id, -32603, f"Resource read failed: {exc}")
            return _jsonrpc_result(
                req_id,
                {
                    "contents": [
                        {
                            "uri": uri,
                            "mimeType": "application/json",
                            "text": json.dumps(data, indent=2, ensure_ascii=False),
                        }
                    ]
                },
            )

        return _jsonrpc_error(req_id, -32601, f"Method not found: {method}")

    # ------------------------------------------------------------------
    # Stdio transport loop (dual framing: newline-delimited + Content-Length)
    # ------------------------------------------------------------------
    def serve_stdio(
        self,
        stdin: BinaryIO | None = None,
        stdout: BinaryIO | None = None,
    ) -> None:
        in_stream = stdin if stdin is not None else sys.stdin.buffer
        out_stream = stdout if stdout is not None else sys.stdout.buffer
        last_framing = "jsonl"

        while True:
            read_result = _read_framed_message(in_stream)
            if read_result is None:
                break

            framing, raw_payload, read_error = read_result
            if framing is not None:
                last_framing = framing

            if read_error is not None:
                _write_framed_message(
                    out_stream,
                    _jsonrpc_error(None, -32700, f"Parse error: {read_error}"),
                    last_framing,
                )
                continue

            try:
                decoded = json.loads(raw_payload.decode("utf-8"))
            except (UnicodeDecodeError, json.JSONDecodeError) as exc:
                _write_framed_message(
                    out_stream,
                    _jsonrpc_error(None, -32700, f"Parse error: {exc}"),
                    last_framing,
                )
                continue

            response = self.handle_message(decoded)
            if response is not None:
                _write_framed_message(out_stream, response, last_framing)


def _jsonrpc_result(req_id: Any, result: Any) -> dict[str, Any]:
    return {"jsonrpc": "2.0", "id": req_id, "result": result}


def _jsonrpc_error(req_id: Any, code: int, message: str) -> dict[str, Any]:
    return {"jsonrpc": "2.0", "id": req_id, "error": {"code": code, "message": message}}


def _read_exact(stream: BinaryIO, length: int) -> bytes | None:
    chunks: list[bytes] = []
    remaining = length
    while remaining > 0:
        chunk = stream.read(remaining)
        if not chunk:
            return None
        chunks.append(chunk)
        remaining -= len(chunk)
    return b"".join(chunks)


def _read_framed_message(
    stream: BinaryIO,
) -> tuple[str | None, bytes, str | None] | None:
    """Read one JSON-RPC message in either jsonl or Content-Length framing.

    Returns ``None`` on EOF, or ``(framing, payload_bytes, error_message)``.
    """
    while True:
        line = stream.readline()
        if not line:
            return None
        if line.strip():
            break

    stripped = line.lstrip()
    if stripped.startswith(b"{") or stripped.startswith(b"["):
        return ("jsonl", stripped.rstrip(b"\r\n"), None)

    # Otherwise parse LSP-style headers (e.g. Content-Length: N\r\n\r\n)
    headers: dict[str, str] = {}
    current_line: bytes | None = line
    while current_line is not None:
        if current_line in (b"\r\n", b"\n") or not current_line.strip():
            break
        if b":" not in current_line:
            return (None, b"", f"Malformed frame header: {current_line!r}")
        key_b, val_b = current_line.split(b":", 1)
        headers[key_b.decode("ascii", errors="replace").strip().lower()] = (
            val_b.decode("ascii", errors="replace").strip()
        )
        current_line = stream.readline()
        if not current_line:
            return None

    cl_raw = headers.get("content-length")
    if cl_raw is None:
        return ("content-length", b"", "Missing Content-Length header")
    try:
        content_length = int(cl_raw)
    except ValueError:
        return ("content-length", b"", f"Invalid Content-Length value: {cl_raw!r}")
    if content_length < 0:
        return ("content-length", b"", f"Negative Content-Length: {content_length}")

    payload = _read_exact(stream, content_length)
    if payload is None:
        return None
    return ("content-length", payload, None)


def _write_framed_message(stream: BinaryIO, payload: dict[str, Any], framing: str) -> None:
    body = json.dumps(payload, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    if framing == "content-length":
        header = f"Content-Length: {len(body)}\r\n\r\n".encode("ascii")
        stream.write(header)
        stream.write(body)
    else:
        stream.write(body)
        stream.write(b"\n")
    stream.flush()


def main() -> int:
    server = MCPServer()
    try:
        server.serve_stdio()
    except KeyboardInterrupt:
        return 0
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
