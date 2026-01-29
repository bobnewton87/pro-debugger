#!/usr/bin/env python3
"""PDB Gateway MCP Server using FastMCP with auto-reload."""

import os
import sys
from pathlib import Path
from typing import Optional, List

# Add src to path
sys.path.insert(0, os.path.join(os.path.dirname(__file__), 'src'))

from fastmcp import FastMCP

# Import our modules
from src.pdb_gateway.core.session_manager import SessionManager
from src.pdb_gateway.schemas.simple_schemas import StepType

# Create FastMCP server
mcp = FastMCP("pdb-debugger")

# Global session manager
session_manager = SessionManager()


@mcp.tool()
def pdb_start_session(
    target_file: str,
    working_directory: Optional[str] = None,
    args: Optional[List[str]] = None,
    python_path: Optional[List[str]] = None,
    module: bool = False
) -> str:
    """Start a new Python debugging session.

    Args:
        target_file: Python file to debug (or module path if module=true)
        working_directory: Working directory for the debug session
        args: Command line arguments for the script
        python_path: Directories to add to PYTHONPATH
        module: If true, treat target_file as a module path (like python -m)
    """
    environment = {}
    if python_path:
        existing_path = os.environ.get("PYTHONPATH", "")
        new_path = os.pathsep.join(python_path)
        if existing_path:
            new_path = new_path + os.pathsep + existing_path
        environment["PYTHONPATH"] = new_path

    result = session_manager.create_session(
        target_file=target_file,
        args=args,
        working_directory=working_directory or os.getcwd(),
        environment=environment,
        python_path=python_path,
        module=module
    )

    session = session_manager.get_session(result["session_id"])
    session.start_debugging()

    # Get initial output
    initial_output = session.tail(30) or "(starting debugger...)"

    return f"Session: {result['session_id']}\nStatus: {session.status.value}\n\n{initial_output}"


@mcp.tool()
def pdb_set_breakpoint(
    session_id: str,
    filename: str,
    line_number: int,
    condition: Optional[str] = None,
    remove: bool = False
) -> str:
    """Set or remove a breakpoint.

    Args:
        session_id: The debugging session ID
        filename: Full path to the file
        line_number: Line number for the breakpoint
        condition: Optional condition expression
        remove: If true, remove the breakpoint instead of setting it
    """
    session = session_manager.get_session(session_id)
    if not session:
        return "Error: Session not found"

    session.set_breakpoint(
        filename=filename,
        line_number=line_number,
        condition=condition,
        remove=remove
    )

    action = "removed" if remove else "set"
    return f"{filename}:{line_number} {action}"


@mcp.tool()
def pdb_step(
    session_id: str,
    step_type: str,
    count: int = 1
) -> str:
    """Step through code execution. Returns immediately (non-blocking).

    Args:
        session_id: The debugging session ID
        step_type: One of: next (step over), step (step into), continue (run to breakpoint), return (run until return)
        count: Number of steps (default 1)
    """
    session = session_manager.get_session(session_id)
    if not session:
        return "Error: Session not found"

    st = StepType(step_type)
    result = session.step(st, count)

    if result.get("error"):
        return f"Error: {result['error']}"
    return result.get("output", f"[{step_type}] executing...")


@mcp.tool()
def pdb_status(session_id: str) -> str:
    """Get current debugging status with location and recent output.

    Args:
        session_id: The debugging session ID
    """
    session = session_manager.get_session(session_id)
    if not session:
        return "Error: Session not found"

    status = session.get_status()
    loc = f"{status.get('file', '?')}:{status.get('line', '?')} in {status.get('function', '?')}"
    output = status.get("output", "")
    return f"[{status['status']}] {loc}\n\n{output}"


@mcp.tool()
def pdb_inspect(session_id: str, expression: str) -> str:
    """Inspect a variable or evaluate an expression.

    Args:
        session_id: The debugging session ID
        expression: Variable name or expression to evaluate
    """
    session = session_manager.get_session(session_id)
    if not session:
        return "Error: Session not found"

    result = session.inspect(expression)
    if result.get("error"):
        return f"Error: {result['error']}"

    return f"{result.get('expression', expression)} = {result.get('value', '?')} ({result.get('type_name', '?')})"


@mcp.tool()
def pdb_execute(session_id: str, command: str) -> str:
    """Execute a debugger command (like pdb commands: list, where, etc).

    Args:
        session_id: The debugging session ID
        command: The command to execute (e.g., 'list', 'where', 'p variable')
    """
    session = session_manager.get_session(session_id)
    if not session:
        return "Error: Session not found"

    result = session.execute_command(command)
    return result.get("output", "(no output)")


@mcp.tool()
def pdb_get_output(session_id: str, lines: int = 30) -> str:
    """Get recent output from the debugging session.

    Args:
        session_id: The debugging session ID
        lines: Number of lines to return (default 30)
    """
    session = session_manager.get_session(session_id)
    if not session:
        return "Error: Session not found"

    return session.tail(lines) or "(no output yet)"


@mcp.tool()
def pdb_list_sessions() -> str:
    """List all active debugging sessions."""
    sessions = session_manager.list_sessions()
    if not sessions:
        return "(no active sessions)"

    lines = []
    for s in sessions:
        lines.append(f"{s['session_id'][:8]}... | {s['status']} | {s['target_file']}")
    return "\n".join(lines)


@mcp.tool()
def pdb_terminate_session(session_id: str) -> str:
    """Terminate a debugging session.

    Args:
        session_id: The debugging session ID to terminate
    """
    session_manager.terminate_session(session_id)
    return f"Terminated: {session_id[:8]}..."


@mcp.tool()
def pdb_watch(session_id: str, action: str, expression: Optional[str] = None) -> str:
    """Manage watch expressions to track variables.

    Args:
        session_id: The debugging session ID
        action: One of: add, remove, list, clear, values
        expression: Expression to watch (required for add/remove)
    """
    session = session_manager.get_session(session_id)
    if not session:
        return "Error: Session not found"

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
    else:
        return f"Error: Unknown action: {action}"


@mcp.tool()
def pdb_interrupt(session_id: str) -> str:
    """Interrupt/pause a running debugging session.

    Args:
        session_id: The debugging session ID
    """
    session = session_manager.get_session(session_id)
    if not session:
        return "Error: Session not found"

    result = session.pause()
    if result.get("success"):
        return "Pause requested - poll status to confirm"
    return f"Error: {result.get('error', 'pause failed')}"


if __name__ == "__main__":
    mcp.run()
