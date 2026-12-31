"""Pure-stdlib Stdio JSON-RPC 2.0 MCP server package for Antigravity AGI."""

from .mcp_server import EXPECTED_RESOURCES, EXPECTED_TOOLS, MCPServer

__all__ = [
    "EXPECTED_RESOURCES",
    "EXPECTED_TOOLS",
    "MCPServer",
]
