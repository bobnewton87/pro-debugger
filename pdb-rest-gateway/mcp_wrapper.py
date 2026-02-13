#!/usr/bin/env python3
"""Stable MCP Wrapper with Hot Module Reloading.

This is the ONLY file configured as the MCP entry point. It NEVER changes.
All debugging logic is in pdb_handler.py which gets hot-reloaded.

Architecture:
- mcp_wrapper.py: Stable entry point, owns MCP stdio connection (THIS FILE)
- pdb_handler.py: All debugging logic, hot-reloaded on changes
- src/pdb_gateway/: Core debugging modules, hot-reloaded on changes

On file change:
1. Wrapper detects change via watchdog
2. Reloads pdb_handler module and src/ modules
3. Recreates handler instance with new code
4. MCP connection stays alive - no restart needed

Usage in .claude.json:
{
  "pdb-debugger": {
    "command": "C:\\WarpDriveWealth\\venv\\Scripts\\python.exe",
    "args": ["C:\\Users\\rober\\.claude\\servers\\pdb-debugger\\pdb-rest-gateway\\mcp_wrapper.py"]
  }
}
"""

import asyncio
import importlib
import os
import sys
import threading
import time
from pathlib import Path
from typing import Any, Dict, List, Optional

# Setup paths
SCRIPT_DIR = Path(__file__).parent
sys.path.insert(0, str(SCRIPT_DIR / 'src'))
sys.path.insert(0, str(SCRIPT_DIR))

print("[WRAPPER] PDB Debugger MCP - Stable Entry Point", file=sys.stderr)
print(f"[WRAPPER] Dir: {SCRIPT_DIR}", file=sys.stderr)

# Import MCP
try:
    from mcp.server import Server
    from mcp.server.models import InitializationOptions
    from mcp.server.stdio import stdio_server
    from mcp.types import (
        Tool,
        TextContent,
        ServerCapabilities,
        ToolsCapability,
    )
    MCP_AVAILABLE = True
except ImportError:
    print("[WRAPPER] MCP library not found!", file=sys.stderr)
    MCP_AVAILABLE = False
    sys.exit(1)

# Import watchdog
try:
    from watchdog.observers import Observer
    from watchdog.events import FileSystemEventHandler
    WATCHDOG_AVAILABLE = True
except ImportError:
    WATCHDOG_AVAILABLE = False
    print("[WRAPPER] watchdog not installed - no auto-reload", file=sys.stderr)


# ============================================================================
# HOT MODULE RELOADING
# ============================================================================

class HMRHandler(FileSystemEventHandler):
    def __init__(self, callback, debounce_sec=0.5):
        self.callback = callback
        self.debounce_sec = debounce_sec
        self._last = 0.0
        self._lock = threading.Lock()

    def on_modified(self, event):
        if event.is_directory or not event.src_path.endswith('.py'):
            return
        if '__pycache__' in event.src_path:
            return
        now = time.time()
        with self._lock:
            if now - self._last < self.debounce_sec:
                return
            self._last = now
        print(f"[HMR] Changed: {Path(event.src_path).name}", file=sys.stderr)
        threading.Thread(target=self.callback, daemon=True).start()


class HotReloader:
    def __init__(self, base_path: Path):
        self.base_path = base_path
        self.observer: Optional[Observer] = None
        self._callbacks = []
        self._count = 0

    def add_callback(self, cb):
        self._callbacks.append(cb)

    def reload_modules(self):
        self._count += 1
        # Find modules to reload
        to_reload = []
        for name in list(sys.modules.keys()):
            if name.startswith('pdb_gateway') or name.startswith('src.'):
                to_reload.append(name)
            elif name == 'pdb_handler':
                to_reload.append(name)

        if not to_reload:
            return

        print(f"[HMR] Reload #{self._count}", file=sys.stderr)

        # Remove from cache
        for name in to_reload:
            if name in sys.modules:
                del sys.modules[name]

        # Reimport
        try:
            for name in reversed(to_reload):
                try:
                    importlib.import_module(name)
                except ImportError:
                    pass
            print(f"[HMR] OK: {len(to_reload)} modules", file=sys.stderr)
        except Exception as e:
            print(f"[HMR] Error: {e}", file=sys.stderr)

        # Notify callbacks
        for cb in self._callbacks:
            try:
                cb()
            except Exception as e:
                print(f"[HMR] Callback error: {e}", file=sys.stderr)

    def start(self):
        if not WATCHDOG_AVAILABLE:
            return False

        handler = HMRHandler(self.reload_modules)
        self.observer = Observer()

        # Watch src/
        src_dir = self.base_path / "src"
        if src_dir.exists():
            self.observer.schedule(handler, str(src_dir), recursive=True)

        # Watch *.py in base dir (pdb_handler.py, etc)
        self.observer.schedule(handler, str(self.base_path), recursive=False)

        self.observer.start()
        print(f"[HMR] Watching: {self.base_path}", file=sys.stderr)
        return True

    def stop(self):
        if self.observer:
            self.observer.stop()
            self.observer.join(timeout=2)


# ============================================================================
# MCP SERVER (STABLE - NEVER CHANGES)
# ============================================================================

class StableMCPServer:
    """Stable MCP server that delegates to reloadable handler."""

    def __init__(self):
        self.server = Server("pdb-gateway")
        self.handler = None
        self._setup_handlers()
        self._load_handler()

    def _load_handler(self):
        """Load or reload the handler module."""
        try:
            import pdb_handler
            importlib.reload(pdb_handler)
            self.handler = pdb_handler.PdbHandler()
            print("[WRAPPER] Handler loaded", file=sys.stderr)
        except Exception as e:
            print(f"[WRAPPER] Handler load failed: {e}", file=sys.stderr)
            import traceback
            traceback.print_exc(file=sys.stderr)
            self.handler = None

    def on_reload(self):
        """Called by HMR when modules change."""
        print("[WRAPPER] Reloading handler...", file=sys.stderr)
        self._load_handler()

    def _setup_handlers(self):
        """Set up MCP protocol handlers (stable, never changes)."""

        @self.server.list_tools()
        async def handle_list_tools() -> list[Tool]:
            return [
                Tool(
                    name="pdb_start_session",
                    description="Start a new Python debugging session.\n\nArgs:\n    target_file: Python file to debug (or module path if module=true)\n    working_directory: Working directory for the debug session\n    args: Command line arguments for the script\n    python_path: Directories to add to PYTHONPATH\n    module: If true, treat target_file as a module path (like python -m)",
                    inputSchema={
                        "type": "object",
                        "properties": {
                            "target_file": {"type": "string", "description": "Python file to debug (or module path if module=true)"},
                            "working_directory": {"type": "string", "description": "Working directory for the debug session"},
                            "args": {"type": "array", "items": {"type": "string"}, "description": "Command line arguments for the script"},
                            "python_path": {"type": "array", "items": {"type": "string"}, "description": "Directories to add to PYTHONPATH"},
                            "module": {"type": "boolean", "description": "If true, treat target_file as a module path (like python -m)"}
                        },
                        "required": ["target_file"]
                    }
                ),
                Tool(
                    name="pdb_set_breakpoint",
                    description="Set or remove a breakpoint.\n\nArgs:\n    session_id: The debugging session ID\n    filename: Full path to the file\n    line_number: Line number for the breakpoint\n    condition: Optional condition expression\n    remove: If true, remove the breakpoint instead of setting it",
                    inputSchema={
                        "type": "object",
                        "properties": {
                            "session_id": {"type": "string"},
                            "filename": {"type": "string", "description": "Full path to the file"},
                            "line_number": {"type": "integer", "description": "Line number for the breakpoint"},
                            "condition": {"type": "string", "description": "Optional condition expression"},
                            "remove": {"type": "boolean", "description": "If true, remove the breakpoint instead of setting it"}
                        },
                        "required": ["session_id", "filename", "line_number"]
                    }
                ),
                Tool(
                    name="pdb_step",
                    description="Step through code execution. Returns immediately (non-blocking).\n\nArgs:\n    session_id: The debugging session ID\n    step_type: One of: next (step over), step (step into), continue (run to breakpoint), return (run until return)\n    count: Number of steps (default 1)\n    timeout: Optional max seconds per step. If omitted, waits indefinitely.",
                    inputSchema={
                        "type": "object",
                        "properties": {
                            "session_id": {"type": "string"},
                            "step_type": {"type": "string", "enum": ["next", "step", "continue", "return"]},
                            "count": {"type": "integer", "description": "Number of steps (default 1)"},
                            "timeout": {"type": "number", "description": "Optional max seconds per step. If omitted, waits indefinitely."}
                        },
                        "required": ["session_id", "step_type"]
                    }
                ),
                Tool(
                    name="pdb_status",
                    description="Get current debugging status with location and recent output.\n\nArgs:\n    session_id: The debugging session ID",
                    inputSchema={
                        "type": "object",
                        "properties": {"session_id": {"type": "string"}},
                        "required": ["session_id"]
                    }
                ),
                Tool(
                    name="pdb_inspect",
                    description="Inspect a variable or evaluate an expression.\n\nArgs:\n    session_id: The debugging session ID\n    expression: Variable name or expression to evaluate",
                    inputSchema={
                        "type": "object",
                        "properties": {
                            "session_id": {"type": "string"},
                            "expression": {"type": "string", "description": "Variable name or expression to evaluate"}
                        },
                        "required": ["session_id", "expression"]
                    }
                ),
                Tool(
                    name="pdb_execute",
                    description="Execute a debugger command (like pdb commands: list, where, etc).\n\nArgs:\n    session_id: The debugging session ID\n    command: The command to execute (e.g., 'list', 'where', 'p variable')",
                    inputSchema={
                        "type": "object",
                        "properties": {
                            "session_id": {"type": "string"},
                            "command": {"type": "string", "description": "The command to execute (e.g., 'list', 'where', 'p variable')"}
                        },
                        "required": ["session_id", "command"]
                    }
                ),
                Tool(
                    name="pdb_get_output",
                    description="Get recent output from the debugging session.\n\nArgs:\n    session_id: The debugging session ID\n    lines: Number of lines to return (default 30)",
                    inputSchema={
                        "type": "object",
                        "properties": {
                            "session_id": {"type": "string"},
                            "lines": {"type": "integer", "description": "Number of lines to return (default 30)"}
                        },
                        "required": ["session_id"]
                    }
                ),
                Tool(
                    name="pdb_list_sessions",
                    description="List all active debugging sessions.",
                    inputSchema={"type": "object", "properties": {}}
                ),
                Tool(
                    name="pdb_terminate_session",
                    description="Terminate a debugging session.\n\nArgs:\n    session_id: The debugging session ID to terminate",
                    inputSchema={
                        "type": "object",
                        "properties": {"session_id": {"type": "string"}},
                        "required": ["session_id"]
                    }
                ),
                Tool(
                    name="pdb_watch",
                    description="Manage watch expressions to track variables.\n\nArgs:\n    session_id: The debugging session ID\n    action: One of: add, remove, list, clear, values\n    expression: Expression to watch (required for add/remove)",
                    inputSchema={
                        "type": "object",
                        "properties": {
                            "session_id": {"type": "string"},
                            "action": {"type": "string", "enum": ["add", "remove", "list", "clear", "values"]},
                            "expression": {"type": "string", "description": "Expression to watch (required for add/remove)"}
                        },
                        "required": ["session_id", "action"]
                    }
                ),
                Tool(
                    name="pdb_interrupt",
                    description="Interrupt/pause a running debugging session.\n\nArgs:\n    session_id: The debugging session ID",
                    inputSchema={
                        "type": "object",
                        "properties": {"session_id": {"type": "string"}},
                        "required": ["session_id"]
                    }
                ),
                Tool(
                    name="pdb_list_processes",
                    description="List all processes (main + subprocesses) in a debug session. Shows PID, name, status, focused state, and current location for each process.\n\nArgs:\n    session_id: The debugging session ID",
                    inputSchema={
                        "type": "object",
                        "properties": {"session_id": {"type": "string"}},
                        "required": ["session_id"]
                    }
                ),
                Tool(
                    name="pdb_focus_process",
                    description="Switch debugging focus to a specific process (main or subprocess). After switching, all step/inspect/execute/breakpoint commands operate on the focused process.\n\nArgs:\n    session_id: The debugging session ID\n    pid: Process ID to focus on (from pdb_list_processes output)",
                    inputSchema={
                        "type": "object",
                        "properties": {
                            "session_id": {"type": "string"},
                            "pid": {"type": "integer", "description": "Process ID to focus on"}
                        },
                        "required": ["session_id", "pid"]
                    }
                ),
            ]

        @self.server.call_tool()
        async def handle_call_tool(name: str, arguments: dict) -> list[TextContent]:
            if not self.handler:
                return [TextContent(type="text", text="Error: Handler not loaded")]
            try:
                result = await self.handler.call_tool(name, arguments)
                return [TextContent(type="text", text=result)]
            except Exception as e:
                return [TextContent(type="text", text=f"Error: {e}")]

    async def run(self):
        """Run the MCP server."""
        print("[WRAPPER] Starting MCP server...", file=sys.stderr)
        async with stdio_server() as (read_stream, write_stream):
            await self.server.run(
                read_stream,
                write_stream,
                InitializationOptions(
                    server_name="pdb-gateway",
                    server_version="1.0.0",
                    capabilities=ServerCapabilities(tools=ToolsCapability())
                )
            )


async def main():
    # Start HMR
    hmr = None
    if WATCHDOG_AVAILABLE:
        hmr = HotReloader(SCRIPT_DIR)
        hmr.start()

    # Create server
    server = StableMCPServer()

    # Connect HMR to server
    if hmr:
        hmr.add_callback(server.on_reload)
        print("[WRAPPER] Hot reload ENABLED", file=sys.stderr)

    # Run
    try:
        await server.run()
    finally:
        if hmr:
            hmr.stop()


if __name__ == "__main__":
    asyncio.run(main())
