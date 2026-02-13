"""Test script for verifying Manager() subprocess debugging.

This tests the specific pattern that blocked us: multiprocessing.Manager()
spawns a SyncManager server process. With subProcess:true, debugpy should
detect and attach to this child.

Run with pro-debugger:
  pdb_start_session(
      target_file="tests.test_manager_debug",
      working_directory="C:/Users/rober/.claude/servers/pro-debugger/pdb-rest-gateway",
      python_path=["C:/Users/rober/.claude/servers/pro-debugger/pdb-rest-gateway"],
      module=true
  )
"""

import multiprocessing
import os
import time


def main():
    print(f"Main (PID={os.getpid()}): starting Manager test")

    # Create a Manager - this spawns a SyncManager child process
    manager = multiprocessing.Manager()  # <-- debugpyAttach should fire here
    print(f"Main: Manager created")

    # Use manager to create shared objects
    shared_dict = manager.dict()
    shared_list = manager.list()

    print(f"Main: created shared dict and list")

    # Put some data in
    shared_dict["key1"] = "value1"
    shared_dict["key2"] = 42
    shared_list.append("item1")
    shared_list.append("item2")

    print(f"Main: shared_dict = {dict(shared_dict)}")
    print(f"Main: shared_list = {list(shared_list)}")

    # Clean up
    manager.shutdown()
    print("Main: Manager shut down, done")


if __name__ == "__main__":
    main()
