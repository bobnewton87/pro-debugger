"""Unit tests for pdb_session.py to debug MCP issues."""

import sys
import os
import time
import threading
import queue
from io import StringIO
from pathlib import Path

# Add src to path
sys.path.insert(0, os.path.join(os.path.dirname(__file__), 'src'))

from pdb_gateway.core.pdb_session import PdbSession
from pdb_gateway.schemas.simple_schemas import SessionStatus, StepType


class TestStringIOBuffer:
    """Test that StringIO buffer works as expected."""

    def test_basic_write_read(self):
        """Test basic StringIO write and read."""
        buf = StringIO()
        buf.write("Hello World")
        buf.seek(0)
        content = buf.read()
        assert content == "Hello World", f"Expected 'Hello World', got '{content}'"
        print("[PASS] test_basic_write_read")

    def test_position_tracking(self):
        """Test position tracking with seek."""
        buf = StringIO()
        buf.write("First line\n")
        pos1 = buf.tell()
        buf.write("Second line\n")
        pos2 = buf.tell()

        # Read from pos1
        buf.seek(pos1)
        content = buf.read(pos2 - pos1)
        assert content == "Second line\n", f"Expected 'Second line\\n', got '{content}'"
        print("[PASS] test_position_tracking")

    def test_seek_to_end(self):
        """Test seeking to end."""
        buf = StringIO()
        buf.write("Some content")

        # Seek to end
        buf.seek(0, 2)
        end_pos = buf.tell()
        assert end_pos == 12, f"Expected position 12, got {end_pos}"
        print("[PASS] test_seek_to_end")

    def test_write_from_thread(self):
        """Test writing to StringIO from another thread."""
        buf = StringIO()

        def writer():
            for i in range(5):
                buf.write(f"Line {i}\n")
                time.sleep(0.01)

        t = threading.Thread(target=writer)
        t.start()
        t.join()

        buf.seek(0)
        content = buf.read()
        assert "Line 0" in content, f"Missing Line 0 in '{content}'"
        assert "Line 4" in content, f"Missing Line 4 in '{content}'"
        print("[PASS] test_write_from_thread")


class TestPdbSessionBufferMethods:
    """Test PdbSession buffer handling methods."""

    def test_mark_and_get_output(self):
        """Test _mark_output_position and _get_recent_output."""
        # Create a minimal session (won't start debugging)
        session = PdbSession(
            session_id="test-123",
            target_file="dummy.py",
            working_directory=os.getcwd()
        )

        # Write some initial content
        session.output_buffer.write("Initial content\n")

        # Mark position
        session._mark_output_position()
        marked_pos = session._last_output_position

        # Write more content
        session.output_buffer.write("New content after mark\n")

        # Get recent output (should only get content after mark)
        recent = session._get_recent_output()

        assert "New content after mark" in recent, f"Expected new content, got '{recent}'"
        assert "Initial content" not in recent, f"Should not contain initial content, got '{recent}'"
        print("[PASS] test_mark_and_get_output")

    def test_get_all_output(self):
        """Test _get_all_output returns everything."""
        session = PdbSession(
            session_id="test-456",
            target_file="dummy.py",
            working_directory=os.getcwd()
        )

        session.output_buffer.write("First\n")
        session.output_buffer.write("Second\n")
        session.output_buffer.write("Third\n")

        all_output = session._get_all_output()

        assert "First" in all_output, f"Missing First in '{all_output}'"
        assert "Second" in all_output, f"Missing Second in '{all_output}'"
        assert "Third" in all_output, f"Missing Third in '{all_output}'"
        print("[PASS] test_get_all_output")


class TestQueueStdin:
    """Test the QueueStdin handler."""

    def test_queue_stdin_returns_command(self):
        """Test that QueueStdin returns commands from queue."""
        session = PdbSession(
            session_id="test-789",
            target_file="dummy.py",
            working_directory=os.getcwd()
        )

        stdin_handler = session._create_stdin_handler()

        # Put a command in the queue
        session.command_queue.put("test_command")

        # Read from stdin handler (should return command + newline)
        result = stdin_handler.readline()

        assert result == "test_command\n", f"Expected 'test_command\\n', got '{result}'"
        print("[PASS] test_queue_stdin_returns_command")

    def test_queue_stdin_blocks_until_command(self):
        """Test that QueueStdin blocks until command is available."""
        session = PdbSession(
            session_id="test-abc",
            target_file="dummy.py",
            working_directory=os.getcwd()
        )

        stdin_handler = session._create_stdin_handler()
        result_holder = [None]

        def reader():
            result_holder[0] = stdin_handler.readline()

        # Start reader thread
        t = threading.Thread(target=reader)
        t.start()

        # Wait a bit, then put command
        time.sleep(0.2)
        assert result_holder[0] is None, "Should still be blocking"

        session.command_queue.put("delayed_command")
        t.join(timeout=2.0)

        assert result_holder[0] == "delayed_command\n", f"Expected 'delayed_command\\n', got '{result_holder[0]}'"
        print("[PASS] test_queue_stdin_blocks_until_command")


class TestPdbInstance:
    """Test actual pdb.Pdb instance with our custom I/O."""

    def test_pdb_writes_to_custom_stdout(self):
        """Test that pdb.Pdb writes to our custom stdout."""
        import pdb

        output_buffer = StringIO()
        command_queue = queue.Queue()

        class SimpleStdin:
            def readline(self):
                try:
                    cmd = command_queue.get(timeout=1.0)
                    return cmd + '\n'
                except queue.Empty:
                    return 'quit\n'

        # Create pdb with custom I/O
        debugger = pdb.Pdb(stdin=SimpleStdin(), stdout=output_buffer)

        # Put quit command so it exits immediately
        command_queue.put("quit")

        # Run a simple expression
        try:
            debugger.run("x = 1")
        except SystemExit:
            pass  # pdb raises SystemExit on quit
        except BdbQuit:
            pass

        # Check if pdb wrote anything to our buffer
        output_buffer.seek(0)
        content = output_buffer.read()

        print(f"[DEBUG] pdb output: '{content}'")

        # pdb should have written SOMETHING
        assert len(content) > 0, f"pdb didn't write anything to stdout! Content: '{content}'"
        print("[PASS] test_pdb_writes_to_custom_stdout")

    def test_pdb_pauses_and_resumes(self):
        """Test that pdb pauses for input and resumes when we send commands."""
        import pdb
        from bdb import BdbQuit

        output_buffer = StringIO()
        command_queue = queue.Queue()

        class TestStdin:
            def __init__(self):
                self.call_count = 0

            def readline(self):
                self.call_count += 1
                try:
                    cmd = command_queue.get(timeout=2.0)
                    print(f"[DEBUG] stdin returning: '{cmd}'")
                    return cmd + '\n'
                except queue.Empty:
                    print("[DEBUG] stdin timeout, returning quit")
                    return 'quit\n'

        stdin_handler = TestStdin()
        debugger = pdb.Pdb(stdin=stdin_handler, stdout=output_buffer)

        # Code to debug
        code = compile("x = 1\ny = 2\nz = x + y", "<test>", "exec")

        # Run in thread
        debug_complete = threading.Event()

        def run_debugger():
            try:
                debugger.run(code)
            except (SystemExit, BdbQuit):
                pass
            finally:
                debug_complete.set()

        t = threading.Thread(target=run_debugger)
        t.start()

        # Wait for pdb to pause (it should call readline for first command)
        time.sleep(0.5)

        # Check output so far
        output_buffer.seek(0)
        initial_output = output_buffer.read()
        print(f"[DEBUG] Initial pdb output: '{initial_output}'")

        # Send step command
        command_queue.put("step")
        time.sleep(0.3)

        # Send another step
        command_queue.put("step")
        time.sleep(0.3)

        # Send quit
        command_queue.put("quit")

        # Wait for completion
        debug_complete.wait(timeout=5.0)
        t.join(timeout=2.0)

        # Check final output
        output_buffer.seek(0)
        final_output = output_buffer.read()
        print(f"[DEBUG] Final pdb output: '{final_output}'")

        assert stdin_handler.call_count >= 1, f"stdin.readline() should have been called at least once, was called {stdin_handler.call_count} times"
        assert len(final_output) > 0, "pdb should have produced some output"
        print("[PASS] test_pdb_pauses_and_resumes")


class TestPdbSessionIntegration:
    """Integration tests for PdbSession."""

    def test_session_starts_and_runs(self):
        """Test that a session can start debugging a simple script."""
        # Create test script
        test_script = Path(__file__).parent / "test_target_script.py"
        test_script.write_text("x = 1\ny = 2\nprint(x + y)\n")

        try:
            session = PdbSession(
                session_id="integration-test",
                target_file=str(test_script),
                working_directory=str(test_script.parent)
            )

            # Start debugging
            result = session.start_debugging()
            print(f"[DEBUG] start_debugging result: {result}")

            assert result["success"], f"start_debugging failed: {result}"

            # Give thread time to start
            time.sleep(0.5)

            # Check status
            assert session.status == SessionStatus.PAUSED, f"Expected PAUSED, got {session.status}"

            # Check if there's any output
            all_output = session._get_all_output()
            print(f"[DEBUG] Session output after start: '{all_output}'")

            # Step
            step_result = session.step(StepType.STEP)
            print(f"[DEBUG] step result: {step_result}")

            # Check output again
            all_output = session._get_all_output()
            print(f"[DEBUG] Session output after step: '{all_output}'")

            # Terminate
            session.terminate()

            print("[PASS] test_session_starts_and_runs")

        finally:
            if test_script.exists():
                test_script.unlink()


class TestMCPScenario:
    """Test the exact scenario that fails in MCP."""

    def test_warp_drive_script(self):
        """Test with the exact script and params used in MCP."""
        target_file = "C:/WarpDriveWealth/debug_simple_test.py"
        working_dir = "C:/WarpDriveWealth"

        # Check file exists
        if not Path(target_file).exists():
            print(f"[SKIP] Test file not found: {target_file}")
            return

        session = PdbSession(
            session_id="mcp-scenario-test",
            target_file=target_file,
            working_directory=working_dir,
            module=False
        )

        print(f"[DEBUG] Session created")
        print(f"[DEBUG] target_file: {session.target_file}")
        print(f"[DEBUG] working_directory: {session.working_directory}")
        print(f"[DEBUG] module: {session.module}")

        # Start debugging
        result = session.start_debugging()
        print(f"[DEBUG] start_debugging result: {result}")

        # Give thread time to start
        time.sleep(1.0)

        # Check status
        print(f"[DEBUG] Session status: {session.status}")

        # Check buffer content BEFORE any step
        all_output_before = session._get_all_output()
        print(f"[DEBUG] Buffer content before step ({len(all_output_before)} chars):")
        print(f"'{all_output_before}'")

        if session.status == SessionStatus.TERMINATED:
            print("[WARN] Session already terminated before step!")
            # Check if there's an error in the output
            if "error" in all_output_before.lower() or "exception" in all_output_before.lower():
                print("[ERROR] Found error in output")
            return

        # Step
        step_result = session.step(StepType.STEP)
        print(f"[DEBUG] step result: {step_result}")

        # Check buffer content after step
        all_output_after = session._get_all_output()
        print(f"[DEBUG] Buffer content after step ({len(all_output_after)} chars):")
        print(f"'{all_output_after}'")

        # Verify we got output
        assert step_result.get("current_line") is not None, "current_line should not be None"
        assert len(step_result.get("output", "")) > 0 or len(all_output_after) > 0, "Should have some output"

        # Terminate
        session.terminate()

        print("[PASS] test_warp_drive_script")

    def test_no_delay_after_start(self):
        """Test calling step immediately after start (like MCP does)."""
        target_file = "C:/WarpDriveWealth/debug_simple_test.py"
        working_dir = "C:/WarpDriveWealth"

        if not Path(target_file).exists():
            print(f"[SKIP] Test file not found: {target_file}")
            return

        session = PdbSession(
            session_id="no-delay-test",
            target_file=target_file,
            working_directory=working_dir,
            module=False
        )

        # Start debugging
        result = session.start_debugging()
        print(f"[DEBUG] start_debugging result: {result}")

        # NO DELAY - immediately step (this is what MCP does)
        print(f"[DEBUG] Calling step immediately (no delay)")
        print(f"[DEBUG] Status before step: {session.status}")

        step_result = session.step(StepType.STEP)
        print(f"[DEBUG] step result: {step_result}")
        print(f"[DEBUG] Status after step: {session.status}")

        # Check buffer
        all_output = session._get_all_output()
        print(f"[DEBUG] Buffer ({len(all_output)} chars): '{all_output[:500]}'")

        # Terminate
        session.terminate()

        # The test - did we get valid results?
        if step_result.get("status") == "terminated" and len(all_output) == 0:
            print("[FAIL] Session terminated with empty buffer - timing issue!")
            raise AssertionError("Timing issue - pdb didn't start before step was called")

        print("[PASS] test_no_delay_after_start")

    def test_async_like_mcp(self):
        """Test with asyncio like MCP server does."""
        import asyncio

        async def simulate_mcp():
            target_file = "C:/WarpDriveWealth/debug_simple_test.py"
            working_dir = "C:/WarpDriveWealth"

            if not Path(target_file).exists():
                print(f"[SKIP] Test file not found: {target_file}")
                return True

            # Simulate MCP's SessionManager
            from pdb_gateway.core.session_manager import SessionManager
            session_manager = SessionManager()

            # Simulate _start_session
            result = session_manager.create_session(
                target_file=target_file,
                working_directory=working_dir,
                module=False
            )
            session_id = result["session_id"]
            print(f"[DEBUG] Created session: {session_id}")

            session = session_manager.get_session(session_id)
            debug_result = session.start_debugging()
            print(f"[DEBUG] start_debugging: {debug_result}")

            # Simulate returning to Claude Code, then another request coming in
            # (in real MCP, there might be other async tasks running)
            await asyncio.sleep(0)  # Yield to event loop

            # Simulate _step (separate request)
            session2 = session_manager.get_session(session_id)
            print(f"[DEBUG] Got session for step: {session2 is not None}")
            print(f"[DEBUG] Session status: {session2.status}")

            step_result = session2.step(StepType.STEP)
            print(f"[DEBUG] step result: {step_result}")

            # Check buffer
            all_output = session2._get_all_output()
            print(f"[DEBUG] Buffer ({len(all_output)} chars)")

            session_manager.terminate_session(session_id)

            if step_result.get("status") == "terminated" and len(all_output) == 0:
                return False
            return True

        # Run the async test
        result = asyncio.run(simulate_mcp())
        if not result:
            raise AssertionError("Async MCP simulation failed")

        print("[PASS] test_async_like_mcp")


def run_all_tests():
    """Run all tests."""
    print("=" * 60)
    print("Running PDB Session Unit Tests")
    print("=" * 60)

    # Import BdbQuit for exception handling
    try:
        from bdb import BdbQuit
    except ImportError:
        pass

    test_classes = [
        TestStringIOBuffer(),
        TestPdbSessionBufferMethods(),
        TestQueueStdin(),
        TestPdbInstance(),
        TestPdbSessionIntegration(),
        TestMCPScenario(),
    ]

    failed = []

    for test_class in test_classes:
        class_name = test_class.__class__.__name__
        print(f"\n--- {class_name} ---")

        for method_name in dir(test_class):
            if method_name.startswith("test_"):
                try:
                    getattr(test_class, method_name)()
                except Exception as e:
                    print(f"[FAIL] {method_name}: {e}")
                    import traceback
                    traceback.print_exc()
                    failed.append(f"{class_name}.{method_name}")

    print("\n" + "=" * 60)
    if failed:
        print(f"FAILED: {len(failed)} tests")
        for f in failed:
            print(f"  - {f}")
        return 1
    else:
        print("ALL TESTS PASSED!")
        return 0


if __name__ == "__main__":
    sys.exit(run_all_tests())
