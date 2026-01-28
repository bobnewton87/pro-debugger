#!/usr/bin/env python3
"""PDB Handler - All debugging logic lives here (hot-reloadable).

This file contains all the debugging logic and is hot-reloaded by the wrapper
when code changes. The wrapper (mcp_wrapper.py) is stable and never changes.

When this file or anything in src/ changes, the wrapper:
1. Reloads this module and src/ modules
2. Creates a new PdbHandler instance
3. Uses the new instance for subsequent tool calls

Sessions persist across reloads through the SessionManager singleton.
"""

import os
import sys
from typing import Any, Dict

# Ensure path is set up
from pathlib import Path
sys.path.insert(0, str(Path(__file__).parent / 'src'))

from pdb_gateway.core.session_manager import SessionManager
from pdb_gateway.schemas.simple_schemas import StepType

print("[HANDLER] PdbHandler module loaded", file=sys.stderr)


class PdbHandler:
    """Handles all PDB debugging operations."""

    # Singleton session manager - survives reloads
    _session_manager = None

    def __init__(self):
        # Use singleton so sessions persist across reloads
        if PdbHandler._session_manager is None:
            PdbHandler._session_manager = SessionManager()
            print("[HANDLER] Created new SessionManager", file=sys.stderr)
        else:
            print("[HANDLER] Using existing SessionManager", file=sys.stderr)

        self.session_manager = PdbHandler._session_manager

    async def call_tool(self, name: str, args: dict) -> str:
        """Handle tool call and return formatted result."""
        try:
            if name == "pdb_start_session":
                return self._start_session(args)
            elif name == "pdb_set_breakpoint":
                return self._set_breakpoint(args)
            elif name == "pdb_step":
                return self._step(args)
            elif name == "pdb_status":
                return self._status(args)
            elif name == "pdb_inspect":
                return self._inspect(args)
            elif name == "pdb_execute":
                return self._execute(args)
            elif name == "pdb_get_output":
                return self._get_output(args)
            elif name == "pdb_list_sessions":
                return self._list_sessions()
            elif name == "pdb_terminate_session":
                return self._terminate_session(args)
            elif name == "pdb_watch":
                return self._watch(args)
            elif name == "pdb_interrupt":
                return self._interrupt(args)
            else:
                return f"Unknown tool: {name}"
        except Exception as e:
            return f"Error: {e}"

    def _start_session(self, args: dict) -> str:
        """Start debugging session."""
        # Build environment
        environment = {}
        python_path = args.get("python_path", [])
        if python_path:
            existing = os.environ.get("PYTHONPATH", "")
            new_path = os.pathsep.join(python_path)
            if existing:
                new_path = new_path + os.pathsep + existing
            environment["PYTHONPATH"] = new_path

        result = self.session_manager.create_session(
            target_file=args["target_file"],
            args=args.get("args"),
            working_directory=args.get("working_directory", os.getcwd()),
            environment=environment,
            python_path=python_path,
            module=args.get("module", False)
        )

        session_id = result["session_id"]
        session = self.session_manager.get_session(session_id)
        session.start_debugging()

        output = session.tail(30) or "(starting...)"
        status = session.status.value
        short_file = Path(args["target_file"]).name

        return f"""SESSION STARTED
ID: {session_id}
File: {short_file}
Status: {status}

{output}"""

    def _set_breakpoint(self, args: dict) -> str:
        """Set or remove breakpoint."""
        session = self.session_manager.get_session(args["session_id"])
        if not session:
            return "Error: Session not found"

        session.set_breakpoint(
            filename=args["filename"],
            line_number=args["line_number"],
            condition=args.get("condition"),
            remove=args.get("remove", False)
        )

        action = "removed" if args.get("remove") else "set"
        return f"Breakpoint {action}: {args['filename']}:{args['line_number']}"

    def _step(self, args: dict) -> str:
        """Step through code."""
        session = self.session_manager.get_session(args["session_id"])
        if not session:
            return "Error: Session not found"

        step_type = StepType(args["step_type"])
        result = session.step(step_type, args.get("count", 1))

        if result.get("error"):
            return f"Error: {result['error']}"

        return result.get("output", f"[{result.get('status', 'unknown')}]")

    def _status(self, args: dict) -> str:
        """Get session status."""
        session = self.session_manager.get_session(args["session_id"])
        if not session:
            return "Error: Session not found"

        result = session.get_status()
        status = result.get("status", "unknown")
        file = result.get("file", "?")
        line = result.get("line", "?")
        func = result.get("function", "?")
        output = result.get("output", "")

        # Format with short filename
        short_file = Path(file).name if file != "?" else "?"

        return f"""STATUS: {status}
LOCATION: {short_file}:{line} in {func}()

{output}"""

    def _inspect(self, args: dict) -> str:
        """Inspect variable."""
        session = self.session_manager.get_session(args["session_id"])
        if not session:
            return "Error: Session not found"

        result = session.inspect(args["expression"])
        expr = result.get("expression", args["expression"])
        value = result.get("value", "?")
        typ = result.get("type_name", "?")

        return f"{expr} = {value}  ({typ})"

    def _execute(self, args: dict) -> str:
        """Execute PDB command."""
        session = self.session_manager.get_session(args["session_id"])
        if not session:
            return "Error: Session not found"

        result = session.execute_command(args["command"])
        return result.get("output", "(no output)")

    def _get_output(self, args: dict) -> str:
        """Get output from session."""
        session = self.session_manager.get_session(args["session_id"])
        if not session:
            return "Error: Session not found"

        lines = args.get("lines", 30)
        return session.tail(lines) or "(no output)"

    def _list_sessions(self) -> str:
        """List all sessions."""
        sessions = self.session_manager.list_sessions()
        if not sessions:
            return "(no active sessions)"

        lines = []
        for s in sessions:
            lines.append(f"{s['session_id'][:8]}... | {s['status']} | {s['target_file']}")
        return "\n".join(lines)

    def _terminate_session(self, args: dict) -> str:
        """Terminate session."""
        self.session_manager.terminate_session(args["session_id"])
        return f"Terminated: {args['session_id'][:8]}..."

    def _watch(self, args: dict) -> str:
        """Manage watch expressions."""
        session = self.session_manager.get_session(args["session_id"])
        if not session:
            return "Error: Session not found"

        action = args["action"]
        expression = args.get("expression")

        if action == "add":
            if not expression:
                return "Error: Expression required"
            session.add_watch(expression)
            return f"Watch added: {expression}"

        elif action == "remove":
            if not expression:
                return "Error: Expression required"
            session.remove_watch(expression)
            return f"Watch removed: {expression}"

        elif action == "list":
            result = session.list_watches()
            watches = result.get("watches", [])
            if not watches:
                return "(no watches)"
            return ", ".join(w.get("expression", "?") for w in watches)

        elif action == "clear":
            result = session.clear_watches()
            return f"Cleared {result.get('cleared_count', 0)} watches"

        elif action == "values":
            result = session.get_watch_values()
            values = result.get("values", {})
            if not values:
                return "(no watches)"
            return "\n".join(f"{k} = {v}" for k, v in values.items())

        return f"Unknown action: {action}"

    def _interrupt(self, args: dict) -> str:
        """Interrupt running session."""
        session = self.session_manager.get_session(args["session_id"])
        if not session:
            return "Error: Session not found"

        result = session.pause()
        if result.get("success"):
            return "Pause requested - check status"
        return f"Error: {result.get('error', 'failed')}"
