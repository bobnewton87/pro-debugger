"""Test script for verifying multiprocess debugging support.

Run with pro-debugger:
  pdb_start_session(
      target_file="tests.test_multiprocess_debug",
      working_directory="C:/Users/rober/.claude/servers/pro-debugger/pdb-rest-gateway",
      python_path=["C:/Users/rober/.claude/servers/pro-debugger/pdb-rest-gateway"],
      module=true
  )

Expected behavior:
1. Main process starts and prints "Main: starting"
2. Child process spawns via multiprocessing.Process
3. debugpy fires debugpyAttach event -> pdb_list_processes shows 2 processes
4. pdb_focus_process switches to child -> can inspect child variables
5. Child completes -> main continues
"""

import multiprocessing
import time
import os


def child_worker(data_in, result_out):
    """Function that runs in a child process."""
    pid = os.getpid()
    print(f"Child (PID={pid}): starting with data={data_in}")

    # Do some work
    total = 0
    for i in range(10):
        total += i * data_in  # <-- set breakpoint here to test child debugging
        time.sleep(0.1)

    result = total
    print(f"Child (PID={pid}): result={result}")
    result_out.put(result)


def main():
    print(f"Main (PID={os.getpid()}): starting")

    # Create a queue for results
    result_queue = multiprocessing.Queue()

    # Spawn child process
    p = multiprocessing.Process(
        target=child_worker,
        args=(42, result_queue)
    )
    print("Main: spawning child process...")
    p.start()  # <-- debugpyAttach event should fire here

    print(f"Main: child PID={p.pid}, waiting for result...")

    # Wait for result
    result = result_queue.get(timeout=30)
    print(f"Main: got result={result}")

    p.join(timeout=10)
    print("Main: child joined, done")


if __name__ == "__main__":
    main()
