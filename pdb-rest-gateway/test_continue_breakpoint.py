#!/usr/bin/env python3
"""
Test continue TO a breakpoint - this is the real use case.
"""

import sys
import os
import time
import threading

sys.path.insert(0, os.path.join(os.path.dirname(__file__), 'src'))

from pdb_gateway.core.pdb_session import PdbSession
from pdb_gateway.schemas.simple_schemas import StepType

TARGET_SCRIPT = '''
x = 1
x = 2
x = 3
x = 4
x = 5
x = 6
x = 7
x = 8
x = 9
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
x = 21
x = 22
x = 23
x = 24
x = 25
x = 26
x = 27
x = 28
x = 29
x = 30
x = 31
x = 32
x = 33
x = 34
x = 35
x = 36
x = 37
x = 38
x = 39
x = 40
x = 41
x = 42
x = 43
x = 44
x = 45
x = 46
x = 47
x = 48
x = 49
x = 50
print(f"At line 51, x = {x}")
'''

def main():
    print("=" * 70)
    print("TEST: Continue TO a breakpoint at line 50")
    print("=" * 70)

    target_file = os.path.join(os.path.dirname(__file__), '_bp_target.py')
    with open(target_file, 'w') as f:
        f.write(TARGET_SCRIPT)

    session = PdbSession(
        session_id="test-bp-001",
        target_file=target_file,
        working_directory=os.path.dirname(__file__)
    )

    print("\n[1] Starting session...")
    result = session.start_debugging()
    print(f"    Status: {result['status']}")

    time.sleep(0.3)
    print(f"    Initial output:\n{session.tail(5)}")

    # IMPORTANT: Wait for pdb to be ready before setting breakpoint
    print("\n[2] Waiting for pdb to be ready...")
    waited = 0
    while not session._pdb_ready_event.is_set() and waited < 5:
        time.sleep(0.1)
        waited += 0.1
    print(f"    pdb_ready: {session._pdb_ready_event.is_set()}")

    # Set breakpoint at line 50 (x = 50)
    print("\n[3] Setting breakpoint at line 50...")
    bp_result = session.set_breakpoint(
        filename=target_file,
        line_number=50
    )
    print(f"    Result: {bp_result}")

    # Wait for breakpoint command to be processed
    time.sleep(0.3)
    print(f"    Output after breakpoint:\n{session.tail(5)}")

    # Now continue to breakpoint
    print("\n[4] Calling continue...")
    print(f"    pdb_ready before: {session._pdb_ready_event.is_set()}")
    print(f"    command_queue size: {session.command_queue.qsize()}")

    # Monitor thread
    stop_monitor = threading.Event()
    def monitor():
        for i in range(30):
            if stop_monitor.is_set():
                break
            time.sleep(1)
            print(f"    [MONITOR {i}s] status={session.status.value}, "
                  f"ready={session._pdb_ready_event.is_set()}, "
                  f"alive={session.debug_thread.is_alive()}, "
                  f"queue={session.command_queue.qsize()}")

    monitor_thread = threading.Thread(target=monitor, daemon=True)
    monitor_thread.start()

    start = time.time()
    result = session.step(StepType.CONTINUE)
    elapsed = time.time() - start
    stop_monitor.set()

    print(f"\n    Continue returned in {elapsed:.3f}s")
    print(f"    Result: {result}")

    # Poll for breakpoint hit
    print("\n[5] Polling for breakpoint...")
    for i in range(10):
        time.sleep(0.3)
        status = session.get_status()
        print(f"    Poll {i}: status={status['status']}, "
              f"file={status.get('file', '?')}, line={status.get('line', '?')}")
        if status['status'] == 'paused':
            print(f"    >>> HIT BREAKPOINT!")
            break
        if status['status'] == 'terminated':
            print(f"    >>> TERMINATED (breakpoint not hit?)")
            break

    print(f"\n[6] Output after continue:")
    print(f"    Total lines: {len(session.get_output().splitlines())}")
    print(f"    tail(20):")
    print("-" * 50)
    print(session.tail(20))
    print("-" * 50)

    session.terminate()
    os.remove(target_file)
    print("\nDone.")

if __name__ == "__main__":
    main()
