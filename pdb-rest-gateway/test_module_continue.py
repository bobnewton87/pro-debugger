#!/usr/bin/env python3
"""
Test continue in MODULE mode - this is how the user typically runs it.
"""

import sys
import os
import time

sys.path.insert(0, os.path.join(os.path.dirname(__file__), 'src'))

from pdb_gateway.core.pdb_session import PdbSession
from pdb_gateway.schemas.simple_schemas import StepType

# Create a test module package
def setup_test_module():
    """Create a test module structure."""
    pkg_dir = os.path.join(os.path.dirname(__file__), 'test_pkg')
    os.makedirs(pkg_dir, exist_ok=True)

    # __init__.py
    with open(os.path.join(pkg_dir, '__init__.py'), 'w') as f:
        f.write('')

    # test_module.py
    with open(os.path.join(pkg_dir, 'test_module.py'), 'w') as f:
        f.write('''
import time

def main():
    print("Module started!")
    for i in range(3):
        print(f"  step {i}")
        time.sleep(0.1)
    print("Module done!")
    return "success"

if __name__ == "__main__":
    result = main()
    print(f"Result: {result}")
''')

    return pkg_dir

def main():
    print("=" * 60)
    print("MODULE MODE CONTINUE TEST")
    print("=" * 60)

    pkg_dir = setup_test_module()
    working_dir = os.path.dirname(__file__)

    # Create session in MODULE mode
    session = PdbSession(
        session_id="test-module-001",
        target_file="test_pkg.test_module",  # module path, not file path
        working_directory=working_dir,
        python_path=[working_dir],  # So it can find test_pkg
        module=True  # THIS IS THE KEY
    )

    print(f"\n[1] Starting MODULE mode session...")
    print(f"    Target: test_pkg.test_module")
    print(f"    Working dir: {working_dir}")
    print(f"    Python path: {session.python_path}")

    result = session.start_debugging()
    print(f"    Status: {result['status']}")
    print(f"    Success: {result['success']}")
    if not result['success']:
        print(f"    Error: {result.get('message')}")
        return

    time.sleep(0.5)

    print(f"\n[2] Initial state:")
    print(f"    Session status: {session.status.value}")
    print(f"    pdb_ready_event: {session._pdb_ready_event.is_set()}")
    print(f"    Debug thread: {session.debug_thread.is_alive()}")
    print(f"    Output:\n{session.tail(10)}")

    # Try next
    print(f"\n[3] Testing 'next'...")
    result = session.step(StepType.NEXT)
    print(f"    Result: {result.get('status')}")

    time.sleep(0.3)
    status = session.get_status()
    print(f"    Polled: {status['status']}")

    # Try continue with monitoring
    print(f"\n[4] Testing 'continue' in module mode...")
    print(f"    pdb_ready before: {session._pdb_ready_event.is_set()}")

    import threading
    def monitor():
        for i in range(15):
            time.sleep(1)
            print(f"    [monitor {i}s] status={session.status.value}, "
                  f"pdb_ready={session._pdb_ready_event.is_set()}, "
                  f"thread_alive={session.debug_thread.is_alive()}")
            if session.status.value in ('terminated', 'error'):
                break

    monitor_thread = threading.Thread(target=monitor, daemon=True)
    monitor_thread.start()

    start = time.time()
    result = session.step(StepType.CONTINUE)
    elapsed = time.time() - start

    print(f"\n    Continue returned in {elapsed:.2f}s")
    print(f"    Result: {result}")

    # Poll
    print(f"\n[5] Polling...")
    for i in range(5):
        time.sleep(0.5)
        status = session.get_status()
        print(f"    Poll {i}: {status['status']}")
        if status['status'] == 'terminated':
            break

    print(f"\n[6] Final output:\n{session.tail(30)}")

    # Cleanup
    session.terminate()

    import shutil
    shutil.rmtree(pkg_dir, ignore_errors=True)

    print("\nDone.")

if __name__ == "__main__":
    main()
