"""Persistent per-session file logger for pro-debugger.

Each debug session gets its own log file that captures ALL output
non-truncated. Log files are stored in a configurable directory
with automatic retention/cleanup.

Config lives at: <pro-debugger-root>/config.json
Logs live at:    ~/.claude/servers/pro-debugger/session-logs/
"""

import json
import os
import time
from datetime import datetime, timedelta
from pathlib import Path
from threading import Lock
from typing import Optional


# Default config values
_DEFAULTS = {
    "enabled": True,
    "log_directory": "~/.claude/servers/pro-debugger/session-logs",
    "retention_days": 7,
    "max_log_size_mb": 100,
    "max_total_size_mb": 500,
}


def _load_config() -> dict:
    """Load config from config.json next to the pdb-rest-gateway root."""
    config_paths = [
        Path(__file__).resolve().parents[3] / "config.json",  # src/../../../config.json
        Path(os.environ.get("PRO_DEBUGGER_CONFIG", "")),
    ]
    for p in config_paths:
        if p.is_file():
            try:
                with open(p) as f:
                    data = json.load(f)
                return {**_DEFAULTS, **data.get("session_logs", {})}
            except Exception:
                pass
    return dict(_DEFAULTS)


def _resolve_log_dir(cfg: dict) -> Path:
    """Resolve log directory path (expand ~)."""
    return Path(os.path.expanduser(cfg["log_directory"]))


class SessionFileLogger:
    """Writes all output for one debug session to a persistent log file.

    Usage::

        logger = SessionFileLogger(session_id, target_file)
        logger.write("some output line")
        logger.write_event("stopped", {"reason": "breakpoint"})
        logger.close()
    """

    def __init__(self, session_id: str, target_file: str):
        self._cfg = _load_config()
        self._lock = Lock()
        self._fh = None
        self._closed = False
        self.session_id = session_id
        self.log_path: Optional[Path] = None

        if not self._cfg.get("enabled", True):
            return

        log_dir = _resolve_log_dir(self._cfg)
        log_dir.mkdir(parents=True, exist_ok=True)

        # Cleanup old logs before opening new one
        _cleanup_old_logs(log_dir, self._cfg)

        # File name: <date>_<time>_<short-id>_<target>.log
        ts = datetime.now().strftime("%Y%m%d_%H%M%S")
        short_id = session_id[:8]
        safe_target = target_file.replace("/", "_").replace("\\", "_").replace(".", "_")[:60]
        filename = f"{ts}_{short_id}_{safe_target}.log"
        self.log_path = log_dir / filename

        try:
            self._fh = open(self.log_path, "w", encoding="utf-8", buffering=1)  # line-buffered
            self._write_header(session_id, target_file)
        except Exception:
            self._fh = None

    def _write_header(self, session_id: str, target_file: str):
        """Write session metadata header."""
        if self._fh is None:
            return
        self._fh.write(f"{'='*80}\n")
        self._fh.write(f"PRO-DEBUGGER SESSION LOG\n")
        self._fh.write(f"Session ID : {session_id}\n")
        self._fh.write(f"Target     : {target_file}\n")
        self._fh.write(f"Started    : {datetime.now().isoformat()}\n")
        self._fh.write(f"{'='*80}\n\n")

    def write(self, text: str):
        """Write output text to the log file."""
        if self._fh is None or self._closed:
            return
        with self._lock:
            try:
                ts = datetime.now().strftime("%H:%M:%S.%f")[:-3]
                for line in text.split("\n"):
                    if line:
                        self._fh.write(f"[{ts}] {line}\n")
                # Check size limit
                if self.log_path and self.log_path.stat().st_size > self._cfg["max_log_size_mb"] * 1024 * 1024:
                    self._fh.write(f"\n[LOG TRUNCATED — exceeded {self._cfg['max_log_size_mb']}MB limit]\n")
                    self._fh.flush()
                    self._closed = True
            except Exception:
                pass

    def write_event(self, event_type: str, body: dict):
        """Write a structured event to the log file."""
        if self._fh is None or self._closed:
            return
        with self._lock:
            try:
                ts = datetime.now().strftime("%H:%M:%S.%f")[:-3]
                self._fh.write(f"[{ts}] [EVENT] {event_type}: {json.dumps(body, default=str)}\n")
            except Exception:
                pass

    def write_command(self, direction: str, command: str, result: Optional[dict] = None):
        """Write a command and its result to the log file.

        Args:
            direction: 'REQUEST' or 'RESPONSE'
            command: The command name or description
            result: Optional result dict
        """
        if self._fh is None or self._closed:
            return
        with self._lock:
            try:
                ts = datetime.now().strftime("%H:%M:%S.%f")[:-3]
                if result is not None:
                    self._fh.write(f"[{ts}] [{direction}] {command}: {json.dumps(result, default=str)}\n")
                else:
                    self._fh.write(f"[{ts}] [{direction}] {command}\n")
            except Exception:
                pass

    def close(self):
        """Close the log file."""
        if self._fh is None or self._closed:
            return
        with self._lock:
            try:
                self._fh.write(f"\n{'='*80}\n")
                self._fh.write(f"Session ended: {datetime.now().isoformat()}\n")
                self._fh.write(f"{'='*80}\n")
                self._fh.close()
            except Exception:
                pass
            self._closed = True


def _cleanup_old_logs(log_dir: Path, cfg: dict):
    """Remove log files older than retention_days and enforce total size limit."""
    retention_days = cfg.get("retention_days", 7)
    max_total_mb = cfg.get("max_total_size_mb", 500)
    cutoff = datetime.now() - timedelta(days=retention_days)

    log_files = sorted(log_dir.glob("*.log"), key=lambda p: p.stat().st_mtime)

    # Remove files older than retention period
    for f in log_files:
        try:
            mtime = datetime.fromtimestamp(f.stat().st_mtime)
            if mtime < cutoff:
                f.unlink()
        except Exception:
            pass

    # Enforce total size limit (remove oldest first)
    log_files = sorted(log_dir.glob("*.log"), key=lambda p: p.stat().st_mtime)
    total_size = sum(f.stat().st_size for f in log_files)
    max_bytes = max_total_mb * 1024 * 1024

    while total_size > max_bytes and log_files:
        oldest = log_files.pop(0)
        try:
            total_size -= oldest.stat().st_size
            oldest.unlink()
        except Exception:
            pass
