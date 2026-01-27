#!/usr/bin/env python3
"""Proper MCP Server implementation for PDB Gateway."""

import asyncio
import json
import sys
import os
from typing import Any, Dict, List, Optional, Sequence

# Add src to path
sys.path.insert(0, os.path.join(os.path.dirname(__file__), 'src'))

# Debug diagnostics - output to stderr so they appear in Claude Code logs
print(f"[PDB-MCP] Python executable: {sys.executable}", file=sys.stderr)
print(f"[PDB-MCP] Python version: {sys.version}", file=sys.stderr)
print(f"[PDB-MCP] Working directory: {os.getcwd()}", file=sys.stderr)

# Test critical imports that might fail in different environments
_CRITICAL_IMPORTS = ['pytz', 'numpy', 'pandas', 'pandas_market_calendars']
for _pkg in _CRITICAL_IMPORTS:
    try:
        __import__(_pkg)
        print(f"[PDB-MCP] {_pkg}: OK", file=sys.stderr)
    except ImportError as e:
        print(f"[PDB-MCP] {_pkg}: FAILED - {e}", file=sys.stderr)
del _CRITICAL_IMPORTS, _pkg

from src.pdb_gateway.core.session_manager import SessionManager
from src.pdb_gateway.schemas.simple_schemas import StepType

# Try importing MCP - fall back to basic implementation if not available
try:
    from mcp.server import Server
    from mcp.server.models import InitializationOptions
    from mcp.server.stdio import stdio_server
    from mcp.types import (
        CallToolRequest,
        CallToolResult,
        ListToolsRequest,
        ListToolsResult,
        Tool,
        TextContent,
        ServerCapabilities,
        ToolsCapability,
    )
    MCP_AVAILABLE = True
except ImportError:
    print("[WARN] MCP library not available. Run: pip install mcp")
    MCP_AVAILABLE = False


class PdbMCPServer:
    """PDB debugging MCP server."""
    
    def __init__(self):
        self.session_manager = SessionManager()
        if MCP_AVAILABLE:
            self.server = Server("pdb-gateway")
            self._setup_handlers()
    
    def _setup_handlers(self):
        """Set up MCP request handlers."""
        
        @self.server.list_tools()
        async def handle_list_tools() -> list[Tool]:
            """List available debugging tools."""
            return [
                Tool(
                    name="pdb_start_session",
                    description="Start a new Python debugging session",
                    inputSchema={
                        "type": "object",
                        "properties": {
                            "target_file": {
                                "type": "string",
                                "description": "Python file to debug (or module path if module=true)"
                            },
                            "args": {
                                "type": "array",
                                "items": {"type": "string"},
                                "description": "Command line arguments"
                            },
                            "working_directory": {
                                "type": "string",
                                "description": "Working directory"
                            },
                            "python_path": {
                                "type": "array",
                                "items": {"type": "string"},
                                "description": "Directories to add to PYTHONPATH/sys.path"
                            },
                            "module": {
                                "type": "boolean",
                                "description": "If true, treat target_file as a module path (like python -m)"
                            }
                        },
                        "required": ["target_file"]
                    }
                ),
                Tool(
                    name="pdb_set_breakpoint",
                    description="Set or remove a breakpoint",
                    inputSchema={
                        "type": "object",
                        "properties": {
                            "session_id": {"type": "string"},
                            "filename": {"type": "string"},
                            "line_number": {"type": "integer"},
                            "condition": {"type": "string"},
                            "remove": {"type": "boolean"}
                        },
                        "required": ["session_id", "filename", "line_number"]
                    }
                ),
                Tool(
                    name="pdb_step",
                    description="Step through code execution",
                    inputSchema={
                        "type": "object",
                        "properties": {
                            "session_id": {"type": "string"},
                            "step_type": {
                                "type": "string",
                                "enum": ["next", "step", "continue", "until", "return"]
                            },
                            "count": {"type": "integer"}
                        },
                        "required": ["session_id", "step_type"]
                    }
                ),
                Tool(
                    name="pdb_inspect",
                    description="Inspect variables or expressions",
                    inputSchema={
                        "type": "object",
                        "properties": {
                            "session_id": {"type": "string"},
                            "expression": {"type": "string"}
                        },
                        "required": ["session_id", "expression"]
                    }
                ),
                Tool(
                    name="pdb_execute",
                    description="Execute arbitrary PDB command",
                    inputSchema={
                        "type": "object",
                        "properties": {
                            "session_id": {"type": "string"},
                            "command": {"type": "string"}
                        },
                        "required": ["session_id", "command"]
                    }
                ),
                Tool(
                    name="pdb_list_sessions",
                    description="List all active debugging sessions",
                    inputSchema={"type": "object", "properties": {}}
                ),
                Tool(
                    name="pdb_terminate_session",
                    description="Terminate a debugging session",
                    inputSchema={
                        "type": "object",
                        "properties": {
                            "session_id": {"type": "string"}
                        },
                        "required": ["session_id"]
                    }
                ),
                Tool(
                    name="pdb_watch",
                    description="Manage watch expressions to track variables step-by-step. Actions: add (add expression to watchlist), remove (remove expression), list (show all watches), clear (remove all watches), values (get current values of all watched expressions). Watch values are also automatically included in pdb_step output.",
                    inputSchema={
                        "type": "object",
                        "properties": {
                            "session_id": {"type": "string"},
                            "action": {
                                "type": "string",
                                "enum": ["add", "remove", "list", "clear", "values"],
                                "description": "Action to perform: add/remove expression, list all watches, clear all, or get current values"
                            },
                            "expression": {
                                "type": "string",
                                "description": "Expression to watch (required for add/remove actions)"
                            }
                        },
                        "required": ["session_id", "action"]
                    }
                )
            ]
        
        @self.server.call_tool()
        async def handle_call_tool(name: str, arguments: dict) -> list[TextContent]:
            """Handle tool execution."""
            try:
                result = await self._execute_tool(name, arguments)
                return [
                    TextContent(
                        type="text",
                        text=json.dumps(result, indent=2)
                    )
                ]
            except Exception as e:
                error_result = {
                    "success": False,
                    "error": str(e),
                    "tool": name,
                    "arguments": arguments
                }
                return [
                    TextContent(
                        type="text", 
                        text=json.dumps(error_result, indent=2)
                    )
                ]
    
    async def _execute_tool(self, name: str, arguments: dict) -> dict:
        """Execute a debugging tool."""
        if name == "pdb_start_session":
            return await self._start_session(arguments)
        elif name == "pdb_set_breakpoint":
            return await self._set_breakpoint(arguments)
        elif name == "pdb_step":
            return await self._step(arguments)
        elif name == "pdb_inspect":
            return await self._inspect(arguments)
        elif name == "pdb_execute":
            return await self._execute_command(arguments)
        elif name == "pdb_list_sessions":
            return await self._list_sessions()
        elif name == "pdb_terminate_session":
            return await self._terminate_session(arguments)
        elif name == "pdb_watch":
            return await self._watch(arguments)
        else:
            raise ValueError(f"Unknown tool: {name}")
    
    async def _start_session(self, args: dict) -> dict:
        """Start debugging session."""
        # Build environment with PYTHONPATH if provided
        environment = {}
        python_path = args.get("python_path", [])
        if python_path:
            existing_path = os.environ.get("PYTHONPATH", "")
            new_path = os.pathsep.join(python_path)
            if existing_path:
                new_path = new_path + os.pathsep + existing_path
            environment["PYTHONPATH"] = new_path

        result = self.session_manager.create_session(
            target_file=args["target_file"],
            args=args.get("args"),
            working_directory=args.get("working_directory", os.getcwd()),
            environment=environment,
            python_path=python_path,
            module=args.get("module", False)
        )

        session = self.session_manager.get_session(result["session_id"])
        debug_result = session.start_debugging()

        return {
            "success": True,
            "session_id": result["session_id"],
            "status": session.status.value,
            "message": debug_result["message"],
            "target_file": args["target_file"]
        }
    
    async def _set_breakpoint(self, args: dict) -> dict:
        """Set breakpoint."""
        session = self.session_manager.get_session(args["session_id"])
        if not session:
            return {"success": False, "error": "Session not found"}
        
        result = session.set_breakpoint(
            filename=args["filename"],
            line_number=args["line_number"],
            condition=args.get("condition"),
            remove=args.get("remove", False)
        )
        
        return {
            "success": result["success"],
            "message": result["message"],
            "breakpoint_id": result.get("breakpoint_id")
        }
    
    async def _step(self, args: dict) -> dict:
        """Step through code."""
        session = self.session_manager.get_session(args["session_id"])
        if not session:
            return {"success": False, "error": "Session not found"}

        step_type = StepType(args["step_type"])
        result = session.step(step_type, args.get("count", 1))

        response = {
            "success": result["success"],
            "current_file": result.get("current_file"),
            "current_line": result.get("current_line"),
            "status": result.get("status"),
            "output": result.get("output")
        }

        # Include watch values if present
        if "watch_values" in result:
            response["watch_values"] = result["watch_values"]

        # Include debug info if present
        for key in result:
            if key.startswith("_debug"):
                response[key] = result[key]

        return response
    
    async def _inspect(self, args: dict) -> dict:
        """Inspect variable."""
        session = self.session_manager.get_session(args["session_id"])
        if not session:
            return {"success": False, "error": "Session not found"}
        
        result = session.inspect(args["expression"])
        
        return {
            "success": result["success"],
            "expression": result["expression"],
            "value": result["value"],
            "type_name": result["type_name"]
        }
    
    async def _execute_command(self, args: dict) -> dict:
        """Execute PDB command."""
        session = self.session_manager.get_session(args["session_id"])
        if not session:
            return {"success": False, "error": "Session not found"}
        
        result = session.execute_command(args["command"])
        
        return {
            "success": result["success"],
            "command": result["command"],
            "output": result["output"]
        }
    
    async def _list_sessions(self) -> dict:
        """List sessions."""
        sessions = self.session_manager.list_sessions()
        return {
            "success": True,
            "sessions": sessions,
            "count": len(sessions)
        }
    
    async def _terminate_session(self, args: dict) -> dict:
        """Terminate session."""
        result = self.session_manager.terminate_session(args["session_id"])
        return {
            "success": result["success"],
            "message": result["message"]
        }

    async def _watch(self, args: dict) -> dict:
        """Manage watch expressions."""
        session = self.session_manager.get_session(args["session_id"])
        if not session:
            return {"success": False, "error": "Session not found"}

        action = args["action"]
        expression = args.get("expression")

        if action == "add":
            if not expression:
                return {"success": False, "error": "Expression required for add action"}
            result = session.add_watch(expression)
            return {
                "success": result["success"],
                "message": result["message"],
                "watch_id": result.get("watch_id"),
                "action": result.get("action")
            }

        elif action == "remove":
            if not expression:
                return {"success": False, "error": "Expression required for remove action"}
            result = session.remove_watch(expression)
            return {
                "success": result["success"],
                "message": result["message"],
                "watch_id": result.get("watch_id"),
                "action": result.get("action")
            }

        elif action == "list":
            result = session.list_watches()
            return {
                "success": result["success"],
                "watches": result.get("watches", []),
                "count": result.get("count", 0)
            }

        elif action == "clear":
            result = session.clear_watches()
            return {
                "success": result["success"],
                "message": result["message"],
                "cleared_count": result.get("cleared_count", 0)
            }

        elif action == "values":
            result = session.get_watch_values()
            return {
                "success": result["success"],
                "values": result.get("values", {}),
                "count": result.get("count", 0)
            }

        else:
            return {"success": False, "error": f"Unknown action: {action}"}
    
    async def run(self):
        """Run the MCP server."""
        if not MCP_AVAILABLE:
            print("[ERROR] MCP library not available")
            return
        
        async with stdio_server() as (read_stream, write_stream):
            await self.server.run(
                read_stream,
                write_stream,
                InitializationOptions(
                    server_name="pdb-gateway",
                    server_version="1.0.0",
                    capabilities=ServerCapabilities(
                        tools=ToolsCapability()
                    )
                )
            )


# Fallback for systems without MCP
class SimpleMCPServer:
    """Simple fallback server."""
    
    def __init__(self):
        self.session_manager = SessionManager()
    
    async def run(self):
        """Run simple server."""
        print("[PDB] PDB Gateway (Fallback Mode)")
        print("[INFO] Available in this session:")
        print("   - Session management")
        print("   - Breakpoint setting")
        print("   - Code stepping")
        print("   - Variable inspection")
        print("\n[READY] MCP server functionality ready!")
        print("[TIP] Install MCP library for full integration: pip install mcp")

        # Keep alive
        try:
            while True:
                await asyncio.sleep(1)
        except KeyboardInterrupt:
            print("\n[STOP] Server stopped")


async def main():
    """Main entry point."""
    if MCP_AVAILABLE:
        print("[START] Starting PDB MCP Server...")
        server = PdbMCPServer()
        await server.run()
    else:
        print("[WARN] MCP not available, starting fallback server...")
        server = SimpleMCPServer()
        await server.run()


if __name__ == "__main__":
    asyncio.run(main())