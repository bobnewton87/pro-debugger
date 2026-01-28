#!/usr/bin/env python3
"""Long-running script for testing interrupt and dynamic breakpoints."""

import time


def phase_one():
    """First phase - slow output."""
    print("Phase 1: Starting slow output...")
    for i in range(1, 21):  # Lines 10-11
        print(f"  Phase 1 - iteration {i}")  # Line 11
        time.sleep(0.3)  # Line 12
    print("Phase 1: Complete")  # Line 13
    return 20  # Line 14


def phase_two():
    """Second phase - medium speed."""
    print("Phase 2: Medium speed...")  # Line 19
    for i in range(1, 31):  # Line 20
        print(f"  Phase 2 - step {i}")  # Line 21
        time.sleep(0.15)  # Line 22
    print("Phase 2: Complete")  # Line 23
    return 30  # Line 24


def phase_three():
    """Third phase - fast output."""
    print("Phase 3: Fast output...")  # Line 29
    count = 0  # Line 30
    for i in range(1, 51):  # Line 31
        count += i  # Line 32
        print(f"  Phase 3 - item {i}, running total: {count}")  # Line 33
        time.sleep(0.05)  # Line 34
    print(f"Phase 3: Complete with total {count}")  # Line 35
    return count  # Line 36


def main():
    """Main entry."""
    print("=" * 50)  # Line 41
    print("LONG RUNNING TEST")  # Line 42
    print("=" * 50)  # Line 43
    print()  # Line 44

    # Run phases
    r1 = phase_one()  # Line 47 - good place to step into
    r2 = phase_two()  # Line 48
    r3 = phase_three()  # Line 49

    print()  # Line 51
    print("=" * 50)  # Line 52
    print(f"Results: {r1}, {r2}, {r3}")  # Line 53
    print("COMPLETE")  # Line 54
    print("=" * 50)  # Line 55

    return 0  # Line 57


if __name__ == "__main__":  # Line 60
    exit(main())  # Line 61
