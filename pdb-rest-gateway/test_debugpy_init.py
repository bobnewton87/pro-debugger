#!/usr/bin/env python3
"""Comprehensive tests for debugpy DAP initialization.

These tests are designed to isolate and identify issues with:
1. DAP message encoding/decoding
2. debugpy adapter communication
3. Initialize/launch sequence
4. Response handling
"""

import json
import os
import subprocess
import sys
import threading
import time
import unittest
from pathlib import Path

# Add src to path
sys.path.insert(0, os.path.join(os.path.dirname(__file__), 'src'))

from pdb_gateway.core.debugpy_session import DebugpySession, DAP, DebugEvent
from pdb_gateway.schemas.simple_schemas import SessionStatus, StepType


class TestDAPProtocol(unittest.TestCase):
    """Test the DAP message encoding/decoding."""

    def setUp(self):
        self.dap = DAP()

    def test_encode_message(self):
        """Test DAP message encoding with Content-Length header."""
        msg = {"type": "request", "command": "initialize", "seq": 1}
        encoded = self.dap.encode_message(msg)

        # Should have Content-Length header
        self.assertIn(b"Content-Length:", encoded)
        self.assertIn(b"\r\n\r\n", encoded)

        # Extract and verify content
        parts = encoded.split(b"\r\n\r\n")
        header = parts[0].decode()
        body = parts[1]

        # Verify content length matches
        length = int(header.split(":")[1].strip())
        self.assertEqual(length, len(body))

        # Verify JSON body
        parsed = json.loads(body)
        self.assertEqual(parsed["command"], "initialize")

    def test_make_request(self):
        """Test creating DAP requests with auto-incrementing seq."""
        seq1, data1 = self.dap.make_request("initialize", {"clientID": "test"})
        seq2, data2 = self.dap.make_request("launch", {"program": "test.py"})

        self.assertEqual(seq1, 1)
        self.assertEqual(seq2, 2)

        # Verify both are valid DAP messages
        for data in [data1, data2]:
            self.assertIn(b"Content-Length:", data)

    def test_parse_single_message(self):
        """Test parsing a single DAP message."""
        msg = {"type": "response", "command": "initialize", "success": True, "request_seq": 1}
        encoded = self.dap.encode_message(msg)

        parsed = self.dap.parse_messages(encoded)
        self.assertEqual(len(parsed), 1)
        self.assertEqual(parsed[0]["command"], "initialize")
        self.assertTrue(parsed[0]["success"])

    def test_parse_multiple_messages(self):
        """Test parsing multiple concatenated DAP messages."""
        msg1 = {"type": "event", "event": "output", "body": {"output": "hello"}}
        msg2 = {"type": "response", "command": "initialize", "success": True}

        combined = self.dap.encode_message(msg1) + self.dap.encode_message(msg2)
        parsed = self.dap.parse_messages(combined)

        self.assertEqual(len(parsed), 2)
        self.assertEqual(parsed[0]["event"], "output")
        self.assertEqual(parsed[1]["command"], "initialize")

    def test_parse_incomplete_message(self):
        """Test parsing truncated message returns empty."""
        msg = {"type": "response", "command": "test"}
        encoded = self.dap.encode_message(msg)

        # Truncate the body
        truncated = encoded[:len(encoded) - 5]
        parsed = self.dap.parse_messages(truncated)

        self.assertEqual(len(parsed), 0)


class TestDebugpyAdapterRaw(unittest.TestCase):
    """Test raw communication with debugpy adapter."""

    def test_adapter_starts(self):
        """Test that debugpy adapter process starts successfully."""
        proc = subprocess.Popen(
            [sys.executable, "-m", "debugpy.adapter"],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
        )

        # Give it a moment to start
        time.sleep(0.5)

        # Should still be running
        self.assertIsNone(proc.poll(), "Adapter process died unexpectedly")

        # Clean up
        proc.terminate()
        proc.wait(timeout=5)

    def test_adapter_responds_to_initialize(self):
        """Test that adapter responds to initialize request."""
        proc = subprocess.Popen(
            [sys.executable, "-m", "debugpy.adapter"],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
        )

        try:
            dap = DAP()

            # Send initialize request
            _, init_msg = dap.make_request("initialize", {
                "clientID": "test",
                "clientName": "Test Client",
                "adapterID": "debugpy",
                "pathFormat": "path",
                "linesStartAt1": True,
                "columnsStartAt1": True,
            })

            proc.stdin.write(init_msg)
            proc.stdin.flush()

            # Read multiple messages until we find initialize response
            messages = []
            timeout = 5.0
            start_time = time.time()

            def read_one_message():
                """Read one DAP message from stdout."""
                header = b""
                while b"\r\n\r\n" not in header:
                    byte = proc.stdout.read(1)
                    if not byte:
                        return None
                    header += byte

                for line in header.decode().split('\r\n'):
                    if line.lower().startswith('content-length:'):
                        length = int(line.split(':')[1].strip())
                        body = proc.stdout.read(length)
                        try:
                            return json.loads(body.decode())
                        except:
                            return None
                return None

            # Keep reading messages until we find initialize response or timeout
            init_response = None
            while time.time() - start_time < timeout and init_response is None:
                # Read in a thread with short timeout to avoid blocking forever
                result = [None]
                def read_msg():
                    result[0] = read_one_message()

                reader = threading.Thread(target=read_msg)
                reader.start()
                reader.join(timeout=1.0)

                if result[0]:
                    messages.append(result[0])
                    msg = result[0]
                    if msg.get("type") == "response" and msg.get("command") == "initialize":
                        init_response = msg
                        break

            # Verify we got the initialize response
            self.assertIsNotNone(init_response, f"No initialize response found. Got {len(messages)} messages: {messages}")
            self.assertTrue(init_response.get("success"), f"Initialize failed: {init_response}")
            print(f"Initialize response: {json.dumps(init_response, indent=2)}")

        finally:
            proc.terminate()
            proc.wait(timeout=5)


class TestDebugpySessionInit(unittest.TestCase):
    """Test DebugpySession initialization."""

    def setUp(self):
        self.test_file = Path(__file__).parent / "test_target.py"
        # Create a simple test file if it doesn't exist
        if not self.test_file.exists():
            self.test_file.write_text('''
def main():
    x = 1
    y = 2
    z = x + y
    print(f"Result: {z}")
    return z

if __name__ == "__main__":
    main()
''')

    def test_session_creation(self):
        """Test that session can be created without starting."""
        session = DebugpySession(
            session_id="test-123",
            target_file=str(self.test_file),
            working_directory=str(self.test_file.parent)
        )

        self.assertEqual(session.session_id, "test-123")
        self.assertEqual(session.status, SessionStatus.ACTIVE)
        self.assertIsNone(session.adapter_process)

    def test_session_start_creates_adapter(self):
        """Test that start_debugging creates adapter process."""
        session = DebugpySession(
            session_id="test-456",
            target_file=str(self.test_file),
            working_directory=str(self.test_file.parent)
        )

        result = session.start_debugging()

        # Get output for debugging
        output = session.tail(50)
        print(f"Session output:\n{output}")

        # Check if adapter was created
        if session.adapter_process:
            print(f"Adapter PID: {session.adapter_process.pid}")
            print(f"Adapter poll: {session.adapter_process.poll()}")

        # Report result
        print(f"Result: {result}")
        print(f"Status: {session.status.value}")

        # Clean up
        session.terminate()

        # Assert based on result
        if not result.get("success"):
            print(f"FAILURE: {result.get('message')}")
            # Check for specific error patterns
            if "Timeout" in str(result.get("message", "")):
                self.fail(f"Initialization timed out. Output:\n{output}")

    def test_session_receives_initialize_response(self):
        """Test that session receives and handles initialize response."""
        session = DebugpySession(
            session_id="test-789",
            target_file=str(self.test_file),
            working_directory=str(self.test_file.parent)
        )

        # Start adapter manually
        session.adapter_process = subprocess.Popen(
            [sys.executable, "-m", "debugpy.adapter"],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            cwd=session.working_directory,
        )

        # Start reader thread
        session._reader_thread = threading.Thread(target=session._read_events, daemon=True)
        session._reader_thread.start()

        # Send initialize
        session._send_request("initialize", {
            "clientID": "pdb-gateway",
            "clientName": "PDB Gateway MCP",
            "adapterID": "debugpy",
            "pathFormat": "path",
            "linesStartAt1": True,
            "columnsStartAt1": True,
            "supportsVariableType": True,
            "supportsRunInTerminalRequest": False,
        })

        # Wait for _initialized to be set
        initialized = session._initialized.wait(timeout=10)

        # Get debug output
        output = session.tail(50)
        events = session.get_events(20)

        print(f"Initialized: {initialized}")
        print(f"Output:\n{output}")
        print(f"Events: {events}")

        # Clean up
        session.terminate()

        self.assertTrue(initialized, f"_initialized never set. Output:\n{output}")


class TestDebugpySessionFullFlow(unittest.TestCase):
    """Test complete debugging flow."""

    def setUp(self):
        self.test_file = Path(__file__).parent / "test_target.py"

    def test_full_debug_session(self):
        """Test complete debug session: start -> breakpoint -> step -> inspect."""
        session = DebugpySession(
            session_id="test-full",
            target_file=str(self.test_file),
            working_directory=str(self.test_file.parent)
        )

        # Start session
        result = session.start_debugging()
        output = session.tail(50)
        print(f"Start result: {result}")
        print(f"Output after start:\n{output}")

        if not result.get("success"):
            session.terminate()
            self.fail(f"Failed to start: {result.get('message')}\nOutput:\n{output}")

        # Check status
        self.assertEqual(session.status, SessionStatus.PAUSED)

        # Set breakpoint
        bp_result = session.set_breakpoint(str(self.test_file), 5)
        print(f"Breakpoint result: {bp_result}")

        # Step
        step_result = session.step(StepType.CONTINUE)
        print(f"Step result: {step_result}")

        # Wait a bit for execution
        time.sleep(1)

        # Get status
        status = session.get_status()
        print(f"Status after step: {status}")

        # Get output
        output = session.tail(50)
        print(f"Final output:\n{output}")

        # Clean up
        session.terminate()


class TestDebugpyMessageFlow(unittest.TestCase):
    """Test the message flow at a lower level."""

    def test_message_handling(self):
        """Test that messages are correctly routed to handlers."""
        session = DebugpySession(
            session_id="test-msg",
            target_file="dummy.py",
            working_directory=str(Path.cwd())
        )

        # Test event handling
        event_msg = {
            "type": "event",
            "event": "output",
            "body": {"output": "test output"}
        }
        session._handle_message(event_msg)

        output = session.tail(10)
        self.assertIn("output", output.lower())

        # Test response handling for initialize
        response_msg = {
            "type": "response",
            "command": "initialize",
            "success": True,
            "request_seq": 1
        }
        session._handle_message(response_msg)

        # Check that _initialized was set
        self.assertTrue(session._initialized.is_set())

        # Test response handling for launch
        launch_response = {
            "type": "response",
            "command": "launch",
            "success": True,
            "request_seq": 2
        }
        session._handle_message(launch_response)

        # Check that _launched was set
        self.assertTrue(session._launched.is_set())


def run_single_test(test_name):
    """Run a single test by name."""
    suite = unittest.TestSuite()

    # Find the test
    for test_class in [TestDAPProtocol, TestDebugpyAdapterRaw, TestDebugpySessionInit,
                       TestDebugpySessionFullFlow, TestDebugpyMessageFlow]:
        for method in dir(test_class):
            if method.startswith('test_') and test_name in method:
                suite.addTest(test_class(method))

    runner = unittest.TextTestRunner(verbosity=2)
    runner.run(suite)


if __name__ == "__main__":
    import argparse
    parser = argparse.ArgumentParser()
    parser.add_argument('--test', '-t', help='Run specific test (partial match)')
    parser.add_argument('--verbose', '-v', action='store_true')
    args = parser.parse_args()

    if args.test:
        run_single_test(args.test)
    else:
        # Run all tests
        unittest.main(verbosity=2 if args.verbose else 1)
