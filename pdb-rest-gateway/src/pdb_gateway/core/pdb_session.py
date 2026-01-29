"""Core PDB session management and debugging engine."""

import os
import pdb
import sys
import threading
import subprocess
import queue
import time
import re
from collections import deque
from io import StringIO
from typing import Dict, Any, Optional, List, Callable
from datetime import datetime
from pathlib import Path

from ..schemas.simple_schemas import SessionStatus, StepType
from .debug_logger import get_logger

# Debug mode - set PDB_GATEWAY_DEBUG=1 to enable verbose output
DEBUG_MODE = os.environ.get('PDB_GATEWAY_DEBUG', '').lower() in ('1', 'true', 'yes')


class CleanPdb(pdb.Pdb):
    """Custom Pdb that disables .pdbrc file reading and skips import machinery.

    This prevents unexpected "continue" commands from rc files in the
    working directory that would cause pdb to run without stopping.

    Also implements _wait_for_mainpyfile logic to skip all the import
    machinery when debugging modules (like python -m), so the debugger
    stops at the user's code, not importlib internals.
    """

    def __init__(self, mainpyfile: str = None, *args, **kwargs):
        # Disable .pdbrc file reading - rc files can contain "c" (continue)
        # which causes pdb to immediately continue without stopping
        kwargs['readrc'] = False
        super().__init__(*args, **kwargs)

        # Set up mainpyfile skip logic (like pdb.py does internally)
        self.mainpyfile = ''
        self._wait_for_mainpyfile = False
        if mainpyfile:
            self.mainpyfile = self.canonic(mainpyfile)
            self._wait_for_mainpyfile = True

    def user_call(self, frame, argument_list):
        """Called when a function is about to be called.

        Skip calls until we reach the main file when _wait_for_mainpyfile is set.
        """
        if self._wait_for_mainpyfile:
            return
        super().user_call(frame, argument_list)

    def user_line(self, frame):
        """Called when we stop at a line.

        Skip lines until we reach the main file when _wait_for_mainpyfile is set.
        Once we hit a line in the main file, turn off the skip behavior.
        """
        if self._wait_for_mainpyfile:
            if (self.mainpyfile != self.canonic(frame.f_code.co_filename)
                or frame.f_lineno <= 0):
                return
            # We've reached the main file - disable skipping
            self._wait_for_mainpyfile = False
        super().user_line(frame)

    def user_return(self, frame, return_value):
        """Called when a function returns.

        Skip returns until we reach the main file when _wait_for_mainpyfile is set.
        """
        if self._wait_for_mainpyfile:
            return
        super().user_return(frame, return_value)

    def user_exception(self, frame, exc_info):
        """Called when an exception is raised.

        Skip exceptions until we reach the main file when _wait_for_mainpyfile is set.
        """
        if self._wait_for_mainpyfile:
            return
        super().user_exception(frame, exc_info)


class PdbSession:
    """Manages a single PDB debugging session."""

    def __init__(self, session_id: str, target_file: str, args: Optional[List[str]] = None,
                 working_directory: Optional[str] = None, environment: Optional[Dict[str, str]] = None,
                 python_path: Optional[List[str]] = None, module: bool = False):
        self.session_id = session_id
        self.target_file = target_file
        self.args = args or []
        self.working_directory = working_directory or str(Path.cwd())
        self.environment = environment or {}
        self.python_path = python_path or []
        self.module = module

        # Initialize logger
        self.logger = get_logger()

        # Session state
        self.status = SessionStatus.ACTIVE
        self.created_at = datetime.now().isoformat()
        self.last_activity = self.created_at

        # Log session creation
        self.logger.log_session_created(session_id, target_file, self.working_directory)

        # Debug state
        self.current_file: Optional[str] = None
        self.current_line: Optional[int] = None
        self.current_function: Optional[str] = None
        self.breakpoints: Dict[str, Dict[str, Any]] = {}

        # Watch list for tracking variables step-by-step
        self.watchlist: Dict[str, Dict[str, Any]] = {}

        # I/O management
        self.output_buffer = StringIO()
        self.command_queue = queue.Queue()
        self.response_queue = queue.Queue()
        self._last_output_position = 0

        # PDB instance and process
        self.pdb_instance: Optional[pdb.Pdb] = None
        self.process: Optional[subprocess.Popen] = None
        self.debug_thread: Optional[threading.Thread] = None

        # Thread control
        self._stop_event = threading.Event()
        self._lock = threading.Lock()
        self._pdb_ready_event = threading.Event()  # Signals when pdb is waiting for input

        # Background listener for async continue operations
        self._continue_result: Optional[Dict[str, Any]] = None
        self._continue_ready_event = threading.Event()
        self._background_listener: Optional[threading.Thread] = None

        # File persistence for large output (100MB threshold)
        self._output_dir = Path.home() / ".claude" / "pdb-output"
        self._output_dir.mkdir(parents=True, exist_ok=True)
        self._output_file = self._output_dir / f"{session_id}_{time.strftime('%Y%m%d_%H%M%S')}.log"
        self._file_handle = None
        self._bytes_written_to_file = 0
        self._PERSIST_THRESHOLD = 100 * 1024 * 1024  # 100MB

    def _debug(self, msg: str):
        """Write debug message to output buffer if debug mode enabled."""
        if DEBUG_MODE:
            self.output_buffer.write(f"[DEBUG] {msg}\n")

    def start_debugging(self) -> Dict[str, Any]:
        """Start the debugging session."""
        try:
            # Validate target - file or module
            if self.module:
                for path in self.python_path:
                    if not Path(path).exists():
                        raise FileNotFoundError(f"Python path not found: {path}")
            else:
                target_path = Path(self.target_file)
                if not target_path.is_absolute():
                    target_path = Path(self.working_directory) / self.target_file
                if not target_path.exists():
                    raise FileNotFoundError(f"Target file not found: {target_path}")

            # Create custom PDB instance with redirected I/O
            stdin_handler = self._create_stdin_handler()
            self._debug(f"Creating pdb instance, stdin_handler={type(stdin_handler).__name__}")
            self.pdb_instance = CleanPdb(
                stdin=stdin_handler,
                stdout=self.output_buffer
            )
            self._debug("pdb instance created")

            # Start debugging thread
            self.debug_thread = threading.Thread(target=self._debug_worker, daemon=True)
            self.debug_thread.start()

            self.status = SessionStatus.PAUSED
            self._update_activity()

            return {
                "success": True,
                "message": f"Debugging session started for {self.target_file}",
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

    def _create_stdin_handler(self):
        """Create a custom stdin handler that reads from command queue."""
        session = self

        class QueueStdin:
            def __init__(self, command_queue, response_queue):
                self.command_queue = command_queue
                self.response_queue = response_queue

            def readline(self):
                """Block waiting for commands from the queue."""
                session._debug("QueueStdin.readline() waiting for command")
                session._pdb_ready_event.set()  # Signal that pdb is waiting for input
                while not session._stop_event.is_set():
                    try:
                        command = self.command_queue.get(timeout=0.5)
                        session._pdb_ready_event.clear()  # pdb got command, will execute
                        session._debug(f"QueueStdin.readline() returning: {repr(command)}")
                        return command + '\n'
                    except queue.Empty:
                        continue
                session._pdb_ready_event.clear()
                session._debug("QueueStdin.readline() returning quit (stop event)")
                return 'quit\n'

            def read(self, size=-1):
                return self.readline()

            def isatty(self):
                return False

            def fileno(self):
                raise OSError("QueueStdin has no fileno")

        return QueueStdin(self.command_queue, self.response_queue)

    def _debug_worker(self):
        """Worker thread that runs the debugging session."""
        self._debug("Debug worker thread started")
        try:
            # Change to working directory
            original_cwd = Path.cwd()
            Path(self.working_directory).mkdir(parents=True, exist_ok=True)
            os.chdir(self.working_directory)

            # Set up environment
            original_env = dict(os.environ)
            os.environ.update(self.environment)

            # Add python_path entries to sys.path
            original_sys_path = sys.path[:]
            for path in reversed(self.python_path):
                if path not in sys.path:
                    sys.path.insert(0, path)

            try:
                if self.module:
                    self._run_module_mode()
                else:
                    self._run_file_mode()
            finally:
                # Restore sys.path, environment and directory
                sys.path[:] = original_sys_path
                os.environ.clear()
                os.environ.update(original_env)
                os.chdir(original_cwd)

        except Exception as e:
            self.status = SessionStatus.ERROR
            self.output_buffer.write(f"Debug worker error: {str(e)}\n")
        finally:
            if self.status != SessionStatus.ERROR:
                self.status = SessionStatus.TERMINATED

    def _run_module_mode(self):
        """Run target as a module (like python -m), skipping import machinery."""
        import importlib.util
        import importlib

        importlib.invalidate_caches()

        original_argv = sys.argv[:]
        sys.argv = [self.target_file] + self.args

        try:
            spec = importlib.util.find_spec(self.target_file)
            if spec and spec.origin:
                # Configure pdb to skip import machinery and start at user code
                self.pdb_instance.mainpyfile = self.pdb_instance.canonic(spec.origin)
                self.pdb_instance._wait_for_mainpyfile = True

                with open(spec.origin, 'r') as f:
                    code = compile(f.read(), spec.origin, 'exec')
                self.pdb_instance.run(code, {'__name__': '__main__', '__file__': spec.origin})
            else:
                raise ModuleNotFoundError(f"Cannot find module: {self.target_file}")
        except SystemExit:
            pass
        except Exception as e:
            self.output_buffer.write(f"Module error: {str(e)}\n")
        finally:
            sys.argv = original_argv

    def _run_file_mode(self):
        """Run target as a file."""
        target_path = Path(self.target_file)
        if not target_path.is_absolute():
            target_path = Path(self.working_directory) / self.target_file

        with open(target_path, 'r') as f:
            code = compile(f.read(), str(target_path), 'exec')

        original_argv = sys.argv[:]
        sys.argv = [str(target_path)] + self.args

        try:
            self.pdb_instance.run(code, {'__name__': '__main__', '__file__': str(target_path)})
        except SystemExit:
            pass
        except Exception as e:
            self.output_buffer.write(f"Script error: {str(e)}\n")
        finally:
            sys.argv = original_argv

    def set_breakpoint(self, filename: str, line_number: int,
                       condition: Optional[str] = None, temporary: bool = False,
                       remove: bool = False) -> Dict[str, Any]:
        """Set or remove a breakpoint."""
        try:
            with self._lock:
                breakpoint_id = f"{filename}:{line_number}"

                if remove:
                    if breakpoint_id in self.breakpoints:
                        self._pdb_ready_event.clear()
                        self.command_queue.put(f"clear {filename}:{line_number}")
                        # Wait for pdb to process
                        self._pdb_ready_event.wait(timeout=5.0)
                        del self.breakpoints[breakpoint_id]
                        self._update_activity()
                        self.logger.log_breakpoint_removed(self.session_id, filename, line_number)
                        return {
                            "success": True,
                            "message": f"Breakpoint removed at {filename}:{line_number}",
                            "breakpoint_id": None
                        }
                    else:
                        return {
                            "success": False,
                            "message": f"No breakpoint found at {filename}:{line_number}",
                            "breakpoint_id": None
                        }
                else:
                    # Set breakpoint - pdb uses "if condition" syntax
                    cmd = f"break {filename}:{line_number}"
                    if condition:
                        cmd += f" if {condition}"
                    if temporary:
                        cmd = f"tbreak {filename}:{line_number}"
                        if condition:
                            cmd += f" if {condition}"

                    self._pdb_ready_event.clear()
                    self.command_queue.put(cmd)
                    # Wait for pdb to process and be ready
                    self._pdb_ready_event.wait(timeout=5.0)

                    self.breakpoints[breakpoint_id] = {
                        "filename": filename,
                        "line_number": line_number,
                        "condition": condition,
                        "temporary": temporary,
                        "created_at": datetime.now().isoformat()
                    }

                    self._update_activity()
                    # Mark output position so next command doesn't see breakpoint message
                    self._mark_output_position()
                    self.logger.log_breakpoint_set(self.session_id, filename, line_number, condition, temporary)

                    return {
                        "success": True,
                        "message": f"Breakpoint set at {filename}:{line_number}",
                        "breakpoint_id": breakpoint_id
                    }

        except Exception as e:
            self.logger.log_error_occurred(self.session_id, "set_breakpoint", str(e))
            return {
                "success": False,
                "message": f"Failed to set breakpoint: {str(e)}",
                "breakpoint_id": None
            }

    def step(self, step_type: StepType, count: int = 1,
             line_number: Optional[int] = None) -> Dict[str, Any]:
        """Execute stepping operations, repeating for count.

        Since pdb doesn't support 'step N' or 'next N' syntax, we loop
        to execute multiple steps when count > 1.

        For CONTINUE: Wait up to 1 second. If completes, return result.
                      If not, return "running" and listen in background.
        For STEP/NEXT: Waits for each step, returns combined output.
        """
        # Continue uses smart timeout - wait up to 1 second
        if step_type == StepType.CONTINUE:
            return self._execute_continue_with_timeout(line_number)

        # Commands that don't support count - only execute once
        if step_type in [StepType.RETURN, StepType.UNTIL]:
            count = 1

        # Ensure count is at least 1
        count = max(1, count)

        # Mark position at start to capture all output from all steps
        self._mark_output_position()

        last_result = None
        steps_executed = 0

        for i in range(count):
            result = self._execute_single_step(step_type, line_number, wait_for_completion=True)
            last_result = result
            steps_executed = i + 1

            # Stop if session terminated or error
            if not result["success"]:
                break
            if self.status == SessionStatus.TERMINATED:
                break

        # Get all output from all steps
        if last_result:
            last_result["output"] = self._get_recent_output() or last_result.get("output", "")
            if count > 1:
                last_result["_steps_executed"] = steps_executed

        return last_result if last_result else {
            "success": False,
            "current_file": None,
            "current_line": None,
            "current_function": None,
            "status": self.status.value,
            "output": "No steps executed"
        }

    def step_until_breakpoint(self, use_step: bool = False, max_steps: int = 100) -> Dict[str, Any]:
        """Step/next in batches until a breakpoint is hit, program terminates, or batch completes.

        Returns after each batch so MCP doesn't block. Call repeatedly until hit_breakpoint=True
        or status=terminated.

        Args:
            use_step: If True, use 'step' (into functions). If False, use 'next' (over).
            max_steps: Steps per batch (default 100). Keep small for responsiveness.

        Returns:
            Result dict with output from this batch. Check 'hit_breakpoint' and 'status'.
        """
        step_type = StepType.STEP if use_step else StepType.NEXT
        command = "step" if use_step else "next"

        # Rolling window of last 30 lines for this batch
        output_window: deque = deque(maxlen=30)

        steps_executed = 0
        hit_breakpoint = False

        # Wait for pdb to be ready before starting (ensure clean state)
        if not self._pdb_ready_event.wait(timeout=2.0):
            # Check if already terminated
            if self.debug_thread and not self.debug_thread.is_alive():
                self.status = SessionStatus.TERMINATED
                return {
                    "success": True,
                    "status": "terminated",
                    "steps_executed": 0,
                    "hit_breakpoint": False,
                    "file": self.current_file or "(unknown)",
                    "line": self.current_line or 0,
                    "function": self.current_function or "<module>",
                    "output": "(session ended)"
                }

        for i in range(max_steps):
            # Mark position to capture only this step's output
            self._mark_output_position()

            # Clear event and send command
            self._pdb_ready_event.clear()
            self.command_queue.put(command)
            self.status = SessionStatus.RUNNING

            # Wait for this step to complete (short timeout per step)
            if not self._wait_for_pdb_ready(timeout=5.0):
                if self.status == SessionStatus.TERMINATED:
                    break
                # Timeout on single step - something stuck, return what we have
                break

            steps_executed = i + 1

            # Update location
            if self._pdb_ready_event.is_set():
                self.status = SessionStatus.PAUSED
                self._update_current_location()

            # Get output from this step
            step_output = self._get_recent_output()
            if step_output:
                # Format output: replace bare "(Pdb)" prompt with "(Pdb) command"
                lines = step_output.rstrip().split('\n')
                for line in lines:
                    if line.strip() == '(Pdb)':
                        output_window.append(f"(Pdb) {command}")
                    else:
                        output_window.append(line)

            # Check for termination
            if self.status == SessionStatus.TERMINATED:
                break

            # Check if we hit a breakpoint by line number only
            if self._is_at_breakpoint():
                hit_breakpoint = True
                break

        # Build final output from rolling window
        final_output = '\n'.join(output_window)

        self.logger.log_step_operation(self.session_id, f"step_until_breakpoint({command})",
                                       steps_executed, {"hit_breakpoint": hit_breakpoint})

        return {
            "success": True,
            "status": self.status.value,
            "steps_executed": steps_executed,
            "hit_breakpoint": hit_breakpoint,
            "file": self.current_file or "(unknown)",
            "line": self.current_line or 0,
            "function": self.current_function or "<module>",
            "output": final_output
        }

    def _is_at_breakpoint(self) -> bool:
        """Check if current location matches any known breakpoint."""
        if not self.current_file or not self.current_line:
            return False

        # Normalize current file path for comparison
        current_path = Path(self.current_file).resolve() if self.current_file else None

        for bp_id, bp_info in self.breakpoints.items():
            bp_file = bp_info.get("filename", "")
            bp_line = bp_info.get("line_number", 0)

            # Check line number first (fast)
            if bp_line != self.current_line:
                continue

            # Check file path (handle both absolute and relative)
            bp_path = Path(bp_file)
            if bp_path.is_absolute():
                bp_path = bp_path.resolve()
            else:
                # Try to resolve relative path
                bp_path = (Path(self.working_directory) / bp_file).resolve()

            # Match by resolved path or by filename
            if current_path and (current_path == bp_path or
                                 current_path.name == Path(bp_file).name):
                return True

        return False

    def _execute_continue_with_timeout(self, line_number: Optional[int] = None) -> Dict[str, Any]:
        """Execute continue with smart 1-second timeout.

        - Wait up to 1 second for completion
        - If completes within 1s, return result immediately (no "running" message)
        - If not, return "running" and start background listener
        - Background listener updates _continue_result when done
        """
        try:
            with self._lock:
                current_file = self.current_file or "(starting)"
                current_line = self.current_line or 0
                current_function = self.current_function or "<module>"

                if self.status == SessionStatus.TERMINATED:
                    return {
                        "success": True,
                        "status": "terminated",
                        "file": current_file,
                        "line": current_line,
                        "function": current_function,
                        "output": "(session ended)"
                    }

                command = "continue"

                # Mark position and clear events
                self._mark_output_position()
                self._pdb_ready_event.clear()
                self._continue_ready_event.clear()
                self._continue_result = None

                # Echo just the command (pdb already outputs its prompt)
                self.output_buffer.write(f"{command}\n")

                # Send command to debugger
                self.command_queue.put(command)
                self.status = SessionStatus.RUNNING
                self._update_activity()

            # Wait up to 1 second outside lock
            completed = self._pdb_ready_event.wait(timeout=1.0)

            with self._lock:
                if completed or self.status == SessionStatus.TERMINATED:
                    # Completed within 1 second - return result immediately
                    new_output = self._get_recent_output()

                    if self._pdb_ready_event.is_set():
                        self.status = SessionStatus.PAUSED
                        self._update_current_location()

                    self.logger.log_step_operation(self.session_id, "continue", 1,
                                                   {"status": self.status.value, "command": command})

                    return {
                        "success": True,
                        "status": self.status.value,
                        "command": command,
                        "file": self.current_file or current_file,
                        "line": self.current_line or current_line,
                        "function": self.current_function or current_function,
                        "output": new_output or "(continued)"
                    }
                else:
                    # Still running - start background listener
                    self._start_background_listener()

                    self.logger.log_step_operation(self.session_id, "continue", 1,
                                                   {"status": "running", "command": command})

                    return {
                        "success": True,
                        "status": "running",
                        "command": command,
                        "file": current_file,
                        "line": current_line,
                        "function": current_function,
                        "output": "(running in background...)"
                    }

        except Exception as e:
            return {
                "success": False,
                "status": "error",
                "file": self.current_file or "(unknown)",
                "line": self.current_line or 0,
                "function": self.current_function or "(unknown)",
                "output": f"Continue error: {str(e)}"
            }

    def _start_background_listener(self):
        """Start background thread to listen for continue completion."""
        if self._background_listener and self._background_listener.is_alive():
            return  # Already running

        def listener():
            # Wait for pdb to be ready (no timeout - will complete when breakpoint hit or terminated)
            self._pdb_ready_event.wait()

            with self._lock:
                new_output = self._get_recent_output()

                if self._pdb_ready_event.is_set():
                    self.status = SessionStatus.PAUSED
                    self._update_current_location()

                self._continue_result = {
                    "success": True,
                    "status": self.status.value,
                    "file": self.current_file or "(unknown)",
                    "line": self.current_line or 0,
                    "function": self.current_function or "<module>",
                    "output": new_output or "(completed)"
                }
                self._continue_ready_event.set()

        self._background_listener = threading.Thread(target=listener, daemon=True)
        self._background_listener.start()

    def get_continue_result(self) -> Optional[Dict[str, Any]]:
        """Get result from background continue if available.

        Returns None if continue is still running, result dict if completed.
        Non-blocking - call this to check if async continue finished.
        """
        if self._continue_ready_event.is_set():
            return self._continue_result
        return None

    def _execute_single_step(self, step_type: StepType,
                              line_number: Optional[int] = None,
                              wait_for_completion: bool = True) -> Dict[str, Any]:
        """Execute a single stepping operation.

        Args:
            step_type: Type of step (next, step, continue, etc.)
            line_number: Optional line number for 'until' command
            wait_for_completion: If True, wait for pdb to complete and return output.
                                If False, return immediately (for continue).
        """
        try:
            with self._lock:
                # Get current location before command
                current_file = self.current_file or "(starting)"
                current_line = self.current_line or 0
                current_function = self.current_function or "<module>"

                # Check if session already terminated
                if self.status == SessionStatus.TERMINATED:
                    return {
                        "success": True,
                        "status": "terminated",
                        "file": current_file,
                        "line": current_line,
                        "function": current_function,
                        "output": "(session ended)"
                    }

                if step_type == StepType.NEXT:
                    command = "next"
                elif step_type == StepType.STEP:
                    command = "step"
                elif step_type == StepType.CONTINUE:
                    command = "continue"
                elif step_type == StepType.UNTIL:
                    command = f"until {line_number}" if line_number else "until"
                elif step_type == StepType.RETURN:
                    command = "return"
                else:
                    raise ValueError(f"Unknown step type: {step_type}")

                # For non-waiting calls, mark position to capture new output
                # For waiting calls, caller is responsible for marking (to capture all steps)
                if not wait_for_completion:
                    self._mark_output_position()

                # Clear event before sending command (pdb will set it when ready for next input)
                self._pdb_ready_event.clear()

                # Echo just the command (pdb already outputs its prompt)
                self.output_buffer.write(f"{command}\n")

                # Send command to debugger
                self.command_queue.put(command)

                # Set status to RUNNING
                self.status = SessionStatus.RUNNING
                self._update_activity()

                # For non-waiting calls, return immediately
                if not wait_for_completion:
                    self.logger.log_step_operation(self.session_id, step_type.value, 1,
                                                   {"status": "running", "command": command})
                    return {
                        "success": True,
                        "status": "running",
                        "command": command,
                        "file": current_file,
                        "line": current_line,
                        "function": current_function,
                        "output": "(running...)"
                    }

                # Wait for pdb to be ready (command completed)
                if not self._wait_for_pdb_ready(timeout=30.0):
                    # Check if terminated
                    if self.status == SessionStatus.TERMINATED:
                        return {
                            "success": True,
                            "status": "terminated",
                            "file": current_file,
                            "line": current_line,
                            "function": current_function,
                            "output": self._get_recent_output() or "(terminated)"
                        }

                # Get only the NEW output from this command
                new_output = self._get_recent_output()

                # Update status
                if self._pdb_ready_event.is_set():
                    self.status = SessionStatus.PAUSED
                    self._update_current_location()

                self.logger.log_step_operation(self.session_id, step_type.value, 1,
                                               {"status": self.status.value, "command": command})

                return {
                    "success": True,
                    "status": self.status.value,
                    "command": command,
                    "file": self.current_file or current_file,
                    "line": self.current_line or current_line,
                    "function": self.current_function or current_function,
                    "output": new_output or f"(Pdb) {command}"
                }

        except Exception as e:
            return {
                "success": False,
                "status": "error",
                "file": self.current_file or "(unknown)",
                "line": self.current_line or 0,
                "function": self.current_function or "(unknown)",
                "output": f"Step error: {str(e)}"
            }

    def _wait_for_pdb_ready(self, timeout: float = 30.0) -> bool:
        """Wait for pdb to be ready for input with robust termination detection.

        Returns True if pdb prompt detected, False if timeout or termination.
        Checks both the event signal AND thread health to avoid hangs.
        """
        start_time = time.time()
        check_interval = 0.1  # Check every 100ms

        while time.time() - start_time < timeout:
            # Check if event was set (pdb waiting for input)
            if self._pdb_ready_event.wait(timeout=check_interval):
                return True

            # Check if debug thread died (program ended, crashed, etc.)
            if self.debug_thread and not self.debug_thread.is_alive():
                self._debug("Debug thread not alive - session ended")
                self.status = SessionStatus.TERMINATED
                return False

            # Check if stop event was set
            if self._stop_event.is_set():
                self._debug("Stop event set - terminating wait")
                return False

            # Check output for prompt pattern as fallback
            output = self._get_recent_output()
            if output and output.rstrip().endswith('(Pdb)'):
                self._debug("Prompt detected in output")
                return True

        self._debug(f"Timeout waiting for pdb after {timeout}s")
        return False

    def _evaluate_watches(self) -> Dict[str, str]:
        """Evaluate all watched expressions and return their values."""
        watch_values = {}
        for watch_id, watch_info in self.watchlist.items():
            expression = watch_info["expression"]
            self._mark_output_position()
            self._pdb_ready_event.clear()
            self.command_queue.put(f"p {expression}")
            self._pdb_ready_event.wait(timeout=5)  # Shorter timeout for simple print
            output = self._get_recent_output()
            # Extract just the value from pdb output
            value = self._parse_print_output(output)
            watch_info["last_value"] = value
            watch_values[expression] = value
        return watch_values

    def _parse_print_output(self, output: str) -> str:
        """Parse pdb print command output to extract the value."""
        lines = output.strip().split('\n')
        for line in lines:
            line = line.strip()
            # Skip prompt lines
            if line.startswith('(Pdb)') or not line:
                continue
            return line
        return output.strip()

    def inspect(self, expression: str, frame_level: int = 0) -> Dict[str, Any]:
        """Inspect a variable or expression."""
        try:
            with self._lock:
                self._mark_output_position()
                self._pdb_ready_event.clear()

                if frame_level > 0:
                    self.command_queue.put(f"up {frame_level}")

                self.command_queue.put(f"p {expression}")
                self.command_queue.put(f"whatis {expression}")

                if frame_level > 0:
                    self.command_queue.put(f"down {frame_level}")

                # Wait for pdb to finish all queued commands
                if not self._pdb_ready_event.wait(timeout=30):
                    self._debug("Warning: Timeout waiting for pdb to be ready")
                output = self._get_recent_output()
                self._update_activity()

                # Parse value and type from output
                value = self._parse_print_output(output)
                type_name = self._parse_type_output(output)

                result = {
                    "expression": expression,
                    "value": value,
                    "type_name": type_name,
                    "repr_value": value,
                    "success": True,
                    "error_message": None
                }

                self.logger.log_variable_inspection(self.session_id, expression, result)
                return result

        except Exception as e:
            return {
                "expression": expression,
                "value": None,
                "type_name": "error",
                "repr_value": "",
                "success": False,
                "error_message": str(e)
            }

    def _parse_type_output(self, output: str) -> str:
        """Parse pdb whatis command output to extract the type."""
        for line in output.split('\n'):
            if '<class' in line or '<type' in line:
                return line.strip()
        return "unknown"

    def execute_command(self, command: str) -> Dict[str, Any]:
        """Execute arbitrary PDB command."""
        try:
            with self._lock:
                self._mark_output_position()
                self._pdb_ready_event.clear()
                self.command_queue.put(command)
                # Wait for pdb to finish executing (timeout 30s)
                if not self._pdb_ready_event.wait(timeout=30):
                    self._debug("Warning: Timeout waiting for pdb to be ready")
                output = self._get_recent_output()
                self._update_activity()

                result = {
                    "command": command,
                    "output": output,
                    "success": True,
                    "error_message": None
                }

                self.logger.log_command_execution(self.session_id, command, result)
                return result

        except Exception as e:
            return {
                "command": command,
                "output": "",
                "success": False,
                "error_message": str(e)
            }

    def get_stack_trace(self) -> Dict[str, Any]:
        """Get the current stack trace."""
        try:
            with self._lock:
                self._mark_output_position()
                self._pdb_ready_event.clear()
                self.command_queue.put("where")
                if not self._pdb_ready_event.wait(timeout=30):
                    self._debug("Warning: Timeout waiting for pdb to be ready")
                output = self._get_recent_output()
                self._update_activity()

                # Parse stack frames from output
                frames = self._parse_stack_trace(output)

                return {
                    "success": True,
                    "frames": frames,
                    "raw_output": output
                }

        except Exception as e:
            return {
                "success": False,
                "frames": [],
                "raw_output": "",
                "error": str(e)
            }

    def _parse_stack_trace(self, output: str) -> List[Dict[str, Any]]:
        """Parse pdb 'where' command output into structured frames."""
        frames = []
        frame_pattern = r'^\s*(?:->)?\s*(.+?)\((\d+)\)(.+)$'

        for line in output.split('\n'):
            line = line.strip()
            if not line or line.startswith('(Pdb)'):
                continue
            match = re.match(frame_pattern, line)
            if match:
                frames.append({
                    "file": match.group(1),
                    "line": int(match.group(2)),
                    "context": match.group(3),
                    "is_current": line.startswith('->')
                })

        return frames

    def add_watch(self, expression: str) -> Dict[str, Any]:
        """Add an expression to the watch list."""
        try:
            with self._lock:
                watch_id = expression

                if watch_id in self.watchlist:
                    return {
                        "success": True,
                        "message": f"Watch already exists for: {expression}",
                        "watch_id": watch_id,
                        "action": "exists"
                    }

                self.command_queue.put(f"display {expression}")

                self.watchlist[watch_id] = {
                    "expression": expression,
                    "last_value": None,
                    "created_at": datetime.now().isoformat()
                }

                self._update_activity()

                return {
                    "success": True,
                    "message": f"Watch added for: {expression}",
                    "watch_id": watch_id,
                    "action": "added"
                }

        except Exception as e:
            return {
                "success": False,
                "message": f"Failed to add watch: {str(e)}",
                "watch_id": None,
                "action": "error"
            }

    def remove_watch(self, expression: str) -> Dict[str, Any]:
        """Remove an expression from the watch list."""
        try:
            with self._lock:
                watch_id = expression

                if watch_id not in self.watchlist:
                    return {
                        "success": False,
                        "message": f"No watch found for: {expression}",
                        "watch_id": None,
                        "action": "not_found"
                    }

                self.command_queue.put(f"undisplay {expression}")
                del self.watchlist[watch_id]
                self._update_activity()

                return {
                    "success": True,
                    "message": f"Watch removed for: {expression}",
                    "watch_id": watch_id,
                    "action": "removed"
                }

        except Exception as e:
            return {
                "success": False,
                "message": f"Failed to remove watch: {str(e)}",
                "watch_id": None,
                "action": "error"
            }

    def list_watches(self) -> Dict[str, Any]:
        """List all watched expressions."""
        try:
            with self._lock:
                watches = []
                for watch_id, watch_info in self.watchlist.items():
                    watches.append({
                        "watch_id": watch_id,
                        "expression": watch_info["expression"],
                        "last_value": watch_info.get("last_value"),
                        "created_at": watch_info["created_at"]
                    })

                return {
                    "success": True,
                    "watches": watches,
                    "count": len(watches)
                }

        except Exception as e:
            return {
                "success": False,
                "watches": [],
                "count": 0,
                "error": str(e)
            }

    def clear_watches(self) -> Dict[str, Any]:
        """Clear all watched expressions."""
        try:
            with self._lock:
                count = len(self.watchlist)

                for expression in list(self.watchlist.keys()):
                    self.command_queue.put(f"undisplay {expression}")

                self.watchlist.clear()
                self._update_activity()

                return {
                    "success": True,
                    "message": f"Cleared {count} watches",
                    "cleared_count": count
                }

        except Exception as e:
            return {
                "success": False,
                "message": f"Failed to clear watches: {str(e)}",
                "cleared_count": 0
            }

    def get_watch_values(self) -> Dict[str, Any]:
        """Get current values of all watched expressions."""
        try:
            with self._lock:
                watch_values = self._evaluate_watches()

                return {
                    "success": True,
                    "values": watch_values,
                    "count": len(watch_values)
                }

        except Exception as e:
            return {
                "success": False,
                "values": {},
                "count": 0,
                "error": str(e)
            }

    def get_output(self) -> str:
        """Get debugging output."""
        return self.output_buffer.getvalue()

    def get_status(self) -> Dict[str, Any]:
        """Non-blocking status check.

        Returns current execution state without blocking.
        Use this to poll for when pdb is ready for next command.

        If a background continue completed, returns that result automatically.
        Returns only NEW output since last command was sent.
        """
        # Check if background continue completed
        if self._continue_ready_event.is_set() and self._continue_result:
            result = self._continue_result
            # Clear for next operation
            self._continue_result = None
            self._continue_ready_event.clear()
            return result

        # Check if debug thread died
        if self.debug_thread and not self.debug_thread.is_alive():
            self.status = SessionStatus.TERMINATED

        # Check if pdb is waiting for input (means it paused at breakpoint or step)
        if self.status == SessionStatus.RUNNING and self._pdb_ready_event.is_set():
            self.status = SessionStatus.PAUSED
            # Update location now that we're paused
            self._update_current_location()

        # Get only NEW output since last marked position (from last command)
        new_output = self._get_recent_output()

        # If no new output but we're paused/terminated, show a status message
        if not new_output:
            if self.status == SessionStatus.TERMINATED:
                new_output = "(terminated)"
            elif self.status == SessionStatus.PAUSED:
                new_output = "(paused)"
            elif self.status == SessionStatus.RUNNING:
                new_output = "(running...)"
            else:
                new_output = "(no output)"

        return {
            "status": self.status.value,
            "file": self.current_file or "(unknown)",
            "line": self.current_line or 0,
            "function": self.current_function or "<module>",
            "output": new_output
        }

    def tail(self, n: int = 30) -> str:
        """Get last n lines from buffer (like tail -n).

        Non-blocking - returns whatever is currently in buffer.
        """
        current_pos = self.output_buffer.tell()
        self.output_buffer.seek(0)
        content = self.output_buffer.read()
        self.output_buffer.seek(current_pos)  # Restore position

        if content:
            lines = content.rstrip('\n').split('\n')
            return '\n'.join(lines[-n:])
        return ""

    def interrupt(self) -> Dict[str, Any]:
        """Interrupt running execution.

        Requests pdb to pause at next opportunity.
        """
        if self.status != SessionStatus.RUNNING:
            return {"success": False, "error": f"Not running (status={self.status.value})"}

        try:
            # Signal pdb to stop at next trace event by setting trace
            if self.pdb_instance:
                # Force a break by setting the trace function
                self.pdb_instance.set_trace()

            return {"success": True, "message": "Interrupt requested. Poll status to confirm paused."}

        except Exception as e:
            return {"success": False, "error": str(e)}

    def _persist_if_needed(self):
        """Dump buffer to file if over 100MB threshold.

        Called automatically during output reads.
        """
        current_size = self.output_buffer.tell()

        if current_size >= self._PERSIST_THRESHOLD:
            self._debug(f"Buffer size {current_size} exceeds threshold, persisting to file")

            # Open file if not already
            if self._file_handle is None:
                self._file_handle = open(self._output_file, 'a', encoding='utf-8', buffering=65536)

            # Write entire buffer to file
            self.output_buffer.seek(0)
            content = self.output_buffer.read()
            self._file_handle.write(content)
            self._file_handle.flush()
            self._bytes_written_to_file += len(content.encode('utf-8'))

            # Reset StringIO buffer
            self.output_buffer = StringIO()
            self._last_output_position = 0

            self._debug(f"Persisted {len(content)} chars to {self._output_file}")

    def get_session_info(self) -> Dict[str, Any]:
        """Get session information."""
        return {
            "session_id": self.session_id,
            "status": self.status.value,
            "target_file": self.target_file,
            "current_file": self.current_file,
            "current_line": self.current_line,
            "current_function": self.current_function,
            "breakpoints": list(self.breakpoints.values()),
            "created_at": self.created_at,
            "last_activity": self.last_activity
        }

    def terminate(self) -> Dict[str, Any]:
        """Terminate the debugging session without deadlock.

        Critical: Must NOT hold lock while calling join() to avoid deadlock
        with the debug thread which might need the lock.
        """
        try:
            # Signal stop FIRST (atomic, before any locks)
            self._stop_event.set()

            # Send quit command to pdb (queue operations are thread-safe)
            if self.pdb_instance:
                self.command_queue.put("quit")

            # Set the ready event in case anything is waiting on it
            self._pdb_ready_event.set()

            # Get thread reference before any locks
            thread = self.debug_thread

            # Wait for thread WITHOUT holding lock to avoid deadlock
            if thread and thread.is_alive():
                thread.join(timeout=5.0)

                # If thread still alive, log warning (force kill not really possible)
                if thread.is_alive():
                    self._debug("Warning: Debug thread did not terminate in 5s")

            # Terminate subprocess if any (shouldn't be the case for in-process pdb)
            if self.process:
                try:
                    self.process.terminate()
                except Exception:
                    pass  # Process may already be dead

            # Now briefly acquire lock for state update
            with self._lock:
                self.status = SessionStatus.TERMINATED
                self._update_activity()

            self.logger.log_session_terminated(self.session_id, "manual")

            return {
                "success": True,
                "message": "Debugging session terminated",
                "session_id": self.session_id
            }

        except Exception as e:
            # Ensure status is set even on error
            self.status = SessionStatus.TERMINATED
            return {
                "success": False,
                "message": f"Failed to terminate session: {str(e)}",
                "session_id": self.session_id
            }

    def _update_current_location(self):
        """Update current debugging location by parsing pdb output."""
        output = self._get_recent_output()

        if not output:
            return

        # Try multiple patterns for different pdb output formats
        patterns = [
            r'> (.+?)\((\d+)\)(\S+)\(\)',       # Standard: > /path/file.py(42)func()
            r'> (.+?)\((\d+)\)(<[^>]+>)\(\)',   # Module: > <string>(1)<module>()
            r'> (.+?)\((\d+)\)([^(\s]+)',       # Flexible: > file.py(42)anything
            r'> (.+?)\((\d+)\)',                # Minimal: > file.py(42)
        ]

        for pattern in patterns:
            match = re.search(pattern, output)
            if match:
                groups = match.groups()
                self.current_file = groups[0]
                self.current_line = int(groups[1])
                if len(groups) >= 3:
                    self.current_function = groups[2]
                break

        # Fallback: try arrow format for line number
        if self.current_line is None:
            arrow_match = re.search(r'-->\s*(\d+)', output)
            if arrow_match:
                self.current_line = int(arrow_match.group(1))

    def _update_activity(self):
        """Update last activity timestamp."""
        self.last_activity = datetime.now().isoformat()

    def _mark_output_position(self):
        """Mark current buffer position to track new output."""
        self.output_buffer.seek(0, 2)
        self._last_output_position = self.output_buffer.tell()

    def _get_recent_output(self) -> str:
        """Get output written since last mark."""
        self.output_buffer.seek(0, 2)
        end_pos = self.output_buffer.tell()

        start_pos = getattr(self, '_last_output_position', 0)
        if start_pos < end_pos:
            self.output_buffer.seek(start_pos)
            output = self.output_buffer.read(end_pos - start_pos)
            # Check if we need to persist to file
            self._persist_if_needed()
            return output
        return ""

    def _get_all_output(self) -> str:
        """Get all output from buffer."""
        self.output_buffer.seek(0)
        return self.output_buffer.read()
