"""
Tests that simulate the MCP subprocess context.

The key insight: MCP runs as a subprocess with piped stdin/stdout.
When sys.stdin.isatty() returns False, pdb may behave differently.

These tests verify pdb works in a non-terminal (piped) environment.
"""

import sys
import os
import subprocess
import json
import time
import threading
import queue
from io import StringIO
from pathlib import Path

# Add src to path
sys.path.insert(0, os.path.join(os.path.dirname(__file__), 'src'))


class TestPdbInPipedEnvironment:
    """Test pdb behavior when stdin/stdout are pipes (like MCP)."""

    def test_pdb_in_subprocess(self):
        """Run pdb in a subprocess with piped stdin/stdout - simulates MCP."""
        # Create a test script that uses pdb
        test_runner = Path(__file__).parent / "test_pdb_subprocess_runner.py"
        test_runner.write_text('''
import sys
import pdb
from io import StringIO
import queue
import threading
import time

# Simulate the MCP environment
print(f"isatty stdin: {sys.stdin.isatty()}", file=sys.stderr)
print(f"isatty stdout: {sys.stdout.isatty()}", file=sys.stderr)

# Create custom stdin that reads from a queue
command_queue = queue.Queue()
output_buffer = StringIO()

class QueueStdin:
    def __init__(self, q):
        self.q = q
        self.call_count = 0

    def readline(self):
        self.call_count += 1
        print(f"readline called (count={self.call_count})", file=sys.stderr)
        try:
            cmd = self.q.get(timeout=2.0)
            print(f"readline returning: {repr(cmd)}", file=sys.stderr)
            return cmd + "\\n"
        except queue.Empty:
            print("readline timeout, returning quit", file=sys.stderr)
            return "quit\\n"

stdin_handler = QueueStdin(command_queue)

# Create pdb with custom I/O
debugger = pdb.Pdb(stdin=stdin_handler, stdout=output_buffer)
print(f"pdb created, use_rawinput={debugger.use_rawinput}", file=sys.stderr)

# Queue some commands
command_queue.put("step")
command_queue.put("quit")

# Code to debug
code = compile("x = 1\\ny = 2\\nz = x + y", "<test>", "exec")

# Run pdb
print("Calling pdb.run()...", file=sys.stderr)
try:
    debugger.run(code)
except SystemExit:
    pass
print("pdb.run() returned", file=sys.stderr)

# Check results
output_buffer.seek(0)
output = output_buffer.read()
print(f"Output buffer ({len(output)} chars):", file=sys.stderr)
print(output, file=sys.stderr)

print(f"readline call count: {stdin_handler.call_count}", file=sys.stderr)

# Return success/failure
if stdin_handler.call_count > 0 and len(output) > 0:
    print("SUCCESS", file=sys.stderr)
    sys.exit(0)
else:
    print("FAILURE - pdb did not interact", file=sys.stderr)
    sys.exit(1)
''')

        try:
            # Run as subprocess with piped stdin/stdout (like MCP does)
            result = subprocess.run(
                [sys.executable, str(test_runner)],
                capture_output=True,
                text=True,
                timeout=10
            )

            print(f"[DEBUG] Return code: {result.returncode}")
            print(f"[DEBUG] Stderr:\n{result.stderr}")
            print(f"[DEBUG] Stdout:\n{result.stdout}")

            if result.returncode == 0:
                print("[PASS] test_pdb_in_subprocess")
            else:
                print("[FAIL] test_pdb_in_subprocess - pdb didn't interact in subprocess")
                raise AssertionError("pdb didn't work in piped subprocess environment")

        finally:
            test_runner.unlink()

    def test_pdb_with_set_trace(self):
        """Test using set_trace() instead of run() in subprocess."""
        test_runner = Path(__file__).parent / "test_pdb_settrace_runner.py"
        test_runner.write_text('''
import sys
import pdb
from io import StringIO
import queue

print(f"isatty: stdin={sys.stdin.isatty()}, stdout={sys.stdout.isatty()}", file=sys.stderr)

command_queue = queue.Queue()
output_buffer = StringIO()

class QueueStdin:
    def __init__(self, q):
        self.q = q
        self.call_count = 0

    def readline(self):
        self.call_count += 1
        print(f"readline #{self.call_count}", file=sys.stderr)
        try:
            cmd = self.q.get(timeout=2.0)
            return cmd + "\\n"
        except queue.Empty:
            return "quit\\n"

stdin_handler = QueueStdin(command_queue)
debugger = pdb.Pdb(stdin=stdin_handler, stdout=output_buffer)

# Pre-queue commands
command_queue.put("n")  # next
command_queue.put("n")  # next
command_queue.put("c")  # continue

# Use runcall instead of run - this might work better
def target_func():
    x = 1
    y = 2
    z = x + y
    return z

print("Calling runcall...", file=sys.stderr)
try:
    result = debugger.runcall(target_func)
    print(f"runcall returned: {result}", file=sys.stderr)
except SystemExit:
    pass

output_buffer.seek(0)
output = output_buffer.read()
print(f"Output ({len(output)} chars): {output[:200]}", file=sys.stderr)
print(f"readline calls: {stdin_handler.call_count}", file=sys.stderr)

if stdin_handler.call_count > 0:
    print("SUCCESS")
    sys.exit(0)
else:
    print("FAILURE")
    sys.exit(1)
''')

        try:
            result = subprocess.run(
                [sys.executable, str(test_runner)],
                capture_output=True,
                text=True,
                timeout=10
            )

            print(f"[DEBUG] Return code: {result.returncode}")
            print(f"[DEBUG] Stderr:\n{result.stderr}")

            if result.returncode == 0:
                print("[PASS] test_pdb_with_set_trace")
            else:
                print("[FAIL] test_pdb_with_set_trace")
                raise AssertionError("runcall didn't work either")

        finally:
            test_runner.unlink()

    def test_pdb_run_with_initial_commands(self):
        """Test if pre-queuing commands before run() helps."""
        test_runner = Path(__file__).parent / "test_pdb_prequeue_runner.py"
        test_runner.write_text('''
import sys
import pdb
from io import StringIO
import queue

command_queue = queue.Queue()
output_buffer = StringIO()

class QueueStdin:
    def __init__(self, q):
        self.q = q
        self.call_count = 0

    def readline(self):
        self.call_count += 1
        print(f"readline #{self.call_count}", file=sys.stderr)
        try:
            cmd = self.q.get(timeout=2.0)
            print(f"returning: {repr(cmd)}", file=sys.stderr)
            return cmd + "\\n"
        except queue.Empty:
            print("timeout!", file=sys.stderr)
            return "quit\\n"

stdin_handler = QueueStdin(command_queue)
debugger = pdb.Pdb(stdin=stdin_handler, stdout=output_buffer)

# Pre-queue a step command BEFORE calling run
command_queue.put("step")
command_queue.put("step")
command_queue.put("quit")

code = compile("x = 1\\ny = 2", "<test>", "exec")

# Check debugger state before run
print(f"Before run: stopframe={debugger.stopframe}, quitting={debugger.quitting}", file=sys.stderr)

print("Calling run...", file=sys.stderr)
try:
    debugger.run(code)
except (SystemExit, Exception) as e:
    print(f"Exception: {e}", file=sys.stderr)

print(f"readline calls: {stdin_handler.call_count}", file=sys.stderr)
output_buffer.seek(0)
print(f"Output: {output_buffer.read()}", file=sys.stderr)

sys.exit(0 if stdin_handler.call_count > 0 else 1)
''')

        try:
            result = subprocess.run(
                [sys.executable, str(test_runner)],
                capture_output=True,
                text=True,
                timeout=10
            )

            print(f"[DEBUG] Return code: {result.returncode}")
            print(f"[DEBUG] Stderr:\n{result.stderr}")

            if result.returncode == 0:
                print("[PASS] test_pdb_run_with_initial_commands")
            else:
                print("[FAIL] test_pdb_run_with_initial_commands")
                # Don't raise - this is exploratory

        finally:
            test_runner.unlink()

    def test_bdb_trace_directly(self):
        """Test if we can use bdb's tracing directly without full pdb."""
        test_runner = Path(__file__).parent / "test_bdb_trace_runner.py"
        test_runner.write_text('''
import sys
import bdb
from io import StringIO

print(f"isatty: {sys.stdin.isatty()}", file=sys.stderr)

class SimpleDebugger(bdb.Bdb):
    def __init__(self):
        super().__init__()
        self.lines_hit = []
        self.stop_count = 0

    def user_line(self, frame):
        """Called when execution stops at a line."""
        self.lines_hit.append(frame.f_lineno)
        self.stop_count += 1
        print(f"user_line: {frame.f_code.co_filename}:{frame.f_lineno}", file=sys.stderr)
        # Don't call interaction - just continue
        # This tests if tracing works at all
        if self.stop_count >= 3:
            self.set_continue()  # Stop after 3 lines

debugger = SimpleDebugger()
code = compile("x = 1\\ny = 2\\nz = 3\\nw = 4", "<test>", "exec")

print("Running with bdb trace...", file=sys.stderr)
debugger.run(code)
print(f"Lines hit: {debugger.lines_hit}", file=sys.stderr)
print(f"Stop count: {debugger.stop_count}", file=sys.stderr)

if debugger.stop_count > 0:
    print("SUCCESS - bdb tracing works!")
    sys.exit(0)
else:
    print("FAILURE - bdb tracing not working")
    sys.exit(1)
''')

        try:
            result = subprocess.run(
                [sys.executable, str(test_runner)],
                capture_output=True,
                text=True,
                timeout=10
            )

            print(f"[DEBUG] Return code: {result.returncode}")
            print(f"[DEBUG] Stderr:\n{result.stderr}")

            if result.returncode == 0:
                print("[PASS] test_bdb_trace_directly")
            else:
                print("[FAIL] test_bdb_trace_directly")
                raise AssertionError("Even basic bdb tracing doesn't work!")

        finally:
            test_runner.unlink()


class TestMCPServerDirect:
    """Test by actually calling the MCP server code."""

    def test_session_manager_in_simulated_mcp(self):
        """Simulate MCP environment and test session manager."""
        # Save original stdin/stdout
        original_stdin = sys.stdin
        original_stdout = sys.stdout

        try:
            # Replace with pipes to simulate MCP
            read_pipe, write_pipe = os.pipe()
            sys.stdin = os.fdopen(read_pipe, 'r')
            # Keep stdout for debugging but note it's now "piped"

            print(f"[DEBUG] After pipe setup - isatty: {sys.stdin.isatty()}", file=sys.stderr)

            # Now import and use session manager
            from pdb_gateway.core.session_manager import SessionManager
            from pdb_gateway.schemas.simple_schemas import StepType

            # Create test script
            test_script = Path(__file__).parent / "test_mcp_target.py"
            test_script.write_text("x = 1\ny = 2\nz = x + y\nprint(z)\n")

            try:
                session_manager = SessionManager()

                result = session_manager.create_session(
                    target_file=str(test_script),
                    working_directory=str(test_script.parent),
                    module=False
                )
                session_id = result["session_id"]
                print(f"[DEBUG] Session created: {session_id}", file=sys.stderr)

                session = session_manager.get_session(session_id)
                debug_result = session.start_debugging()
                print(f"[DEBUG] start_debugging: {debug_result}", file=sys.stderr)

                # Give thread time
                time.sleep(0.5)

                # Check buffer
                output = session._get_all_output()
                print(f"[DEBUG] Buffer before step ({len(output)} chars):", file=sys.stderr)
                print(output[:500], file=sys.stderr)

                # Try step
                step_result = session.step(StepType.STEP)
                print(f"[DEBUG] step result: {step_result}", file=sys.stderr)

                output = session._get_all_output()
                print(f"[DEBUG] Buffer after step ({len(output)} chars):", file=sys.stderr)

                session_manager.terminate_session(session_id)

                if step_result.get("current_line") is not None:
                    print("[PASS] test_session_manager_in_simulated_mcp")
                else:
                    print("[FAIL] test_session_manager_in_simulated_mcp - no current_line")
                    # Don't raise - exploratory

            finally:
                test_script.unlink()

        finally:
            # Restore stdin/stdout
            sys.stdin.close()
            os.close(write_pipe)
            sys.stdin = original_stdin
            sys.stdout = original_stdout


def run_all_tests():
    """Run all MCP context tests."""
    print("=" * 60)
    print("MCP Context Tests - Testing pdb in piped subprocess environment")
    print("=" * 60)

    test_classes = [
        TestPdbInPipedEnvironment(),
        TestMCPServerDirect(),
    ]

    for test_class in test_classes:
        class_name = test_class.__class__.__name__
        print(f"\n--- {class_name} ---")

        for method_name in dir(test_class):
            if method_name.startswith("test_"):
                print(f"\nRunning {method_name}...")
                try:
                    getattr(test_class, method_name)()
                except Exception as e:
                    print(f"[ERROR] {method_name}: {e}")
                    import traceback
                    traceback.print_exc()

    print("\n" + "=" * 60)
    print("MCP Context Tests Complete")
    print("=" * 60)


if __name__ == "__main__":
    run_all_tests()
