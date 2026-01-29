#!/usr/bin/env python3
"""
Test with a script that produces lots of output lines.
Set breakpoint at end, continue, see what we get.
"""

import sys
import os
import time

sys.path.insert(0, os.path.join(os.path.dirname(__file__), 'src'))

from pdb_gateway.core.pdb_session import PdbSession
from pdb_gateway.schemas.simple_schemas import StepType

# A script with 100+ lines that does something at each line
TARGET_SCRIPT = '''
# Line 1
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
x = 51
x = 52
x = 53
x = 54
x = 55
x = 56
x = 57
x = 58
x = 59
x = 60
x = 61
x = 62
x = 63
x = 64
x = 65
x = 66
x = 67
x = 68
x = 69
x = 70
x = 71
x = 72
x = 73
x = 74
x = 75
x = 76
x = 77
x = 78
x = 79
x = 80
x = 81
x = 82
x = 83
x = 84
x = 85
x = 86
x = 87
x = 88
x = 89
x = 90
x = 91
x = 92
x = 93
x = 94
x = 95
x = 96
x = 97
x = 98
x = 99
x = 100
# Line 102 - THE END
print(f"Final x = {x}")
'''

def main():
    print("=" * 70)
    print("LONG OUTPUT TEST - Breakpoint at end, continue, check output")
    print("=" * 70)

    target_file = os.path.join(os.path.dirname(__file__), '_long_target.py')
    with open(target_file, 'w') as f:
        f.write(TARGET_SCRIPT)

    session = PdbSession(
        session_id="test-long-001",
        target_file=target_file,
        working_directory=os.path.dirname(__file__)
    )

    print("\n[1] Starting session...")
    result = session.start_debugging()
    print(f"    Status: {result['status']}")

    time.sleep(0.5)

    print(f"\n[2] Setting breakpoint at line 103 (the print at end)...")
    bp_result = session.set_breakpoint(
        filename=target_file,
        line_number=103
    )
    print(f"    Breakpoint: {bp_result}")

    time.sleep(0.2)

    print(f"\n[3] Initial output (before continue):")
    initial = session.tail(10)
    print(f"    Lines: {len(initial.splitlines())}")
    print(initial)

    print(f"\n[4] Running CONTINUE to breakpoint...")
    print(f"    This should run through ~100 lines and stop at line 103")

    start = time.time()
    result = session.step(StepType.CONTINUE)
    elapsed = time.time() - start

    print(f"\n    Continue returned in {elapsed:.3f}s")
    print(f"    Result status: {result.get('status')}")

    # Poll until paused or terminated
    print(f"\n[5] Polling for breakpoint hit...")
    for i in range(20):
        time.sleep(0.2)
        status = session.get_status()
        print(f"    Poll {i}: {status['status']}")
        if status['status'] in ('paused', 'terminated', 'error'):
            break

    print(f"\n[6] Output buffer analysis:")
    full_output = session.get_output()
    print(f"    Total buffer size: {len(full_output)} chars")
    print(f"    Total lines: {len(full_output.splitlines())}")

    print(f"\n[7] tail(30) output:")
    tail_30 = session.tail(30)
    print(f"    Lines returned: {len(tail_30.splitlines())}")
    print("-" * 50)
    print(tail_30)
    print("-" * 50)

    print(f"\n[8] tail(100) output:")
    tail_100 = session.tail(100)
    print(f"    Lines returned: {len(tail_100.splitlines())}")

    print(f"\n[9] First 20 lines of full buffer:")
    lines = full_output.splitlines()
    for i, line in enumerate(lines[:20]):
        print(f"    {i:3d}: {line[:70]}")

    print(f"\n[10] Last 20 lines of full buffer:")
    for i, line in enumerate(lines[-20:]):
        print(f"    {len(lines)-20+i:3d}: {line[:70]}")

    # Cleanup
    session.terminate()
    os.remove(target_file)

    print("\nDone.")

if __name__ == "__main__":
    main()
