#!/usr/bin/env python3
"""Test MCP server handlers directly."""

import asyncio
import sys
import os
import time

sys.path.insert(0, os.path.join(os.path.dirname(__file__), 'src'))

from mcp_server import PdbMCPServer

# Create a simple test script
TEST_SCRIPT = """
x = 10
x = 11
x = 12
x = 13
x = 14
x = 15
x = 16
x = 17
x = 18
x = 19
x = 20
print(f"Done: x = {x}")
"""

async def main():
    # Write test script
    test_file = os.path.join(os.path.dirname(__file__), "temp_mcp_test.py")
    with open(test_file, "w") as f:
        f.write(TEST_SCRIPT)

    try:
        server = PdbMCPServer()

        print("=" * 60)
        print("TEST: Start session")
        print("=" * 60)
        result = await server._start_session({
            "target_file": test_file,
            "working_directory": os.path.dirname(__file__)
        })
        session_id = result["session_id"]
        print(f"Session ID: {session_id[:8]}...")
        print(f"Status: {result['status']}")
        print(f"Output:\n{result.get('output', '')[:200]}")
        print()

        # Let pdb initialize
        time.sleep(0.5)

        print("=" * 60)
        print("TEST: Single step (next)")
        print("=" * 60)
        result = await server._step({"session_id": session_id, "step_type": "next"})
        formatted = server._format_result("pdb_step", result)
        print(formatted)
        print()

        print("=" * 60)
        print("TEST: Multiple steps (next x 3)")
        print("=" * 60)
        result = await server._step({"session_id": session_id, "step_type": "next", "count": 3})
        formatted = server._format_result("pdb_step", result)
        print(formatted)
        print()

        print("=" * 60)
        print("TEST: Set breakpoint at line 10")
        print("=" * 60)
        result = await server._set_breakpoint({
            "session_id": session_id,
            "filename": test_file,
            "line_number": 10
        })
        formatted = server._format_result("pdb_set_breakpoint", result)
        print(formatted)
        print()

        print("=" * 60)
        print("TEST: step_until_breakpoint")
        print("=" * 60)
        result = await server._step_until_breakpoint({
            "session_id": session_id,
            "use_step": False,
            "max_steps": 100
        })
        formatted = server._format_result("pdb_step_until_breakpoint", result)
        print(formatted)
        print()

        print("=" * 60)
        print("TEST: Continue to end")
        print("=" * 60)
        result = await server._step({"session_id": session_id, "step_type": "continue"})
        formatted = server._format_result("pdb_step", result)
        print(formatted)

        # If running in background, poll status
        if "running" in formatted.lower():
            print("\n[Polling status...]")
            time.sleep(2)
            result = await server._status({"session_id": session_id})
            formatted = server._format_result("pdb_status", result)
            print(formatted)

        print()
        print("=" * 60)
        print("TEST: Terminate")
        print("=" * 60)
        result = await server._terminate_session({"session_id": session_id})
        formatted = server._format_result("pdb_terminate_session", result)
        print(formatted)

    finally:
        if os.path.exists(test_file):
            os.remove(test_file)


if __name__ == "__main__":
    asyncio.run(main())
