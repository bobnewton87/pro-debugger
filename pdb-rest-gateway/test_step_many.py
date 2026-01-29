#!/usr/bin/env python3
"""
Test stepping through many lines to generate real pdb output.
This will produce ~100 lines of pdb output, then we can check the buffer.
"""

import sys
import os
import time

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
print(f"Halfway: x = {x}")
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
print(f"Done: x = {x}")
'''

def main():
    print("=" * 70)
    print("STEP MANY LINES TEST - Generate ~100 lines of pdb output")
    print("=" * 70)

    target_file = os.path.join(os.path.dirname(__file__), '_step_target.py')
    with open(target_file, 'w') as f:
        f.write(TARGET_SCRIPT)

    session = PdbSession(
        session_id="test-step-many",
        target_file=target_file,
        working_directory=os.path.dirname(__file__)
    )

    print("\n[1] Starting session...")
    result = session.start_debugging()
    print(f"    Status: {result['status']}")

    time.sleep(0.3)

    print(f"\n[2] Stepping 100 times with count=100...")
    start = time.time()
    result = session.step(StepType.NEXT, count=100)
    elapsed = time.time() - start
    print(f"    Completed in {elapsed:.2f}s")
    print(f"    Result status: {result.get('status')}")
    print(f"    Steps executed: {result.get('_steps_executed', 'N/A')}")

    # Wait for any remaining output
    time.sleep(0.5)

    print(f"\n[3] Output buffer analysis:")
    full_output = session.get_output()
    lines = full_output.splitlines()
    print(f"    Total chars: {len(full_output)}")
    print(f"    Total lines: {len(lines)}")

    print(f"\n[4] tail(30) - should show last 30 lines:")
    tail_30 = session.tail(30)
    tail_lines = tail_30.splitlines()
    print(f"    Lines returned: {len(tail_lines)}")
    print("-" * 60)
    print(tail_30)
    print("-" * 60)

    print(f"\n[5] tail(100) - should show last 100 lines:")
    tail_100 = session.tail(100)
    print(f"    Lines returned: {len(tail_100.splitlines())}")

    print(f"\n[6] Checking if output is clipped from wrong end...")
    print(f"    First line: {lines[0][:60] if lines else 'EMPTY'}")
    print(f"    Last line:  {lines[-1][:60] if lines else 'EMPTY'}")

    # Check for specific content
    print(f"\n[7] Content check:")
    print(f"    Contains 'x = 1': {'x = 1' in full_output}")
    print(f"    Contains 'x = 50': {'x = 50' in full_output}")
    print(f"    Contains 'x = 100': {'x = 100' in full_output}")
    print(f"    Contains 'Halfway': {'Halfway' in full_output}")

    # Check session status
    print(f"\n[8] Final session status: {session.status.value}")

    # Show distribution of lines
    if len(lines) > 20:
        print(f"\n[9] Sample of output (every 10th line):")
        for i in range(0, min(len(lines), 100), 10):
            print(f"    Line {i:3d}: {lines[i][:65]}")

    session.terminate()
    os.remove(target_file)
    print("\nDone.")

if __name__ == "__main__":
    main()
