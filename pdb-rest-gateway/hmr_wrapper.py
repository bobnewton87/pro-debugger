#!/usr/bin/env python3
"""HMR Wrapper for MCP Server.

This wrapper maintains a stdio connection with Claude Code while allowing
the actual MCP server to be restarted on file changes.

Architecture:
- Parent process: Handles stdio with Claude Code, watches files
- Child process: The actual FastMCP server running with stdio
- On file change: Child is restarted, parent forwards pending messages

Usage:
    python hmr_wrapper.py fastmcp_server.py
"""

import json
import os
import signal
import subprocess
import sys
import threading
import time
from pathlib import Path
from queue import Queue, Empty
from typing import Optional

try:
    from watchdog.observers import Observer
    from watchdog.events import FileSystemEventHandler, FileModifiedEvent, FileCreatedEvent
    WATCHDOG_AVAILABLE = True
except ImportError:
    WATCHDOG_AVAILABLE = False


class FileChangeHandler(FileSystemEventHandler):
    """Watches for Python file changes."""

    def __init__(self, callback, debounce_ms: int = 500):
        self.callback = callback
        self.debounce_ms = debounce_ms
        self._last_event = 0
        self._lock = threading.Lock()

    def on_modified(self, event):
        self._handle_event(event)

    def on_created(self, event):
        self._handle_event(event)

    def _handle_event(self, event):
        if event.is_directory:
            return
        if not event.src_path.endswith('.py'):
            return
        # Skip __pycache__
        if '__pycache__' in event.src_path:
            return

        now = time.time() * 1000
        with self._lock:
            if now - self._last_event < self.debounce_ms:
                return
            self._last_event = now

        print(f"[HMR] Change detected: {Path(event.src_path).name}", file=sys.stderr)
        threading.Thread(target=self.callback, daemon=True).start()


class MCPProxy:
    """Proxies MCP messages between Claude Code and a restartable child server."""

    def __init__(self, server_script: str, watch_dir: str):
        self.server_script = server_script
        self.watch_dir = watch_dir
        self.child: Optional[subprocess.Popen] = None
        self.child_lock = threading.Lock()
        self.running = True
        self.restart_count = 0

        # Message queues
        self.to_child_queue: Queue = Queue()

        # Observer for file watching
        self.observer: Optional[Observer] = None

    def start_child(self):
        """Start or restart the child MCP server."""
        with self.child_lock:
            if self.child:
                self._stop_child_unsafe()

            self.restart_count += 1
            print(f"[HMR] Starting MCP server (restart #{self.restart_count})...", file=sys.stderr)

            # Find the fastmcp executable in the same directory as Python
            python_exe = sys.executable
            python_dir = os.path.dirname(python_exe)
            fastmcp_exe = os.path.join(python_dir, "fastmcp.exe")
            if not os.path.exists(fastmcp_exe):
                # Try without .exe for Unix
                fastmcp_exe = os.path.join(python_dir, "fastmcp")
            if not os.path.exists(fastmcp_exe):
                # Fallback to running via Python entry point
                fastmcp_exe = None

            if fastmcp_exe:
                cmd = [fastmcp_exe, "run", self.server_script, "--no-banner"]
            else:
                # Use the entry point directly
                cmd = [python_exe, "-c",
                       "from fastmcp.cli import app; app(['run', '" + self.server_script + "', '--no-banner'])"]

            self.child = subprocess.Popen(
                cmd,
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                cwd=os.path.dirname(os.path.abspath(self.server_script)),
                bufsize=0,  # Unbuffered
            )

            # Start threads to handle child I/O
            threading.Thread(target=self._child_stdout_reader, daemon=True).start()
            threading.Thread(target=self._child_stderr_reader, daemon=True).start()
            threading.Thread(target=self._child_stdin_writer, daemon=True).start()

            print(f"[HMR] MCP server started (pid={self.child.pid})", file=sys.stderr)

    def _stop_child_unsafe(self):
        """Stop child without acquiring lock. Must be called with lock held."""
        if self.child:
            print(f"[HMR] Stopping MCP server (pid={self.child.pid})...", file=sys.stderr)
            try:
                self.child.terminate()
                self.child.wait(timeout=2)
            except subprocess.TimeoutExpired:
                self.child.kill()
                self.child.wait()
            except Exception as e:
                print(f"[HMR] Error stopping child: {e}", file=sys.stderr)
            self.child = None

    def stop_child(self):
        """Stop the child MCP server."""
        with self.child_lock:
            self._stop_child_unsafe()

    def restart_child(self):
        """Restart the child MCP server on file change."""
        print("[HMR] Restarting MCP server...", file=sys.stderr)
        self.start_child()

    def _child_stdout_reader(self):
        """Read from child stdout and forward to our stdout (Claude Code)."""
        child = self.child
        if not child or not child.stdout:
            return

        try:
            while self.running and child.poll() is None:
                line = child.stdout.readline()
                if not line:
                    break
                # Forward to our stdout (Claude Code)
                sys.stdout.buffer.write(line)
                sys.stdout.buffer.flush()
        except Exception as e:
            if self.running:
                print(f"[HMR] stdout reader error: {e}", file=sys.stderr)

    def _child_stderr_reader(self):
        """Read from child stderr and forward to our stderr."""
        child = self.child
        if not child or not child.stderr:
            return

        try:
            while self.running and child.poll() is None:
                line = child.stderr.readline()
                if not line:
                    break
                # Decode and prefix with child indicator
                try:
                    text = line.decode('utf-8', errors='replace').rstrip()
                    if text:
                        print(f"[MCP] {text}", file=sys.stderr)
                except:
                    pass
        except Exception as e:
            if self.running:
                print(f"[HMR] stderr reader error: {e}", file=sys.stderr)

    def _child_stdin_writer(self):
        """Write queued messages to child stdin."""
        child = self.child
        if not child or not child.stdin:
            return

        try:
            while self.running and child.poll() is None:
                try:
                    data = self.to_child_queue.get(timeout=0.1)
                    child.stdin.write(data)
                    child.stdin.flush()
                except Empty:
                    continue
        except Exception as e:
            if self.running:
                print(f"[HMR] stdin writer error: {e}", file=sys.stderr)

    def _stdin_reader(self):
        """Read from our stdin (Claude Code) and queue for child."""
        try:
            while self.running:
                line = sys.stdin.buffer.readline()
                if not line:
                    break
                self.to_child_queue.put(line)
        except Exception as e:
            if self.running:
                print(f"[HMR] main stdin reader error: {e}", file=sys.stderr)

    def start_file_watcher(self):
        """Start watching for file changes."""
        if not WATCHDOG_AVAILABLE:
            print("[HMR] watchdog not available, auto-reload disabled", file=sys.stderr)
            return

        handler = FileChangeHandler(self.restart_child)
        self.observer = Observer()
        self.observer.schedule(handler, self.watch_dir, recursive=True)
        self.observer.start()
        print(f"[HMR] Watching: {self.watch_dir}", file=sys.stderr)

    def run(self):
        """Run the proxy."""
        print(f"[HMR] PDB Debugger MCP with Hot Reload", file=sys.stderr)
        print(f"[HMR] Server: {self.server_script}", file=sys.stderr)

        # Start file watcher
        self.start_file_watcher()

        # Start child server
        self.start_child()

        # Start main stdin reader
        stdin_thread = threading.Thread(target=self._stdin_reader, daemon=True)
        stdin_thread.start()

        # Wait for stdin to close (Claude Code disconnects)
        try:
            stdin_thread.join()
        except KeyboardInterrupt:
            pass
        finally:
            self.running = False
            self.stop_child()
            if self.observer:
                self.observer.stop()
                self.observer.join(timeout=1)

        print("[HMR] Shutdown complete", file=sys.stderr)


def main():
    if len(sys.argv) < 2:
        print("Usage: python hmr_wrapper.py <server_script.py>", file=sys.stderr)
        sys.exit(1)

    server_script = sys.argv[1]
    if not os.path.exists(server_script):
        # Try relative to this file
        script_dir = os.path.dirname(os.path.abspath(__file__))
        server_script = os.path.join(script_dir, sys.argv[1])

    if not os.path.exists(server_script):
        print(f"[HMR] Server script not found: {sys.argv[1]}", file=sys.stderr)
        sys.exit(1)

    # Watch the src directory
    watch_dir = os.path.join(os.path.dirname(os.path.abspath(server_script)), "src")
    if not os.path.exists(watch_dir):
        watch_dir = os.path.dirname(os.path.abspath(server_script))

    proxy = MCPProxy(server_script, watch_dir)
    proxy.run()


if __name__ == "__main__":
    main()
