#!/usr/bin/env python3
"""Stress test script for streaming output and long-running operations."""

import time
import sys


def generate_output(lines: int = 100, delay: float = 0.05):
    """Generate many lines of output to test streaming buffer."""
    print(f"Generating {lines} lines of output...")
    for i in range(1, lines + 1):
        # Generate varied output sizes
        if i % 10 == 0:
            print(f"[{i:04d}] " + "=" * 50 + f" MILESTONE {i}")
        else:
            print(f"[{i:04d}] Processing item with some content")

        if delay > 0:
            time.sleep(delay)

    print(f"Done generating {lines} lines")
    return lines


def compute_intensive(iterations: int = 100000):
    """CPU-intensive operation to test non-blocking behavior."""
    print(f"Starting computation with {iterations} iterations...")
    total = 0
    for i in range(iterations):
        total += i * i
        if i > 0 and i % 10000 == 0:
            print(f"Computed {i} iterations, running total: {total}")
    print(f"Computation complete: {total}")
    return total


def nested_calls(depth: int = 5):
    """Test deep call stack."""
    print(f"Entering depth {depth}")
    if depth > 0:
        result = nested_calls(depth - 1)
        print(f"Returning from depth {depth}")
        return result + 1
    else:
        print("Reached bottom")
        return 0


def main():
    """Main stress test."""
    print("=" * 60)
    print("STRESS TEST: PDB Debugger MCP")
    print("=" * 60)

    # Get parameters
    lines = int(sys.argv[1]) if len(sys.argv) > 1 else 50

    print(f"\nTest 1: Generating {lines} lines of output...")
    count = generate_output(lines, 0.02)
    print(f"Generated {count} lines\n")

    print("Test 2: Nested calls...")
    depth_result = nested_calls(10)
    print(f"Nested call result: {depth_result}\n")

    print("Test 3: CPU work...")
    compute_result = compute_intensive(50000)
    print(f"Compute result: {compute_result}\n")

    print("=" * 60)
    print("STRESS TEST COMPLETE")
    print("=" * 60)

    return 0


if __name__ == "__main__":
    sys.exit(main())
