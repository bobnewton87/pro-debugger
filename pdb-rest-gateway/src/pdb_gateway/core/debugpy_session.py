"""Debugpy-based debugging session with truly async/streaming output.

This replaces the pdb-based approach with debugpy (VS Code's debugger) which uses
the Debug Adapter Protocol (DAP) for proper async communication.

Key differences from pdb:
- All commands return immediately (non-blocking)
- Events stream to a buffer in the background
- Poll/tail the buffer when you want output
- No blocking waits, no timeout hacks

Subprocess debugging:
- subProcess is always enabled in launch config
- debugpy fires debugpyAttach events when child processes spawn
- Each child gets its own TCP-connected DebugpySession
- Focus switching routes step/inspect/execute to parent or child
"""

import json
import os
import socket
import subprocess
import sys
import threading
import queue
import time
from collections import deque
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, List, Optional, Deque
from enum import Enum

from ..schemas.simple_schemas import SessionStatus, StepType
from .debug_logger import get_logger
from .session_file_logger import SessionFileLogger


class DAP:
    """Minimal Debug Adapter Protocol client.

    DAP is JSON-RPC over stdin/stdout with a content-length header.
    Format: Content-Length: <num>\r\n\r\n<json>
    """

    def __init__(self):
        self._seq = 0
        self._pending_responses: Dict[int, threading.Event] = {}
        self._responses: Dict[int, dict] = {}

    def _next_seq(self) -> int:
        self._seq += 1
        return self._seq

    def encode_message(self, msg: dict) -> bytes:
        """Encode a DAP message with content-length header."""
        body = json.dumps(msg).encode('utf-8')
        header = f"Content-Length: {len(body)}\r\n\r\n".encode('utf-8')
        return header + body

    def make_request(self, command: str, arguments: Optional[dict] = None) -> tuple[int, bytes]:
        """Create a DAP request message. Returns (seq, encoded_bytes)."""
        seq = self._next_seq()
        msg = {
            "seq": seq,
            "type": "request",
            "command": command,
        }
        if arguments:
            msg["arguments"] = arguments
        return seq, self.encode_message(msg)

    def parse_messages(self, data: bytes) -> List[dict]:
        """Parse DAP messages from raw bytes. Returns list of parsed messages."""
        messages = []
        pos = 0

        while pos < len(data):
            # Find Content-Length header
            header_end = data.find(b'\r\n\r\n', pos)
            if header_end == -1:
                break

            header = data[pos:header_end].decode('utf-8')
            content_length = None
            for line in header.split('\r\n'):
                if line.lower().startswith('content-length:'):
                    content_length = int(line.split(':')[1].strip())
                    break

            if content_length is None:
                break

            body_start = header_end + 4
            body_end = body_start + content_length

            if body_end > len(data):
                break

            body = data[body_start:body_end].decode('utf-8')
            try:
                messages.append(json.loads(body))
            except json.JSONDecodeError:
                pass

            pos = body_end

        return messages


# ============================================================================
# Transport Abstraction
# ============================================================================

class _StdioTransport:
    """Transport for parent sessions (stdio to adapter subprocess)."""

    def __init__(self, process: subprocess.Popen):
        self.process = process
        self._closed = False

    def write(self, data: bytes):
        if self._closed or not self.process or not self.process.stdin:
            raise IOError("Transport closed")
        self.process.stdin.write(data)
        self.process.stdin.flush()

    def read(self, n: int) -> Optional[bytes]:
        if self._closed or not self.process or not self.process.stdout:
            return None
        data = b""
        remaining = n
        while remaining > 0:
            chunk = self.process.stdout.read(remaining)
            if not chunk:
                return None
            data += chunk
            remaining -= len(chunk)
        return data

    def readline(self) -> Optional[bytes]:
        if self._closed or not self.process or not self.process.stdout:
            return None
        line = b""
        while True:
            byte = self.process.stdout.read(1)
            if not byte:
                return None if not line else line
            line += byte
            if byte == b'\n':
                return line

    def close(self):
        self._closed = True


class _TcpTransport:
    """Transport for child sessions (TCP to subprocess debugpy)."""

    def __init__(self, host: str, port: int, timeout: float = 10.0):
        self.host = host
        self.port = port
        self.sock = socket.create_connection((host, port), timeout=timeout)
        self.sock.settimeout(None)  # Blocking reads after connection
        self._reader = self.sock.makefile('rb')
        self._closed = False

    def write(self, data: bytes):
        if self._closed:
            raise IOError("Transport closed")
        self.sock.sendall(data)

    def read(self, n: int) -> Optional[bytes]:
        if self._closed:
            return None
        try:
            data = self._reader.read(n)
            if not data:
                return None
            return data
        except (OSError, ConnectionError):
            return None

    def readline(self) -> Optional[bytes]:
        if self._closed:
            return None
        try:
            line = self._reader.readline()
            if not line:
                return None
            return line
        except (OSError, ConnectionError):
            return None

    def close(self):
        self._closed = True
        try:
            self._reader.close()
        except Exception:
            pass
        try:
            self.sock.close()
        except Exception:
            pass


# ============================================================================
# DAP Events
# ============================================================================

@dataclass
class DebugEvent:
    """A debug event from the adapter."""
    event_type: str  # stopped, output, breakpoint, terminated, etc.
    body: dict
    timestamp: datetime = field(default_factory=datetime.now)

    def __str__(self) -> str:
        if self.event_type == "output":
            return self.body.get("output", "").rstrip()
        elif self.event_type == "stopped":
            reason = self.body.get("reason", "unknown")
            return f"[STOPPED: {reason}]"
        elif self.event_type == "terminated":
            return "[TERMINATED]"
        else:
            return f"[{self.event_type.upper()}]"


# ============================================================================
# DebugpySession
# ============================================================================

class DebugpySession:
    """Manages a debugpy debugging session with async event streaming."""

    def __init__(self, session_id: str, target_file: str, args: Optional[List[str]] = None,
                 working_directory: Optional[str] = None, environment: Optional[Dict[str, str]] = None,
                 python_path: Optional[List[str]] = None, module: bool = False,
                 transport_mode: str = "stdio",
                 tcp_host: Optional[str] = None, tcp_port: Optional[int] = None):
        self.session_id = session_id
        self.target_file = target_file
        self.args = args or []
        self.working_directory = working_directory or str(Path.cwd())
        self.environment = environment or {}
        self.python_path = python_path or []
        self.module = module

        # Transport configuration
        self._transport_mode = transport_mode  # "stdio" or "tcp"
        self._tcp_host = tcp_host
        self._tcp_port = tcp_port
        self._transport = None  # Set during start_debugging or start_debugging_attach

        # Logger
        self.logger = get_logger()

        # Session state
        self.status = SessionStatus.ACTIVE
        self.created_at = datetime.now().isoformat()
        self.last_activity = self.created_at

        # Debug state
        self.current_file: Optional[str] = None
        self.current_line: Optional[int] = None
        self.current_function: Optional[str] = None
        self.thread_id: Optional[int] = None
        self.frame_id: Optional[int] = None

        # Breakpoints: {filepath: {line: breakpoint_id}}
        self.breakpoints: Dict[str, Dict[int, int]] = {}

        # Watch expressions: list of expression strings
        self.watches: List[str] = []

        # DAP client
        self.dap = DAP()

        # Adapter process (only for stdio transport / parent sessions)
        self.adapter_process: Optional[subprocess.Popen] = None

        # Event buffer - rolling window of last 1000 events
        self.event_buffer: Deque[DebugEvent] = deque(maxlen=1000)
        self._event_lock = threading.Lock()

        # Output buffer - rolling window of last 500 lines of text output
        self.output_buffer: Deque[str] = deque(maxlen=500)
        self._output_lock = threading.Lock()

        # Reader thread
        self._reader_thread: Optional[threading.Thread] = None
        self._stop_event = threading.Event()

        # Response tracking
        self._response_events: Dict[int, threading.Event] = {}
        self._responses: Dict[int, dict] = {}
        self._response_lock = threading.Lock()

        # Initialization state
        self._initialized = threading.Event()
        self._launched = threading.Event()
        self._configuration_done = threading.Event()

        # Subprocess debugging state (parent sessions only)
        self.subprocess_info: Dict[int, dict] = {}  # pid -> {host, port, session_id}
        self._focused_pid: Optional[int] = None  # None = main process
        self._child_sessions: Dict[int, 'DebugpySession'] = {}  # pid -> child session
        self._main_pid: Optional[int] = None  # PID of main debuggee process

        # Persistent per-session log file (writes ALL output to disk)
        self.file_logger = SessionFileLogger(session_id, target_file)

        self.logger.log_session_created(session_id, target_file, self.working_directory)

    def start_debugging(self) -> Dict[str, Any]:
        """Start the debugging session (stdio transport for parent process)."""
        try:
            # Start debugpy adapter as subprocess
            self.adapter_process = subprocess.Popen(
                [sys.executable, "-m", "debugpy.adapter"],
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                cwd=self.working_directory,
            )

            # Create stdio transport
            self._transport = _StdioTransport(self.adapter_process)

            # Start stderr reader to capture adapter errors
            def read_stderr():
                if self.adapter_process and self.adapter_process.stderr:
                    for line in self.adapter_process.stderr:
                        self._add_output(f"[STDERR] {line.decode().rstrip()}")
            self._stderr_thread = threading.Thread(target=read_stderr, daemon=True)
            self._stderr_thread.start()

            # Start reader thread for incoming DAP events
            self._reader_thread = threading.Thread(target=self._read_events, daemon=True)
            self._reader_thread.start()

            # Send initialize request
            self._send_request("initialize", {
                "clientID": "pdb-gateway",
                "clientName": "PDB Gateway MCP",
                "adapterID": "debugpy",
                "pathFormat": "path",
                "linesStartAt1": True,
                "columnsStartAt1": True,
                "supportsVariableType": True,
                "supportsRunInTerminalRequest": False,
            })

            # Wait for initialize response (set in _handle_response)
            if not self._initialized.wait(timeout=10):
                # Check if adapter process died
                if self.adapter_process:
                    rc = self.adapter_process.poll()
                    if rc is not None:
                        self._add_output(f"[ERROR] Adapter exited with code {rc}")
                raise TimeoutError("Timeout waiting for debugpy initialization")

            # Send launch request
            launch_args = {
                "request": "launch",
                "type": "python",
                "name": "Debug",
                "console": "internalConsole",
                "cwd": self.working_directory,
                "stopOnEntry": True,  # Stop at first line
                "justMyCode": False,
                "subProcess": True,  # Always enable subprocess debugging
            }

            if self.module:
                launch_args["module"] = self.target_file
            else:
                launch_args["program"] = self.target_file

            if self.args:
                launch_args["args"] = self.args

            if self.python_path:
                env = launch_args.get("env", {})
                env["PYTHONPATH"] = os.pathsep.join(self.python_path)
                launch_args["env"] = env

            self._send_request("launch", launch_args)

            # Send configurationDone
            self._send_request("configurationDone", {})

            # Wait for launch to complete
            if not self._launched.wait(timeout=30):
                self._add_output("[WARNING] Launch may still be in progress...")

            # Wait for stopped event to set thread_id (stopOnEntry)
            # Poll for up to 5 seconds for thread_id to be set
            for _ in range(50):  # 50 * 0.1s = 5s max
                if self.thread_id is not None:
                    break
                time.sleep(0.1)

            if self.thread_id is None:
                self._add_output("[WARNING] No thread_id after launch - stepping may fail")

            # Capture main process PID from adapter
            if self.adapter_process:
                self._main_pid = self.adapter_process.pid

            self.status = SessionStatus.PAUSED
            self._update_activity()

            return {
                "success": True,
                "message": f"Debugpy session started for {self.target_file}",
                "session_id": self.session_id,
                "status": self.status.value
            }

        except Exception as e:
            self.status = SessionStatus.ERROR
            return {
                "success": False,
                "message": f"Failed to start debugging: {str(e)}",
                "session_id": self.session_id,
                "status": self.status.value
            }

    def start_debugging_attach(self, subprocess_pid: Optional[int] = None) -> Dict[str, Any]:
        """Start a debugging session by attaching to a child process via TCP.

        Connects to the SAME adapter's TCP client listener (not a new adapter).
        The adapter routes this connection to the child's debug server based on
        the subProcessId in the attach request.

        Args:
            subprocess_pid: PID of the subprocess to attach to.
        """
        try:
            if not self._tcp_host or not self._tcp_port:
                raise ValueError("TCP host and port required for attach mode")

            # Connect to the adapter's TCP client listener
            self._transport = _TcpTransport(self._tcp_host, self._tcp_port, timeout=10.0)

            # Start reader thread for incoming DAP events
            self._reader_thread = threading.Thread(target=self._read_events, daemon=True)
            self._reader_thread.start()

            # Send initialize request
            self._send_request("initialize", {
                "clientID": "pdb-gateway-child",
                "clientName": "PDB Gateway MCP (child)",
                "adapterID": "debugpy",
                "pathFormat": "path",
                "linesStartAt1": True,
                "columnsStartAt1": True,
                "supportsVariableType": True,
                "supportsRunInTerminalRequest": False,
            })

            # Wait for initialize response
            if not self._initialized.wait(timeout=10):
                raise TimeoutError("Timeout waiting for child session initialization")

            # Send attach request with subProcessId so the adapter routes
            # this client connection to the correct child debug server.
            attach_args = {
                "request": "attach",
                "type": "python",
                "name": f"Subprocess {subprocess_pid}",
                "justMyCode": False,
                "subProcess": True,  # Allow nested subprocess detection
            }
            if subprocess_pid is not None:
                attach_args["subProcessId"] = subprocess_pid
            self._send_request("attach", attach_args)

            # MUST wait for attach response before sending configurationDone.
            # Otherwise the adapter's start_request is None when it processes
            # configurationDone, causing AttributeError.
            if not self._launched.wait(timeout=15):
                self._add_output("[WARNING] Attach may still be in progress...")

            # Now send configurationDone (after attach response)
            self._send_request("configurationDone", {})

            # Wait for stopped event (child should pause)
            for _ in range(50):  # 5s max
                if self.thread_id is not None:
                    break
                time.sleep(0.1)

            self.status = SessionStatus.PAUSED
            self._update_activity()

            return {
                "success": True,
                "message": f"Attached to subprocess PID={subprocess_pid} at {self._tcp_host}:{self._tcp_port}",
                "session_id": self.session_id,
                "status": self.status.value
            }

        except Exception as e:
            self.status = SessionStatus.ERROR
            self._add_output(f"[ERROR] Failed to attach to child: {e}")
            return {
                "success": False,
                "message": f"Failed to attach to subprocess: {str(e)}",
                "session_id": self.session_id,
                "status": self.status.value
            }

    def _attach_to_child(self, pid: int, host: str, port: int):
        """Create and attach a child debug session for a subprocess."""
        try:
            child = DebugpySession(
                session_id=f"{self.session_id}_child_{pid}",
                target_file=f"<subprocess:{pid}>",
                transport_mode="tcp",
                tcp_host=host,
                tcp_port=port,
            )
            result = child.start_debugging_attach(subprocess_pid=pid)
            if result.get("success"):
                self._child_sessions[pid] = child
                self.subprocess_info[pid]["session_id"] = child.session_id
                self._add_output(f"[SUBPROCESS ATTACHED] PID={pid} - session ready")
            else:
                self._add_output(f"[SUBPROCESS ATTACH FAILED] PID={pid}: {result.get('message', 'unknown error')}")
        except Exception as e:
            self._add_output(f"[SUBPROCESS ATTACH ERROR] PID={pid}: {e}")

    # ========================================================================
    # Focus Switching (Multi-Process)
    # ========================================================================

    def get_focused_session(self) -> 'DebugpySession':
        """Return the session for the currently focused process."""
        if self._focused_pid is None:
            return self  # Main process
        return self._child_sessions.get(self._focused_pid, self)

    def focus_process(self, pid: int) -> Dict[str, Any]:
        """Switch focus to a specific process (main or child)."""
        if pid == self._main_pid:
            self._focused_pid = None
            return {"success": True, "message": f"Focused on main process (PID={pid})"}
        if pid in self._child_sessions:
            self._focused_pid = pid
            child = self._child_sessions[pid]
            loc = f"{child.current_file}:{child.current_line}" if child.current_file else "unknown"
            return {
                "success": True,
                "message": f"Focused on subprocess PID={pid}",
                "status": child.status.value,
                "location": loc,
            }
        return {"success": False, "error": f"No subprocess with PID={pid}"}

    def list_processes(self) -> List[dict]:
        """List all processes (main + children)."""
        main_loc = f"{self.current_file}:{self.current_line}" if self.current_file else "unknown"
        processes = [{
            "pid": self._main_pid or 0,
            "name": "main",
            "status": self.status.value,
            "focused": self._focused_pid is None,
            "location": main_loc,
        }]
        for pid, child in self._child_sessions.items():
            child_loc = f"{child.current_file}:{child.current_line}" if child.current_file else "unknown"
            processes.append({
                "pid": pid,
                "name": f"subprocess:{pid}",
                "status": child.status.value,
                "focused": self._focused_pid == pid,
                "location": child_loc,
            })
        return processes

    # ========================================================================
    # DAP Communication (transport-agnostic)
    # ========================================================================

    def _send_request(self, command: str, arguments: Optional[dict] = None) -> Optional[dict]:
        """Send a DAP request. Non-blocking by default."""
        seq, data = self.dap.make_request(command, arguments)

        # Set up response tracking
        event = threading.Event()
        with self._response_lock:
            self._response_events[seq] = event

        # Write to transport
        if self._transport:
            self._transport.write(data)

        return None  # Non-blocking, don't wait for response

    def _send_request_sync(self, command: str, arguments: Optional[dict] = None,
                           timeout: float = 5.0) -> Optional[dict]:
        """Send a DAP request and wait for response."""
        seq, data = self.dap.make_request(command, arguments)

        # Set up response tracking
        event = threading.Event()
        with self._response_lock:
            self._response_events[seq] = event

        # Write to transport
        if self._transport:
            self._transport.write(data)

        # Wait for response
        if event.wait(timeout=timeout):
            with self._response_lock:
                return self._responses.pop(seq, None)

        return None

    def _read_events(self):
        """Background thread that reads DAP events from transport.

        DAP format: Content-Length: <num>\r\n\r\n<json body>
        We read the header line-by-line, then read exactly content_length bytes.
        """
        while not self._stop_event.is_set():
            if not self._transport:
                break

            try:
                # Read headers until we see empty line
                headers = {}
                while True:
                    line = self._read_line()
                    if line is None:
                        # Transport closed
                        self.status = SessionStatus.TERMINATED
                        self._add_event("terminated", {})
                        return
                    if line == b'\r\n' or line == b'\n' or line == b'':
                        break
                    # Parse header
                    if b':' in line:
                        key, value = line.decode('utf-8').split(':', 1)
                        headers[key.strip().lower()] = value.strip()

                # Get content length
                content_length = int(headers.get('content-length', 0))
                if content_length == 0:
                    continue

                # Read exactly content_length bytes
                body = self._read_exact(content_length)
                if body is None:
                    self.status = SessionStatus.TERMINATED
                    self._add_event("terminated", {})
                    return

                # Parse JSON
                try:
                    msg = json.loads(body.decode('utf-8'))
                    self._handle_message(msg)
                except json.JSONDecodeError as e:
                    self._add_output(f"[ERROR] JSON parse: {e}")

            except Exception as e:
                self._add_output(f"[ERROR] Reader: {e}")
                break

        self.status = SessionStatus.TERMINATED

    def _read_line(self) -> Optional[bytes]:
        """Read a line from transport."""
        if not self._transport:
            return None
        return self._transport.readline()

    def _read_exact(self, n: int) -> Optional[bytes]:
        """Read exactly n bytes from transport."""
        if not self._transport:
            return None
        return self._transport.read(n)

    # ========================================================================
    # DAP Message Handling
    # ========================================================================

    def _handle_message(self, msg: dict):
        """Handle a DAP message (event or response)."""
        msg_type = msg.get("type")

        if msg_type == "event":
            self._handle_event(msg)
        elif msg_type == "response":
            self._handle_response(msg)

    def _handle_event(self, msg: dict):
        """Handle a DAP event."""
        event_name = msg.get("event", "")
        body = msg.get("body", {})

        # Add to event buffer
        self._add_event(event_name, body)

        if event_name == "initialized":
            self._initialized.set()

        elif event_name == "stopped":
            self.status = SessionStatus.PAUSED
            self.thread_id = body.get("threadId")
            reason = body.get("reason", "unknown")
            self._add_output(f"[STOPPED: {reason}]")

            # Get stack trace in separate thread to avoid deadlock
            # (we're in reader thread, can't do sync request here)
            threading.Thread(target=self._update_location_from_stop, daemon=True).start()
            self._launched.set()  # Also signal launched on first stop

        elif event_name == "continued":
            self.status = SessionStatus.RUNNING

        elif event_name == "terminated":
            self.status = SessionStatus.TERMINATED
            self._add_output("[TERMINATED]")

        elif event_name == "output":
            output = body.get("output", "")
            if output:
                self._add_output(output.rstrip())

        elif event_name == "breakpoint":
            # Breakpoint verified/changed
            pass

        elif event_name == "process":
            # Main process info from debugpy
            pid = body.get("systemProcessId")
            if pid:
                self._main_pid = pid
                self._add_output(f"[PROCESS] Main PID={pid}")

        elif event_name in ("debugpyAttach", "ptvsd_subprocess"):
            # Subprocess spawned! debugpy is telling us about a child process.
            # Log raw body for debugging event structure
            self._add_output(f"[SUBPROCESS RAW EVENT] event={event_name} body={json.dumps(body, default=str)}")
            # Also dump to file for reliable diagnostics
            try:
                import tempfile
                diag_path = os.path.join(tempfile.gettempdir(), "debugpy_subprocess_event.json")
                with open(diag_path, "w") as f:
                    json.dump({"event": event_name, "body": body}, f, indent=2, default=str)
                self._add_output(f"[DIAG] Event body written to {diag_path}")
            except Exception:
                pass

            # debugpy sends subProcessId (not processId) and connect.host/connect.port (nested)
            pid = body.get("subProcessId") or body.get("processId")
            connect_info = body.get("connect", {})
            host = connect_info.get("host") or body.get("host", "localhost")
            port = connect_info.get("port") or body.get("port")

            if pid and port:
                self.subprocess_info[pid] = {"host": host, "port": port, "pid": pid}
                self._add_output(
                    f"[SUBPROCESS DETECTED] PID={pid} at {host}:{port}\n"
                    f"  Use pdb_list_processes to see all processes\n"
                    f"  Use pdb_focus_process to switch to this subprocess"
                )
                # Auto-create child session and attach in background thread
                threading.Thread(
                    target=self._attach_to_child,
                    args=(pid, host, port),
                    daemon=True
                ).start()
            else:
                self._add_output(f"[SUBPROCESS EVENT] Incomplete data: pid={pid}, port={port}")

        elif event_name == "debugpySockets":
            # Adapter reports its socket addresses (client listener, server listener, etc.)
            socks = body.get("sockets", [])
            for s in socks:
                self._add_output(f"[ADAPTER SOCKET] {s.get('host')}:{s.get('port')} internal={s.get('internal')}")

        else:
            # Log unhandled events for diagnostic purposes
            if event_name not in ("module", "thread", "loadedSource"):
                self._add_output(f"[EVENT] {event_name}: {json.dumps(body, default=str)[:200]}")

    def _handle_response(self, msg: dict):
        """Handle a DAP response."""
        seq = msg.get("request_seq")
        command = msg.get("command")
        success = msg.get("success", False)

        # Set initialized when we get successful initialize response
        # (debugpy sends "initialized" event later, but we need to proceed after the response)
        if command == "initialize" and success:
            self._initialized.set()

        # Set launched when we get successful launch or attach response
        if command in ("launch", "attach") and success:
            self._launched.set()

        with self._response_lock:
            if seq in self._response_events:
                self._responses[seq] = msg
                self._response_events[seq].set()

    def _add_event(self, event_type: str, body: dict):
        """Add an event to the buffer and persistent log file."""
        event = DebugEvent(event_type=event_type, body=body)
        with self._event_lock:
            self.event_buffer.append(event)
        # Also write to persistent session log
        self.file_logger.write_event(event_type, body)

    def _add_output(self, text: str):
        """Add output text to the buffer and persistent log file."""
        with self._output_lock:
            for line in text.split('\n'):
                if line:
                    self.output_buffer.append(line)
        # Also write to persistent session log
        self.file_logger.write(text)

    def _update_location_from_stop(self):
        """Update current location after a stop event and show source context."""
        if self.thread_id is None:
            self._add_output("[DEBUG] No thread_id")
            return

        # Get stack trace
        response = self._send_request_sync("stackTrace", {
            "threadId": self.thread_id,
            "startFrame": 0,
            "levels": 1
        }, timeout=5.0)

        if response and response.get("success"):
            frames = response.get("body", {}).get("stackFrames", [])
            if frames:
                frame = frames[0]
                self.frame_id = frame.get("id")
                self.current_file = frame.get("source", {}).get("path", "")
                self.current_line = frame.get("line", 0)
                self.current_function = frame.get("name", "<unknown>")

                # Show location and source code like pdb
                self._show_source_context()
            else:
                self._add_output("[DEBUG] No stack frames in response")
        else:
            error = response.get("message", "unknown") if response else "timeout/no response"
            self._add_output(f"[DEBUG] stackTrace failed: {error}")

    def _show_source_context(self, context_lines: int = 3):
        """Show source code context around current line, like pdb does."""
        if not self.current_file or not self.current_line:
            return

        try:
            with open(self.current_file, 'r', encoding='utf-8', errors='replace') as f:
                lines = f.readlines()

            # Calculate range (current line +/- context)
            start = max(0, self.current_line - context_lines - 1)
            end = min(len(lines), self.current_line + context_lines)

            # Format output like pdb
            output_lines = []
            # Show file:line in function
            short_file = Path(self.current_file).name
            output_lines.append(f"> {short_file}:{self.current_line} {self.current_function}()")

            for i in range(start, end):
                line_num = i + 1
                code = lines[i].rstrip()
                if line_num == self.current_line:
                    # Current line with arrow
                    output_lines.append(f"-> {line_num:4d} {code}")
                else:
                    output_lines.append(f"   {line_num:4d} {code}")

            self._add_output('\n'.join(output_lines))

        except Exception as e:
            # Fallback to just showing location
            self._add_output(f"> {self.current_file}:{self.current_line} in {self.current_function}")

    # ========================================================================
    # Debugging Commands
    # ========================================================================

    def set_breakpoint(self, filename: str, line_number: int,
                       condition: Optional[str] = None, remove: bool = False) -> Dict[str, Any]:
        """Set or remove a breakpoint."""
        try:
            # Normalize path
            filepath = str(Path(filename).resolve())

            if remove:
                # Get current breakpoints for this file
                if filepath in self.breakpoints and line_number in self.breakpoints[filepath]:
                    del self.breakpoints[filepath][line_number]

                # Send updated breakpoints (without the removed one)
                lines = list(self.breakpoints.get(filepath, {}).keys())
            else:
                # Add breakpoint
                if filepath not in self.breakpoints:
                    self.breakpoints[filepath] = {}
                self.breakpoints[filepath][line_number] = 0  # ID will be updated by response

                lines = list(self.breakpoints[filepath].keys())

            # Build breakpoints list
            breakpoints = []
            for line in lines:
                bp = {"line": line}
                if condition and line == line_number:
                    bp["condition"] = condition
                breakpoints.append(bp)

            # Send setBreakpoints request
            response = self._send_request_sync("setBreakpoints", {
                "source": {"path": filepath},
                "breakpoints": breakpoints
            })

            action = "removed" if remove else "set"
            self._add_output(f"[BREAKPOINT {action.upper()}] {filename}:{line_number}")

            return {
                "success": True,
                "message": f"Breakpoint {action} at {filename}:{line_number}",
                "breakpoint_id": f"{filepath}:{line_number}"
            }

        except Exception as e:
            return {
                "success": False,
                "message": f"Failed to set breakpoint: {str(e)}",
                "breakpoint_id": None
            }

    def step(self, step_type: StepType, count: int = 1,
             timeout: Optional[float] = None) -> Dict[str, Any]:
        """Execute a step command. Supports count for multiple steps.

        For count > 1 with STEP/NEXT: executes synchronously, waiting for each step.
        For CONTINUE/RETURN or count=1: returns immediately (non-blocking).

        Args:
            step_type: Type of step (next, step, continue, return)
            count: Number of steps for next/step (default 1)
            timeout: Optional max seconds per step. If None, waits indefinitely.
        """
        try:
            if self.thread_id is None:
                return {"success": False, "error": "No active thread"}

            # Map step type to DAP command
            if step_type == StepType.NEXT:
                command = "next"
            elif step_type == StepType.STEP:
                command = "stepIn"
            elif step_type == StepType.RETURN:
                command = "stepOut"
            elif step_type == StepType.CONTINUE:
                command = "continue"
            else:
                return {"success": False, "error": f"Unknown step type: {step_type}"}

            # For continue/return, count doesn't make sense - just execute once
            if step_type in [StepType.CONTINUE, StepType.RETURN]:
                count = 1

            # Ensure count is at least 1
            count = max(1, count)

            # For count > 1, execute steps synchronously
            if count > 1 and step_type in [StepType.NEXT, StepType.STEP]:
                return self._step_multiple(command, count, timeout=timeout)

            # Single step - non-blocking
            self.status = SessionStatus.RUNNING
            self._add_output(f"[{command.upper()}]")

            # Send step request (non-blocking)
            self._send_request(command, {"threadId": self.thread_id})

            self._update_activity()

            return {
                "success": True,
                "status": "running",
                "command": command,
                "output": f"[{command}] executing..."
            }

        except Exception as e:
            return {"success": False, "error": str(e)}

    def _step_multiple(self, command: str, count: int,
                       timeout: Optional[float] = None) -> Dict[str, Any]:
        """Execute multiple steps synchronously, waiting for each to complete.

        Args:
            command: DAP step command (next, stepIn, etc.)
            count: Number of steps to execute
            timeout: Optional max seconds per step. If None, waits indefinitely.
        """
        outputs = []
        steps_completed = 0

        for i in range(count):
            # Check if session terminated
            if self.status == SessionStatus.TERMINATED:
                break

            self.status = SessionStatus.RUNNING
            self._add_output(f"[{command.upper()} {i+1}/{count}]")

            # Send step request
            self._send_request(command, {"threadId": self.thread_id})

            # Wait for step to complete (stopped event)
            # No timeout by default — waits indefinitely like real debuggers
            start = time.time()
            while self.status == SessionStatus.RUNNING:
                if timeout is not None and time.time() - start > timeout:
                    outputs.append(f"Step {i+1}: timeout waiting for stop after {timeout:.1f}s")
                    break
                time.sleep(0.05)

            if self.status == SessionStatus.PAUSED:
                steps_completed += 1
                # Get current location for output
                loc = f"{self.current_file}:{self.current_line}" if self.current_file else "unknown"
                outputs.append(f"Step {i+1}: stopped at {loc}")
            elif self.status == SessionStatus.TERMINATED:
                outputs.append(f"Step {i+1}: program terminated")
                break

        self._update_activity()

        return {
            "success": True,
            "status": self.status.value if hasattr(self.status, 'value') else str(self.status),
            "command": command,
            "steps_requested": count,
            "steps_completed": steps_completed,
            "current_file": self.current_file,
            "current_line": self.current_line,
            "output": "\n".join(outputs)
        }

    def pause(self) -> Dict[str, Any]:
        """Pause execution."""
        try:
            if self.thread_id:
                self._send_request("pause", {"threadId": self.thread_id})
            self._add_output("[PAUSE requested]")
            return {"success": True}
        except Exception as e:
            return {"success": False, "error": str(e)}

    def inspect(self, expression: str) -> Dict[str, Any]:
        """Evaluate an expression."""
        try:
            if self.frame_id is None:
                return {"success": False, "error": "No active frame"}

            response = self._send_request_sync("evaluate", {
                "expression": expression,
                "frameId": self.frame_id,
                "context": "repl"
            }, timeout=10)

            if response and response.get("success"):
                body = response.get("body", {})
                value = body.get("result", "(no result)")
                type_name = body.get("type", "unknown")

                self._add_output(f"{expression} = {value} ({type_name})")

                return {
                    "success": True,
                    "expression": expression,
                    "value": value,
                    "type_name": type_name
                }
            else:
                error = response.get("message", "Evaluation failed") if response else "Timeout"
                return {"success": False, "error": error}

        except Exception as e:
            return {"success": False, "error": str(e)}

    def get_status(self) -> Dict[str, Any]:
        """Get current status. Non-blocking."""
        return {
            "status": self.status.value,
            "file": self.current_file or "(unknown)",
            "line": self.current_line or 0,
            "function": self.current_function or "<module>",
            "output": self.tail(10)
        }

    def tail(self, n: int = 30) -> str:
        """Get last n lines of output."""
        with self._output_lock:
            lines = list(self.output_buffer)[-n:]
            return '\n'.join(lines)

    def get_output(self, n: int = 50) -> str:
        """Get last n lines of output."""
        return self.tail(n)

    def get_events(self, n: int = 20) -> List[dict]:
        """Get last n events as dicts."""
        with self._event_lock:
            events = list(self.event_buffer)[-n:]
            return [{"type": e.event_type, "body": e.body, "time": e.timestamp.isoformat()}
                    for e in events]

    def execute_command(self, command: str) -> Dict[str, Any]:
        """Execute a debugpy/DAP command directly."""
        # For now, map common pdb commands
        cmd_lower = command.lower().strip()

        if cmd_lower in ('n', 'next'):
            return self.step(StepType.NEXT)
        elif cmd_lower in ('s', 'step'):
            return self.step(StepType.STEP)
        elif cmd_lower in ('c', 'continue', 'cont'):
            return self.step(StepType.CONTINUE)
        elif cmd_lower in ('r', 'return'):
            return self.step(StepType.RETURN)
        elif cmd_lower.startswith('p ') or cmd_lower.startswith('print '):
            expr = command.split(' ', 1)[1] if ' ' in command else ""
            result = self.inspect(expr)
            # Convert inspect result to output format for execute_command
            if result.get("success"):
                result["output"] = f"{result.get('expression', expr)} = {result.get('value', '?')} ({result.get('type_name', '?')})"
            else:
                result["output"] = f"Error: {result.get('error', 'unknown')}"
            return result
        elif cmd_lower == 'w' or cmd_lower == 'where':
            return self._get_stack_trace()
        elif cmd_lower == 'l' or cmd_lower == 'list':
            return self._get_source()
        else:
            # Try as expression evaluation
            result = self.inspect(command)
            if result.get("success"):
                result["output"] = f"{result.get('expression', command)} = {result.get('value', '?')} ({result.get('type_name', '?')})"
            else:
                result["output"] = f"Error: {result.get('error', 'unknown')}"
            return result

    def _get_stack_trace(self) -> Dict[str, Any]:
        """Get current stack trace."""
        if self.thread_id is None:
            return {"success": False, "error": "No active thread"}

        response = self._send_request_sync("stackTrace", {
            "threadId": self.thread_id,
            "startFrame": 0,
            "levels": 20
        })

        if response and response.get("success"):
            frames = response.get("body", {}).get("stackFrames", [])
            output_lines = ["Stack trace:"]
            for i, frame in enumerate(frames):
                marker = "->" if i == 0 else "  "
                path = frame.get("source", {}).get("path", "?")
                line = frame.get("line", 0)
                name = frame.get("name", "?")
                output_lines.append(f"{marker} {path}:{line} in {name}")

            output = '\n'.join(output_lines)
            self._add_output(output)
            return {"success": True, "output": output}

        return {"success": False, "error": "Failed to get stack trace"}

    def _get_source(self) -> Dict[str, Any]:
        """Get source code around current location."""
        if not self.current_file or not self.current_line:
            return {"success": False, "error": "No current location"}

        try:
            with open(self.current_file, 'r') as f:
                lines = f.readlines()

            start = max(0, self.current_line - 5)
            end = min(len(lines), self.current_line + 5)

            output_lines = []
            for i in range(start, end):
                marker = "->" if i + 1 == self.current_line else "  "
                output_lines.append(f"{marker} {i+1:4d} {lines[i].rstrip()}")

            output = '\n'.join(output_lines)
            self._add_output(output)
            return {"success": True, "output": output}

        except Exception as e:
            return {"success": False, "error": str(e)}

    # ========================================================================
    # Session Lifecycle
    # ========================================================================

    def terminate(self) -> Dict[str, Any]:
        """Terminate the session and all child sessions."""
        try:
            # Terminate all child sessions first
            for pid, child in list(self._child_sessions.items()):
                try:
                    child.terminate()
                except Exception:
                    pass
            self._child_sessions.clear()
            self.subprocess_info.clear()

            self._stop_event.set()

            # Close transport
            if self._transport:
                # For stdio transport, send disconnect first
                if self._transport_mode == "stdio":
                    try:
                        self._send_request("disconnect", {"terminateDebuggee": True})
                    except Exception:
                        pass

                try:
                    self._transport.close()
                except Exception:
                    pass

            # Kill adapter process (stdio transport only)
            if self.adapter_process:
                try:
                    self.adapter_process.terminate()
                    self.adapter_process.wait(timeout=5)
                except Exception:
                    # Force kill if terminate/wait didn't work
                    try:
                        self.adapter_process.kill()
                    except Exception:
                        pass

            self.status = SessionStatus.TERMINATED
            self.logger.log_session_terminated(self.session_id, "manual")
            self.file_logger.close()

            return {
                "success": True,
                "message": "Session terminated",
                "log_file": str(self.file_logger.log_path) if self.file_logger.log_path else None,
                "session_id": self.session_id
            }

        except Exception as e:
            self.status = SessionStatus.TERMINATED
            self.file_logger.close()
            return {
                "success": False,
                "message": f"Error terminating: {str(e)}",
                "session_id": self.session_id
            }

    def get_session_info(self) -> Dict[str, Any]:
        """Get session info."""
        info = {
            "session_id": self.session_id,
            "status": self.status.value,
            "target_file": self.target_file,
            "current_file": self.current_file,
            "current_line": self.current_line,
            "current_function": self.current_function,
            "created_at": self.created_at,
            "last_activity": self.last_activity,
            "log_file": str(self.file_logger.log_path) if self.file_logger.log_path else None,
        }
        # Include subprocess count if any
        if self._child_sessions:
            info["subprocess_count"] = len(self._child_sessions)
            info["focused_pid"] = self._focused_pid
        return info

    def _update_activity(self):
        """Update last activity timestamp."""
        self.last_activity = datetime.now().isoformat()

    # ========================================================================
    # Watch Expressions
    # ========================================================================

    def add_watch(self, expression: str) -> Dict[str, Any]:
        """Add a watch expression."""
        if expression not in self.watches:
            self.watches.append(expression)
        return {"success": True, "message": f"Watch added: {expression}"}

    def remove_watch(self, expression: str) -> Dict[str, Any]:
        """Remove a watch expression."""
        if expression in self.watches:
            self.watches.remove(expression)
            return {"success": True, "message": f"Watch removed: {expression}"}
        return {"success": False, "message": f"Watch not found: {expression}"}

    def list_watches(self) -> Dict[str, Any]:
        """List all watch expressions."""
        return {"watches": [{"expression": w} for w in self.watches]}

    def clear_watches(self) -> Dict[str, Any]:
        """Clear all watch expressions."""
        count = len(self.watches)
        self.watches.clear()
        return {"success": True, "cleared_count": count}

    def get_watch_values(self) -> Dict[str, Any]:
        """Get current values of all watched expressions."""
        values = {}
        for expr in self.watches:
            result = self.inspect(expr)
            if result.get("success"):
                values[expr] = result.get("value", "?")
            else:
                values[expr] = f"<error: {result.get('error', 'unknown')}>"
        return {"success": True, "values": values}

    def step_until_breakpoint(self, use_step: bool = False, max_steps: int = 100) -> Dict[str, Any]:
        """Step until breakpoint - deprecated, use continue instead.

        With debugpy, 'continue' is non-blocking. This method just calls continue.
        """
        return self.step(StepType.CONTINUE)
