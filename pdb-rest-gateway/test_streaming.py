#!/usr/bin/env python3
"""Long-running script to test streaming output and non-blocking behavior."""

import time
import sys


def stream_output(count: int = 20, delay: float = 0.3):
    """Output lines over time to test streaming."""
    print(f"Starting stream: {count} lines with {delay}s delay")  # Line 10

    for i in range(1, count + 1):  # Line 12
        print(f"[{i:03d}] Processing... time={i*delay:.1f}s")  # Line 13
        time.sleep(delay)  # Line 14

    print(f"Stream complete after {count * delay:.1f}s")  # Line 16
    return count  # Line 17


def interruptible_loop(max_iterations: int = 100):
    """A loop that runs for a while, good for interrupt testing."""
    print("Starting interruptible loop...")  # Line 23
    iteration = 0  # Line 24

    for i in range(max_iterations):  # Line 26
        iteration = i + 1  # Line 27
        print(f"Iteration {iteration}: doing work...")  # Line 28
        time.sleep(0.2)  # Line 29

    print(f"Loop finished at iteration {iteration}")  # Line 31
    return iteration  # Line 32


def main():
    """Main entry point."""
    print("=" * 40)  # Line 37
    print("Streaming/Long-run Test Script")  # Line 38
    print("=" * 40)  # Line 39

    count = int(sys.argv[1]) if len(sys.argv) > 1 else 15  # Line 41
    delay = float(sys.argv[2]) if len(sys.argv) > 2 else 0.25  # Line 42

    print(f"\nWill output {count} lines with {delay}s delay...")  # Line 44
    result = stream_output(count, delay)  # Line 45 - good breakpoint
    print(f"\nResult: {result} lines output")  # Line 46

    print("\n" + "=" * 40)  # Line 48
    print("Done!")  # Line 49
    return 0  # Line 50


if __name__ == "__main__":  # Line 53
    sys.exit(main())  # Line 54
