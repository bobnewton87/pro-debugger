#!/usr/bin/env python3
"""Test output formatting for pdb-debugger MCP."""

import sys
import os
import time

# Add src to path
sys.path.insert(0, os.path.join(os.path.dirname(__file__), 'src'))

from pdb_gateway.core.session_manager import SessionManager
from pdb_gateway.schemas.simple_schemas import StepType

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

def main():
    # Write test script
    test_file = os.path.join(os.path.dirname(__file__), "temp_test_script.py")
    with open(test_file, "w") as f:
        f.write(TEST_SCRIPT)

    try:
        manager = SessionManager()

        # Create session
        result = manager.create_session(
            target_file=test_file,
            working_directory=os.path.dirname(__file__)
        )
        session_id = result["session_id"]
        session = manager.get_session(session_id)

        # Start debugging
        session.start_debugging()
        time.sleep(0.5)  # Let pdb initialize

        print("=" * 60)
        print("TEST 1: Single step (next)")
        print("=" * 60)
        result = session.step(StepType.NEXT, count=1)
        print(f"Output:\n{result.get('output', '(none)')}")
        print()

        print("=" * 60)
        print("TEST 2: Multiple steps (next x 3)")
        print("=" * 60)
        result = session.step(StepType.NEXT, count=3)
        print(f"Output:\n{result.get('output', '(none)')}")
        print()

        print("=" * 60)
        print("TEST 3: Set breakpoint at line 10 and step_until_breakpoint")
        print("=" * 60)
        bp_result = session.set_breakpoint(test_file, 10)
        print(f"Breakpoint: {bp_result}")

        result = session.step_until_breakpoint(use_step=False, max_steps=100)
        print(f"Steps: {result.get('steps_executed', '?')}")
        print(f"Hit breakpoint: {result.get('hit_breakpoint', '?')}")
        print(f"Output:\n{result.get('output', '(none)')}")
        print()

        print("=" * 60)
        print("TEST 4: Continue (should complete quickly)")
        print("=" * 60)
        result = session.step(StepType.CONTINUE)
        print(f"Status: {result.get('status', '?')}")
        print(f"Output:\n{result.get('output', '(none)')}")

        # If running in background, poll status
        if result.get("status") == "running":
            print("\n[Waiting for background continue...]")
            time.sleep(2)
            status = session.get_status()
            print(f"Status after poll: {status.get('status', '?')}")
            print(f"Output:\n{status.get('output', '(none)')}")

        # Terminate
        session.terminate()
        print("\n[Session terminated]")

    finally:
        # Cleanup
        if os.path.exists(test_file):
            os.remove(test_file)


if __name__ == "__main__":
    main()
