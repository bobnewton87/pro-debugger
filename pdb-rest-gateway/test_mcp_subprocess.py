"""
Test the MCP server as an actual subprocess - exactly like Claude Code does.

This spawns mcp_server.py as a subprocess and sends JSON-RPC requests.
"""

import subprocess
import json
import sys
import os
import time
from pathlib import Path


def send_mcp_request(proc, method, params=None):
    """Send a JSON-RPC request to MCP server and get response."""
    request = {
        "jsonrpc": "2.0",
        "id": 1,
        "method": method,
    }
    if params:
        request["params"] = params

    request_str = json.dumps(request) + "\n"
    print(f"[SEND] {request_str.strip()}", file=sys.stderr)

    proc.stdin.write(request_str)
    proc.stdin.flush()

    # Read response (MCP uses JSON-RPC over stdio)
    # Response format varies - let's try to read line by line
    response_line = proc.stdout.readline()
    print(f"[RECV] {response_line.strip()}", file=sys.stderr)

    if response_line:
        try:
            return json.loads(response_line)
        except json.JSONDecodeError:
            return {"raw": response_line}
    return None


def test_mcp_server_subprocess():
    """Test MCP server running as subprocess."""
    mcp_server_path = Path(__file__).parent / "mcp_server.py"

    if not mcp_server_path.exists():
        print(f"[ERROR] MCP server not found: {mcp_server_path}")
        return False

    # Create test script
    test_script = Path(__file__).parent / "test_debug_target.py"
    test_script.write_text("x = 1\ny = 2\nz = x + y\nprint(z)\n")

    try:
        # Start MCP server as subprocess
        print("[INFO] Starting MCP server subprocess...", file=sys.stderr)
        proc = subprocess.Popen(
            [sys.executable, str(mcp_server_path)],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            bufsize=1,  # Line buffered
        )

        # Give server time to start
        time.sleep(1.0)

        # Check if process is still running
        if proc.poll() is not None:
            print(f"[ERROR] MCP server died immediately!", file=sys.stderr)
            stdout, stderr = proc.communicate()
            print(f"stdout: {stdout}", file=sys.stderr)
            print(f"stderr: {stderr}", file=sys.stderr)
            return False

        print("[INFO] MCP server running, sending requests...", file=sys.stderr)

        # Initialize (MCP protocol)
        init_response = send_mcp_request(proc, "initialize", {
            "protocolVersion": "2024-11-05",
            "capabilities": {},
            "clientInfo": {"name": "test", "version": "1.0"}
        })
        print(f"[DEBUG] Initialize response: {init_response}", file=sys.stderr)

        # List tools
        tools_response = send_mcp_request(proc, "tools/list")
        print(f"[DEBUG] Tools response: {tools_response}", file=sys.stderr)

        # Start debug session
        start_response = send_mcp_request(proc, "tools/call", {
            "name": "pdb_start_session",
            "arguments": {
                "target_file": str(test_script),
                "working_directory": str(test_script.parent),
                "module": False
            }
        })
        print(f"[DEBUG] Start session response: {start_response}", file=sys.stderr)

        # Wait for session to initialize
        time.sleep(0.5)

        # Try to extract session_id and step
        # ... (depends on response format)

        # Cleanup
        proc.terminate()
        proc.wait(timeout=5)

        # Check stderr for any errors
        stderr = proc.stderr.read()
        if stderr:
            print(f"[DEBUG] Server stderr:\n{stderr}", file=sys.stderr)

        return True

    except Exception as e:
        print(f"[ERROR] {e}", file=sys.stderr)
        import traceback
        traceback.print_exc()
        return False

    finally:
        test_script.unlink()
        if 'proc' in dir() and proc.poll() is None:
            proc.terminate()


def test_direct_pdb_in_subprocess():
    """
    Test pdb directly in a subprocess - isolate the issue.

    This runs pdb in a subprocess WITHOUT MCP, to see if pdb itself
    works in a subprocess environment.
    """
    test_runner = Path(__file__).parent / "direct_pdb_test.py"
    test_runner.write_text('''
import sys
import os

# Add src to path
sys.path.insert(0, os.path.join(os.path.dirname(__file__), 'src'))

from pdb_gateway.core.pdb_session import PdbSession
from pdb_gateway.schemas.simple_schemas import StepType
from pathlib import Path
import time

print(f"Python: {sys.executable}", file=sys.stderr)
print(f"isatty stdin={sys.stdin.isatty()} stdout={sys.stdout.isatty()}", file=sys.stderr)

# Create test script
test_script = Path(__file__).parent / "pdb_target.py"
test_script.write_text("x = 1\\ny = 2\\nz = x + y")

try:
    # Create session
    session = PdbSession(
        session_id="direct-test",
        target_file=str(test_script),
        working_directory=str(test_script.parent),
        module=False
    )

    # Start debugging
    result = session.start_debugging()
    print(f"start_debugging: {result}", file=sys.stderr)

    # Wait for thread
    time.sleep(0.5)

    # Check buffer
    output = session._get_all_output()
    print(f"Buffer before step ({len(output)} chars):", file=sys.stderr)
    print(output, file=sys.stderr)

    # Step
    step_result = session.step(StepType.STEP)
    print(f"step result: {step_result}", file=sys.stderr)

    # Check buffer again
    output = session._get_all_output()
    print(f"Buffer after step ({len(output)} chars):", file=sys.stderr)

    session.terminate()

    # Success criteria
    if step_result.get("current_line") is not None and "readline" in output.lower():
        print("SUCCESS", file=sys.stderr)
        sys.exit(0)
    else:
        print("PARTIAL - step worked but check output", file=sys.stderr)
        sys.exit(0 if step_result.get("current_line") else 1)

finally:
    test_script.unlink()
''')

    try:
        print("[INFO] Running pdb directly in subprocess...", file=sys.stderr)
        result = subprocess.run(
            [sys.executable, str(test_runner)],
            capture_output=True,
            text=True,
            timeout=30
        )

        print(f"[DEBUG] Return code: {result.returncode}", file=sys.stderr)
        print(f"[DEBUG] Stderr:\n{result.stderr}", file=sys.stderr)
        print(f"[DEBUG] Stdout:\n{result.stdout}", file=sys.stderr)

        return result.returncode == 0

    finally:
        test_runner.unlink()


if __name__ == "__main__":
    print("=" * 60)
    print("Testing MCP Server as Subprocess")
    print("=" * 60)

    print("\n--- Test 1: Direct PDB in subprocess ---")
    if test_direct_pdb_in_subprocess():
        print("[PASS] Direct PDB works in subprocess")
    else:
        print("[FAIL] Direct PDB doesn't work in subprocess")

    print("\n--- Test 2: MCP Server subprocess ---")
    if test_mcp_server_subprocess():
        print("[PASS] MCP server subprocess test completed")
    else:
        print("[FAIL] MCP server subprocess test failed")

    print("\n" + "=" * 60)
