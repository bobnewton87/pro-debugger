#!/usr/bin/env python3
"""
Test continue via MCP layer to see if the hang is there.

This simulates what Claude Code does when calling the MCP tools.
"""

import sys
import os
import asyncio
import time

sys.path.insert(0, os.path.join(os.path.dirname(__file__), 'src'))

from src.pdb_gateway.core.session_manager import SessionManager
from src.pdb_gateway.schemas.simple_schemas import StepType

# Target script
TARGET_SCRIPT = """
import time

def slow_function():
    print("Starting slow function...")
    for i in range(3):
        print(f"  iteration {i}")
        time.sleep(0.1)
    print("Done!")
    return 42

if __name__ == "__main__":
    result = slow_function()
    print(f"Result: {result}")
"""

async def main():
    target_file = os.path.join(os.path.dirname(__file__), '_test_target_mcp.py')
    with open(target_file, 'w') as f:
        f.write(TARGET_SCRIPT)

    print("=" * 60)
    print("MCP LAYER CONTINUE TEST")
    print("=" * 60)

    # Use SessionManager like mcp_server.py does
    session_manager = SessionManager()

    print("\n[1] Creating session via SessionManager...")
    result = session_manager.create_session(
        target_file=target_file,
        args=[],
        working_directory=os.path.dirname(__file__),
        environment={},
        python_path=[],
        module=False
    )
    session_id = result["session_id"]
    print(f"    Session ID: {session_id}")

    session = session_manager.get_session(session_id)
    print("\n[2] Starting debugging...")
    debug_result = session.start_debugging()
    print(f"    Status: {debug_result['status']}")

    await asyncio.sleep(0.5)

    print(f"\n[3] Checking pdb_ready_event: {session._pdb_ready_event.is_set()}")
    print(f"    Initial output:\n{session.tail(10)}")

    # Test next first
    print("\n[4] Testing 'next' via session.step()...")
    step_result = session.step(StepType.NEXT, count=1)
    print(f"    Result status: {step_result.get('status')}")
    print(f"    Success: {step_result.get('success')}")

    await asyncio.sleep(0.3)
    status = session.get_status()
    print(f"    Polled status: {status['status']}")

    # Test continue with timeout
    print("\n[5] Testing 'continue' via session.step()...")
    print(f"    pdb_ready_event before: {session._pdb_ready_event.is_set()}")

    async def continue_with_timeout():
        """Run continue in a way we can timeout."""
        loop = asyncio.get_event_loop()
        return await loop.run_in_executor(
            None,
            lambda: session.step(StepType.CONTINUE, count=1)
        )

    try:
        result = await asyncio.wait_for(continue_with_timeout(), timeout=10.0)
        print(f"    Continue returned: {result.get('status')}")
        print(f"    Success: {result.get('success')}")
    except asyncio.TimeoutError:
        print("    !!! TIMEOUT - continue hung for 10 seconds !!!")
        print(f"    Session status: {session.status.value}")
        print(f"    pdb_ready_event: {session._pdb_ready_event.is_set()}")
        print(f"    command_queue size: {session.command_queue.qsize()}")
        print(f"    Debug thread alive: {session.debug_thread.is_alive()}")

    # Poll status
    print("\n[6] Polling status...")
    for i in range(5):
        await asyncio.sleep(0.5)
        status = session.get_status()
        print(f"    Poll {i}: {status['status']}")
        if status['status'] in ('terminated', 'error'):
            break

    print(f"\n[7] Final output (tail 30):\n{session.tail(30)}")

    # Cleanup
    print("\n[8] Terminating...")
    session_manager.terminate_session(session_id)
    print("Done.")

    try:
        os.remove(target_file)
    except:
        pass

if __name__ == "__main__":
    asyncio.run(main())
