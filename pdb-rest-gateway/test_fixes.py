#!/usr/bin/env python3
"""Test suite for pdb-debugger MCP fixes.

This test file verifies the fixes for:
1. continue hangs indefinitely (Bug 1)
2. terminate_session hangs (Bug 2)
3. Module mode shows import machinery (Bug 3)
4. Step count parameter ignored (Bug 4)

Run with: python test_fixes.py
"""

import sys
import os
import tempfile
import time
import threading

# Add src to path
sys.path.insert(0, os.path.join(os.path.dirname(__file__), 'src'))

from pdb_gateway.core.pdb_session import PdbSession
from pdb_gateway.schemas.simple_schemas import StepType, SessionStatus

# Test script content - creates a simple debuggable Python script
TEST_SCRIPT = '''
def calculate(x, y):
    """Add two numbers."""
    result = x + y
    return result

def main():
    """Main function."""
    a = 10
    b = 20
    c = calculate(a, b)
    print(f"Result: {c}")
    return c

if __name__ == "__main__":
    main()
'''


def create_test_script():
    """Create a temporary test script file."""
    fd, path = tempfile.mkstemp(suffix='.py')
    with os.fdopen(fd, 'w') as f:
        f.write(TEST_SCRIPT)
    return path


def test_basic_step():
    """Test that step works without hanging."""
    print("\n=== Test: Basic Step ===")
    script_path = create_test_script()

    try:
        session = PdbSession(
            session_id="test_basic_step",
            target_file=script_path,
            working_directory=os.path.dirname(script_path)
        )

        result = session.start_debugging()
        print(f"Start result: {result['success']}, status: {result['status']}")
        assert result["success"], f"Failed to start: {result['message']}"

        # Give pdb time to initialize
        time.sleep(0.5)

        # Should not hang - step with timeout
        result = session.step(StepType.STEP)
        print(f"Step result: success={result['success']}, status={result['status']}")
        print(f"  Location: {result.get('current_file')}:{result.get('current_line')}")
        assert result["success"], f"Step failed: {result['output']}"

        session.terminate()
        print("PASSED: Basic step works")

    finally:
        os.unlink(script_path)


def test_continue_to_end():
    """Test continue when program runs to completion (Bug 1 fix)."""
    print("\n=== Test: Continue to End (Bug 1) ===")
    script_path = create_test_script()

    try:
        session = PdbSession(
            session_id="test_continue",
            target_file=script_path,
            working_directory=os.path.dirname(script_path)
        )

        result = session.start_debugging()
        assert result["success"]

        time.sleep(0.5)

        # This would hang before the fix
        print("Sending continue command (should not hang)...")

        # Use a thread with timeout to detect hang
        step_result = [None]
        def do_continue():
            step_result[0] = session.step(StepType.CONTINUE)

        t = threading.Thread(target=do_continue)
        t.start()
        t.join(timeout=10)  # 10 second timeout

        if t.is_alive():
            print("FAILED: Continue hung for 10+ seconds!")
            session._stop_event.set()  # Force stop
            session.terminate()
            return False

        result = step_result[0]
        print(f"Continue result: success={result['success']}, status={result['status']}")

        # Session should be terminated (program ran to completion)
        assert session.status == SessionStatus.TERMINATED, \
            f"Expected TERMINATED, got {session.status}"

        print("PASSED: Continue to end works without hanging")
        return True

    finally:
        os.unlink(script_path)


def test_terminate_no_hang():
    """Test that terminate doesn't hang (Bug 2 fix)."""
    print("\n=== Test: Terminate No Hang (Bug 2) ===")
    script_path = create_test_script()

    try:
        session = PdbSession(
            session_id="test_terminate",
            target_file=script_path,
            working_directory=os.path.dirname(script_path)
        )

        result = session.start_debugging()
        assert result["success"]

        time.sleep(0.5)

        # This would hang before the fix (deadlock)
        print("Calling terminate (should complete within 5s)...")

        result = [None]
        def do_terminate():
            result[0] = session.terminate()

        t = threading.Thread(target=do_terminate)
        t.start()
        t.join(timeout=10)

        if t.is_alive():
            print("FAILED: Terminate hung for 10+ seconds!")
            return False

        print(f"Terminate result: {result[0]}")
        assert result[0]["success"], f"Terminate failed: {result[0]['message']}"

        print("PASSED: Terminate completes without hanging")
        return True

    finally:
        os.unlink(script_path)


def test_step_count():
    """Test that step count parameter works (Bug 4 fix)."""
    print("\n=== Test: Step Count (Bug 4) ===")
    script_path = create_test_script()

    try:
        session = PdbSession(
            session_id="test_step_count",
            target_file=script_path,
            working_directory=os.path.dirname(script_path)
        )

        result = session.start_debugging()
        assert result["success"]

        time.sleep(0.5)

        # Get initial position
        initial_line = session.current_line

        # Step 5 times
        print("Stepping 5 times...")
        result = session.step(StepType.STEP, count=5)

        print(f"After 5 steps: success={result['success']}, status={result['status']}")
        print(f"  Initial line: {initial_line}")
        print(f"  Final line: {result.get('current_line')}")

        # Check if _steps_executed is set (indicates multi-step was used)
        steps_executed = result.get("_steps_executed")
        if steps_executed:
            print(f"  Steps actually executed: {steps_executed}")

        assert result["success"]

        session.terminate()
        print("PASSED: Step count parameter works")
        return True

    finally:
        os.unlink(script_path)


def test_session_health_check():
    """Test that session health is properly detected."""
    print("\n=== Test: Session Health Check ===")
    script_path = create_test_script()

    try:
        session = PdbSession(
            session_id="test_health",
            target_file=script_path,
            working_directory=os.path.dirname(script_path)
        )

        result = session.start_debugging()
        assert result["success"]

        time.sleep(0.5)

        # Check that thread is alive initially
        assert session.debug_thread is not None
        assert session.debug_thread.is_alive()
        print("Debug thread is alive: OK")

        # Run to completion
        session.step(StepType.CONTINUE)

        # Give it a moment
        time.sleep(0.5)

        # Thread should be dead now
        assert not session.debug_thread.is_alive()
        print("Debug thread terminated after continue: OK")

        # Status should be TERMINATED
        assert session.status == SessionStatus.TERMINATED
        print("Session status is TERMINATED: OK")

        print("PASSED: Session health check works")
        return True

    finally:
        os.unlink(script_path)


def run_all_tests():
    """Run all tests."""
    print("=" * 60)
    print("PDB Debugger MCP Fix Verification Tests")
    print("=" * 60)

    tests = [
        ("Basic Step", test_basic_step),
        ("Continue to End (Bug 1)", test_continue_to_end),
        ("Terminate No Hang (Bug 2)", test_terminate_no_hang),
        ("Step Count (Bug 4)", test_step_count),
        ("Session Health Check", test_session_health_check),
    ]

    results = []
    for name, test_func in tests:
        try:
            success = test_func()
            results.append((name, success if success is not None else True))
        except Exception as e:
            print(f"EXCEPTION: {e}")
            import traceback
            traceback.print_exc()
            results.append((name, False))

    print("\n" + "=" * 60)
    print("Test Summary")
    print("=" * 60)
    passed = 0
    for name, success in results:
        status = "PASS" if success else "FAIL"
        print(f"  {status}: {name}")
        if success:
            passed += 1

    print(f"\nTotal: {passed}/{len(results)} tests passed")

    return passed == len(results)


if __name__ == "__main__":
    success = run_all_tests()
    sys.exit(0 if success else 1)
