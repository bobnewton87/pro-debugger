#!/usr/bin/env python3
"""
Minimal reproduction of the 'continue' hang issue.

Run this in VS Code debugger with breakpoints to trace where it blocks.

Key places to set breakpoints:
1. pdb_session.py line ~469: command_queue.put(command)
2. pdb_session.py line ~211: QueueStdin.readline() - where pdb waits for input
3. pdb_session.py line ~214: command = self.command_queue.get(timeout=0.5)

The hang is likely in one of:
- command_queue.put() blocking (shouldn't happen with unbounded queue)
- Something waiting on _pdb_ready_event that shouldn't be
- Lock contention with self._lock
"""

import sys
import os
import time
import threading

# Add src to path
sys.path.insert(0, os.path.join(os.path.dirname(__file__), 'src'))

from pdb_gateway.core.pdb_session import PdbSession
from pdb_gateway.schemas.simple_schemas import StepType

# Create a simple target script to debug
TARGET_SCRIPT = """
import time

def slow_function():
    print("Starting slow function...")
    for i in range(5):
        print(f"  iteration {i}")
        time.sleep(0.1)
    print("Done!")
    return 42

if __name__ == "__main__":
    result = slow_function()
    print(f"Result: {result}")
"""

def main():
    # Write target script
    target_file = os.path.join(os.path.dirname(__file__), '_test_target.py')
    with open(target_file, 'w') as f:
        f.write(TARGET_SCRIPT)

    print("=" * 60)
    print("CONTINUE HANG INVESTIGATION")
    print("=" * 60)

    # Create session
    session = PdbSession(
        session_id="test-continue-001",
        target_file=target_file,
        working_directory=os.path.dirname(__file__)
    )

    print(f"\n[1] Starting session...")
    result = session.start_debugging()
    print(f"    Status: {result['status']}")
    print(f"    Message: {result['message']}")

    # Wait a moment for pdb to initialize
    time.sleep(0.5)

    print(f"\n[2] Session status: {session.status.value}")
    print(f"    pdb_ready_event set: {session._pdb_ready_event.is_set()}")
    print(f"    Debug thread alive: {session.debug_thread.is_alive()}")

    # Try a 'next' first - this should work
    print(f"\n[3] Trying 'next' (should work)...")
    result = session.step(StepType.NEXT)
    print(f"    Result: {result}")
    print(f"    Status after: {session.status.value}")

    time.sleep(0.3)
    status = session.get_status()
    print(f"    Polled status: {status['status']}")

    # Now try 'continue' - this hangs
    print(f"\n[4] Trying 'continue' (THIS HANGS)...")
    print(f"    Before: pdb_ready_event={session._pdb_ready_event.is_set()}")
    print(f"    Before: command_queue size={session.command_queue.qsize()}")

    # Set a timeout thread to report if we're stuck
    def timeout_reporter():
        time.sleep(5)
        print(f"\n    !!! TIMEOUT - continue did not return after 5s !!!")
        print(f"    Status: {session.status.value}")
        print(f"    pdb_ready_event: {session._pdb_ready_event.is_set()}")
        print(f"    command_queue size: {session.command_queue.qsize()}")
        print(f"    Debug thread alive: {session.debug_thread.is_alive()}")
        print(f"\n    Recent output:\n{session.tail(20)}")

    timeout_thread = threading.Thread(target=timeout_reporter, daemon=True)
    timeout_thread.start()

    # THIS IS WHERE IT HANGS - step through this in debugger
    result = session.step(StepType.CONTINUE)

    print(f"    Continue returned: {result}")
    print(f"    Status: {session.status.value}")

    # Poll for completion
    print(f"\n[5] Polling for completion...")
    for i in range(10):
        time.sleep(0.5)
        status = session.get_status()
        print(f"    Poll {i}: {status['status']}")
        if status['status'] in ('paused', 'terminated'):
            break

    print(f"\n[6] Final output:\n{session.tail(30)}")

    # Cleanup
    print(f"\n[7] Terminating...")
    session.terminate()
    print("Done.")

    # Cleanup temp file
    try:
        os.remove(target_file)
    except:
        pass

if __name__ == "__main__":
    main()
