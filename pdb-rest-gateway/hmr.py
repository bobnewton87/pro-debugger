"""Hot Module Reloading for PDB Gateway MCP Server.

Watches source files and reloads modules in-process without dropping the MCP connection.
Compatible with Python 3.10+.
"""

import importlib
import os
import sys
import threading
import time
from pathlib import Path
from typing import Callable, Dict, List, Optional, Set

try:
    from watchdog.observers import Observer
    from watchdog.events import FileSystemEventHandler, FileModifiedEvent
    WATCHDOG_AVAILABLE = True
except ImportError:
    WATCHDOG_AVAILABLE = False
    print("[HMR] watchdog not installed. Run: pip install watchdog", file=sys.stderr)


class HMRHandler(FileSystemEventHandler):
    """Handles file change events and triggers module reloads."""

    def __init__(self, watch_paths: List[Path], reload_callback: Callable[[], None],
                 debounce_seconds: float = 0.5):
        self.watch_paths = watch_paths
        self.reload_callback = reload_callback
        self.debounce_seconds = debounce_seconds
        self._last_reload = 0.0
        self._pending_reload = False
        self._lock = threading.Lock()

    def on_modified(self, event):
        if not isinstance(event, FileModifiedEvent):
            return

        # Only watch .py files
        if not event.src_path.endswith('.py'):
            return

        # Debounce rapid changes
        now = time.time()
        with self._lock:
            if now - self._last_reload < self.debounce_seconds:
                self._pending_reload = True
                return
            self._last_reload = now
            self._pending_reload = False

        print(f"[HMR] File changed: {event.src_path}", file=sys.stderr)
        self._trigger_reload()

    def _trigger_reload(self):
        """Trigger module reload in a separate thread to not block file watching."""
        threading.Thread(target=self.reload_callback, daemon=True).start()


class HotModuleReloader:
    """Manages hot module reloading for the MCP server."""

    def __init__(self, base_path: Path, module_prefix: str = "pdb_gateway"):
        self.base_path = base_path
        self.module_prefix = module_prefix
        self.observer: Optional[Observer] = None
        self._reload_callbacks: List[Callable[[], None]] = []

    def add_reload_callback(self, callback: Callable[[], None]):
        """Add a callback to be called after modules are reloaded."""
        self._reload_callbacks.append(callback)

    def get_modules_to_reload(self) -> List[str]:
        """Get list of loaded modules that should be reloaded."""
        modules = []
        for name in list(sys.modules.keys()):
            if name.startswith(self.module_prefix) or name.startswith('src.'):
                modules.append(name)
        return sorted(modules, key=lambda x: x.count('.'), reverse=True)

    def reload_modules(self):
        """Reload all watched modules."""
        modules_to_reload = self.get_modules_to_reload()

        if not modules_to_reload:
            print("[HMR] No modules to reload", file=sys.stderr)
            return

        print(f"[HMR] Reloading {len(modules_to_reload)} modules...", file=sys.stderr)

        # First, remove modules from sys.modules (in reverse dependency order)
        removed = []
        for name in modules_to_reload:
            if name in sys.modules:
                del sys.modules[name]
                removed.append(name)

        # Re-import the main modules
        try:
            # Re-import in dependency order
            for name in reversed(removed):
                try:
                    importlib.import_module(name)
                except ImportError as e:
                    print(f"[HMR] Warning: Could not reload {name}: {e}", file=sys.stderr)

            print(f"[HMR] Reloaded: {', '.join(removed)}", file=sys.stderr)

            # Call reload callbacks
            for callback in self._reload_callbacks:
                try:
                    callback()
                except Exception as e:
                    print(f"[HMR] Callback error: {e}", file=sys.stderr)

        except Exception as e:
            print(f"[HMR] Reload failed: {e}", file=sys.stderr)
            # Try to restore modules
            for name in removed:
                try:
                    importlib.import_module(name)
                except:
                    pass

    def start(self):
        """Start watching for file changes."""
        if not WATCHDOG_AVAILABLE:
            print("[HMR] Cannot start - watchdog not available", file=sys.stderr)
            return False

        watch_dir = self.base_path / "src"
        if not watch_dir.exists():
            print(f"[HMR] Watch directory not found: {watch_dir}", file=sys.stderr)
            return False

        handler = HMRHandler(
            watch_paths=[watch_dir],
            reload_callback=self.reload_modules
        )

        self.observer = Observer()
        self.observer.schedule(handler, str(watch_dir), recursive=True)
        self.observer.start()

        print(f"[HMR] Watching for changes in: {watch_dir}", file=sys.stderr)
        return True

    def stop(self):
        """Stop watching for file changes."""
        if self.observer:
            self.observer.stop()
            self.observer.join(timeout=2)
            self.observer = None
            print("[HMR] Stopped watching", file=sys.stderr)


# Global HMR instance
_hmr_instance: Optional[HotModuleReloader] = None


def setup_hmr(base_path: Path) -> Optional[HotModuleReloader]:
    """Set up HMR for the MCP server."""
    global _hmr_instance

    if not WATCHDOG_AVAILABLE:
        return None

    if _hmr_instance is not None:
        return _hmr_instance

    _hmr_instance = HotModuleReloader(base_path)
    if _hmr_instance.start():
        return _hmr_instance
    return None


def get_hmr() -> Optional[HotModuleReloader]:
    """Get the global HMR instance."""
    return _hmr_instance
