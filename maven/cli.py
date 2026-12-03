"""
MAVEN CLI entry point.
Routes to Streamlit UI (default) or CLI commands.
"""

import os
import subprocess
import socket
import getpass
import sys

from maven.core.config import IS_REMOTE, LOCAL_PORT

APP =os.path.join(os.path.dirname(__file__), "app.py")


def launch_ui():
    """Launch Streamlit UI (original behavior)."""
    env = os.environ.copy()
    env["PYTHONUNBUFFERED"] = "1"

    if os.name != "nt":
        subprocess.run(f"lsof -t -iTCP:{LOCAL_PORT} -sTCP:LISTEN | xargs -r kill -9", shell=True,
                       check=False, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    else:
        from colorama import Fore, Style, init
        init(autoreset=True)
        subprocess.run(f'for /f "tokens=5" %a in (\'netstat -ano ^| findstr :{LOCAL_PORT} ^| findstr LISTENING\') do taskkill /F /PID %a >nul 2>&1',
                       shell=True, check=False, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)

    if IS_REMOTE:
        remote_user = getpass.getuser()
        remote_host = socket.getfqdn() or socket.gethostname()

        print("Open a new terminal window on your local machine and run:")
        if os.name != "nt":
            print(f" \033[1mssh -L {LOCAL_PORT}:localhost:{LOCAL_PORT} {remote_user}@{remote_host}\033[0m")
        else:
            print(f" {Style.BRIGHT}ssh -L {LOCAL_PORT}:localhost:{LOCAL_PORT} {remote_user}@{remote_host}{Style.RESET_ALL}")
        print(" (Leave the new terminal running while using the app)")

    if os.name != "nt":
        print(f"\nOpen \033[1;34mhttp://localhost:{LOCAL_PORT}\033[0m in your browser to launch MAVEN")
    else:
        print(f"\nOpen {Fore.BLUE}{Style.BRIGHT}http://localhost:{LOCAL_PORT}{Style.RESET_ALL} in your browser to launch MAVEN")
    print(" It may take a few minutes to load the first time")
    print("\nTo exit, press Ctrl+C here")

    cmd = [sys.executable, "-m", "streamlit", "run", APP, f"--server.port={LOCAL_PORT}", "--server.headless=true",
           "--browser.gatherUsageStats=false"]
    proc = subprocess.Popen(cmd, env=env, stdin=None, text=True, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, bufsize=1)
    try:
        for line in proc.stdout:
            line = line.rstrip("\n")
            if (
                "You can now view your Streamlit app" in line
                or "Local URL:" in line
                or "Network URL:" in line
                or "External URL:" in line
                or "For better performance" in line
                or "$ xcode-select" in line
                or "$ pip install watchdog" in line
                or "Uvicorn server started" in line
                or "Could not bind IPv6 wildcard address" in line
                or "Did not auto detect external IP" in line
                or "debugging hints" in line
                or line == ""
            ):
                continue
            print(line, flush=True)
        proc.wait()
    except KeyboardInterrupt:
        print("\n Closing MAVEN\n")
        proc.terminate()
        try:
            proc.wait(timeout=3)
        except subprocess.TimeoutExpired:
            proc.kill()
            proc.wait()


def main():
    """Main entry point - route to UI or CLI commands."""
    # If no arguments, launch Streamlit UI
    if len(sys.argv) == 1:
        launch_ui()
    else:
        # Check if first arg is a command or flag
        first_arg = sys.argv[1]

        # MCP server command (special case - doesn't use Click)
        if first_arg == 'mcp-server':
            from maven.mcp_server import main as mcp_main
            mcp_main()
            return

        # CLI commands
        commands = ['init', 
                    'project', 
                    'autofill', 
                    'datasheet',
                    'tier1', 
                    'hpc'
        ]

        # Route to CLI for:
        # - Known commands
        # - Help flags (--help, -h)
        # - Version flags (--version)
        # Let Click handle unknown commands and show proper error
        if first_arg in commands or first_arg.startswith('-'):
            from maven.cli_commands import cli
            cli()
        else:
            # Unknown command, launch UI as fallback
            print(f"Unknown command '{first_arg}', launching UI...")
            print("For CLI usage, run: maven --help")
            launch_ui()
