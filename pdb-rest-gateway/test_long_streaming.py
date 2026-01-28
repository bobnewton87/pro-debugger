#!/usr/bin/env python3
"""Long-running streaming test for PDB debugger.

This script runs for several minutes, continuously producing output.
Use it to test:
1. Output streaming works correctly
2. Non-blocking behavior
3. Output buffer doesn't overflow
4. Can interrupt and inspect mid-execution

Run time: approximately 3-5 minutes depending on settings.
"""

import time
import random
import math


def fibonacci_stream(count: int):
    """Generate fibonacci numbers with output."""
    print(f"[FIB] Starting fibonacci stream ({count} numbers)")
    a, b = 0, 1
    for i in range(count):
        print(f"[FIB {i+1:04d}] F({i}) = {a}")
        a, b = b, a + b
        time.sleep(0.1)  # 100ms per number
    print(f"[FIB] Complete - generated {count} fibonacci numbers")
    return a


def prime_checker(limit: int):
    """Check primes up to limit with output."""
    print(f"[PRIME] Checking primes up to {limit}")
    primes_found = 0
    for n in range(2, limit + 1):
        is_prime = True
        for i in range(2, int(math.sqrt(n)) + 1):
            if n % i == 0:
                is_prime = False
                break
        if is_prime:
            primes_found += 1
            if primes_found % 10 == 0:
                print(f"[PRIME {primes_found:04d}] Found prime: {n}")
        time.sleep(0.02)  # 20ms per check
    print(f"[PRIME] Complete - found {primes_found} primes")
    return primes_found


def data_processor(batches: int, batch_size: int):
    """Simulate data processing with output."""
    print(f"[DATA] Processing {batches} batches of {batch_size} items each")
    total_processed = 0

    for batch in range(batches):
        batch_start = time.time()
        print(f"[DATA] Starting batch {batch + 1}/{batches}")

        for item in range(batch_size):
            # Simulate some work
            _ = sum(random.random() for _ in range(100))
            total_processed += 1

            if item % 50 == 0:
                print(f"[DATA]   Batch {batch + 1}: processed {item}/{batch_size}")
            time.sleep(0.05)  # 50ms per item

        batch_time = time.time() - batch_start
        print(f"[DATA] Batch {batch + 1} complete in {batch_time:.2f}s")

    print(f"[DATA] Complete - processed {total_processed} total items")
    return total_processed


def countdown_timer(seconds: int):
    """Simple countdown with per-second output."""
    print(f"[TIMER] Starting {seconds} second countdown")
    for remaining in range(seconds, 0, -1):
        mins, secs = divmod(remaining, 60)
        print(f"[TIMER] {mins:02d}:{secs:02d} remaining...")
        time.sleep(1)
    print("[TIMER] Complete!")
    return 0


def main():
    """Main entry - runs all streaming tests."""
    print("=" * 60)
    print("LONG STREAMING TEST")
    print("Expected runtime: 3-5 minutes")
    print("=" * 60)
    print()

    start_time = time.time()

    # Phase 1: Fibonacci (30 seconds)
    print("\n" + "=" * 40)
    print("PHASE 1: Fibonacci Stream")
    print("=" * 40)
    fib_result = fibonacci_stream(300)  # 300 * 0.1s = 30s

    # Phase 2: Prime checking (40 seconds)
    print("\n" + "=" * 40)
    print("PHASE 2: Prime Checker")
    print("=" * 40)
    prime_result = prime_checker(2000)  # 2000 * 0.02s = 40s

    # Phase 3: Data processing (60 seconds)
    print("\n" + "=" * 40)
    print("PHASE 3: Data Processor")
    print("=" * 40)
    data_result = data_processor(6, 200)  # 6 * 200 * 0.05s = 60s

    # Phase 4: Countdown (30 seconds)
    print("\n" + "=" * 40)
    print("PHASE 4: Countdown Timer")
    print("=" * 40)
    countdown_timer(30)

    # Summary
    total_time = time.time() - start_time
    print("\n" + "=" * 60)
    print("STREAMING TEST COMPLETE")
    print("=" * 60)
    print(f"Total runtime: {total_time:.2f} seconds")
    print(f"Fibonacci result: {fib_result}")
    print(f"Primes found: {prime_result}")
    print(f"Items processed: {data_result}")
    print("=" * 60)

    # BREAKPOINT TARGET - Set breakpoint at line 118 to test streaming
    final_result = fib_result + prime_result + data_result  # Line 118
    return final_result


if __name__ == "__main__":
    result = main()
    print(f"\nFinal result: {result}")
