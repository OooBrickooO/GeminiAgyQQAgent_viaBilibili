"""Construct an MCP server with the installed Python SDK."""
from importlib import import_module
from importlib.util import find_spec


def create_mcp_server(name: str):
    if find_spec("mcp.server.mcpserver") is not None:
        return import_module("mcp.server.mcpserver").MCPServer(name)
    from mcp.server.fastmcp import FastMCP
    return FastMCP(name)
