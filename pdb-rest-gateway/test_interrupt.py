#!/usr/bin/env python3
"""Script for testing interrupt/pause functionality."""

import time


def long_loop():
    """A long loop that we want to interrupt."""
    print("Starting long loop...")  # Line 9
    iteration = 0  # Line 10

    while iteration < 1000:  # Line 12 - this will run for a while
        iteration += 1  # Line 13
        if iteration % 10 == 0:  # Line 14
            print(f"Iteration {iteration}...")  # Line 15
        time.sleep(0.1)  # Line 16

    print(f"Loop finished at {iteration}")  # Line 18
    return iteration  # Line 19


def main():
    """Main entry."""
    print("Interrupt Test Script")  # Line 24
    print("=" * 30)  # Line 25

    result = long_loop()  # Line 27 - step into this
    print(f"Result: {result}")  # Line 28

    return 0  # Line 30


if __name__ == "__main__":  # Line 33
    exit(main())  # Line 34
