#!/usr/bin/env python3
"""Comprehensive test script for pdb-debugger MCP testing.

This script has:
- Various function types (regular, nested, with loops)
- Different variable types
- Print statements for output testing
- Long-running sections for streaming tests
- Multiple good breakpoint locations
"""

import time
import sys


def simple_function(x: int) -> int:
    """A simple function to test step into/out."""
    result = x * 2  # Line 17 - good breakpoint
    return result


def nested_function(items: list) -> list:
    """A function that calls other functions."""
    results = []  # Line 23
    for item in items:  # Line 24
        doubled = simple_function(item)  # Line 25 - step into test
        results.append(doubled)  # Line 26
    return results  # Line 27


def loop_function(n: int) -> int:
    """Function with a loop for step testing."""
    total = 0  # Line 32
    for i in range(n):  # Line 33
        total += i  # Line 34
        print(f"Loop iteration {i}, total={total}")  # Line 35 - output test
    return total  # Line 36


def variable_showcase():
    """Function to showcase different variable types."""
    # Simple types
    integer_var = 42  # Line 42
    float_var = 3.14159  # Line 43
    string_var = "Hello, debugger!"  # Line 44
    bool_var = True  # Line 45

    # Complex types
    list_var = [1, 2, 3, 4, 5]  # Line 48
    dict_var = {"name": "test", "value": 100}  # Line 49
    tuple_var = (10, 20, 30)  # Line 50
    set_var = {1, 2, 3}  # Line 51

    # Nested structure
    nested_var = {  # Line 54
        "items": [{"a": 1}, {"b": 2}],
        "count": 2
    }

    print(f"Variables: int={integer_var}, float={float_var}")  # Line 59
    print(f"String: {string_var}")  # Line 60
    print(f"List: {list_var}")  # Line 61
    print(f"Dict: {dict_var}")  # Line 62

    return nested_var  # Line 64


def long_running_task(duration: int = 5):
    """Simulates a long-running task with streaming output."""
    print(f"Starting long task, will run for {duration} seconds...")  # Line 69
    start_time = time.time()
    iteration = 0

    while time.time() - start_time < duration:  # Line 73
        iteration += 1
        elapsed = time.time() - start_time
        print(f"[{elapsed:.1f}s] Iteration {iteration}: processing...")  # Line 76
        time.sleep(0.5)  # Line 77

    print(f"Long task completed after {iteration} iterations")  # Line 79
    return iteration


def main():
    """Main entry point - good for testing breakpoints."""
    print("=" * 50)  # Line 85
    print("Comprehensive PDB Debugger Test")  # Line 86
    print("=" * 50)  # Line 87

    # Test 1: Simple variable inspection
    print("\n--- Test 1: Variables ---")  # Line 90
    x = 10  # Line 91 - good breakpoint
    y = 20  # Line 92
    z = x + y  # Line 93
    print(f"x={x}, y={y}, z={z}")  # Line 94

    # Test 2: Function calls
    print("\n--- Test 2: Simple Function ---")  # Line 97
    result1 = simple_function(5)  # Line 98 - step into test
    print(f"simple_function(5) = {result1}")  # Line 99

    # Test 3: Nested function calls
    print("\n--- Test 3: Nested Functions ---")  # Line 102
    items = [1, 2, 3]  # Line 103
    result2 = nested_function(items)  # Line 104 - step into
    print(f"nested_function({items}) = {result2}")  # Line 105

    # Test 4: Loop execution
    print("\n--- Test 4: Loop ---")  # Line 108
    result3 = loop_function(5)  # Line 109
    print(f"loop_function(5) = {result3}")  # Line 110

    # Test 5: Variable types
    print("\n--- Test 5: Variable Types ---")  # Line 113
    vars_result = variable_showcase()  # Line 114
    print(f"variable_showcase returned: {vars_result}")  # Line 115

    # Test 6: Check for streaming test flag
    if "--long-run" in sys.argv:  # Line 118
        print("\n--- Test 6: Long Running Task ---")  # Line 119
        duration = int(sys.argv[sys.argv.index("--long-run") + 1]) if len(sys.argv) > sys.argv.index("--long-run") + 1 else 10
        result4 = long_running_task(duration)  # Line 121
        print(f"Long task result: {result4} iterations")  # Line 122
    else:
        print("\n(Skipping long-running test - use --long-run N)")  # Line 124

    print("\n" + "=" * 50)  # Line 126
    print("All tests completed!")  # Line 127
    print("=" * 50)  # Line 128

    return 0  # Line 130


if __name__ == "__main__":  # Line 133
    exit_code = main()  # Line 134 - main entry
    sys.exit(exit_code)  # Line 135
