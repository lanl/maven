import os
import subprocess
import socket
import getpass
import sys
import random
import secrets
import threading

PORT_MIN = 7000
PORT_MAX = 9000

def find_available_port():
    """Return an unused localhost port in the configured range."""
    ports = list(range(PORT_MIN, PORT_MAX + 1))
    random.SystemRandom().shuffle(ports)

    for port in ports:
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as test_socket:
            try:
                # Test the same interface Streamlit will use.
                test_socket.bind(("127.0.0.1", port))
                test_socket.listen(1)
                return port
            except OSError:
                continue

    raise RuntimeError(f"No available port found between {PORT_MIN} and {PORT_MAX}.")

def main():
    APP = os.path.join(os.path.dirname(__file__), "app.py")
    # Remote: bind a random PORT on the remote host (avoids clashes between users)
    # and tunnel it to the fixed LOCAL_PORT on the user's machine.
    PORT = find_available_port()
    LOCAL_PORT = 8505

    env = os.environ.copy()
    env["PYTHONUNBUFFERED"] = "1"

    is_remote = any(os.environ.get(x) for x in ["SSH_CONNECTION", "SSH_CLIENT", "SSH_TTY"])
    if is_remote:
        remote_user = getpass.getuser()
        remote_host = socket.getfqdn() or socket.gethostname()

        print("To access MAVEN from your local computer, open a new terminal and run:")
        if os.name != "nt":
            print(f" \033[1mssh -L {LOCAL_PORT}:localhost:{PORT} {remote_user}@{remote_host}\033[0m")
        else:
            from colorama import Fore, Style, init
            init(autoreset=True)
            print(f" {Style.BRIGHT}ssh -L {LOCAL_PORT}:localhost:{PORT} {remote_user}@{remote_host}{Style.RESET_ALL}")

        print("\nIf you use PuTTY on Windows, run this in Command Prompt instead:")
        if os.name != "nt":
            print(f' \033[1mputty.exe -load "Your PuTTY Session Name" -N -T -L {LOCAL_PORT}:localhost:{PORT}\033[0m')
        else:
            print(f' {Style.BRIGHT}putty.exe -load "Your PuTTY Session Name" -N -T -L {LOCAL_PORT}:localhost:{PORT}{Style.RESET_ALL}')

        print("\nKeep the tunnel connection open while using MAVEN")
    else:
        # Local: no tunnel needed, so bind the same fixed port directly.
        PORT = 8505

        if os.name != "nt":
            subprocess.run(f"lsof -t -iTCP:{PORT} -sTCP:LISTEN | xargs -r kill -9", shell=True, 
                            check=False, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        else:
            from colorama import Fore, Style, init
            init(autoreset=True)
            subprocess.run(f'for /f "tokens=5" %a in (\'netstat -ano ^| findstr :{PORT} ^| findstr LISTENING\') do taskkill /F /PID %a >nul 2>&1',
                            shell=True, check=False, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)

    # Streamlit itself has no auth, so put a random path component in the URL
    # to stop others on the same machine/network from reaching the app via the port alone.
    secret_url_component = secrets.token_urlsafe(12)

    if os.name != "nt":
        print(f"\nOpen \033[1;34mhttp://localhost:{LOCAL_PORT}/{secret_url_component}\033[0m in your browser to launch MAVEN")
    else:
        print(f"\nOpen {Fore.BLUE}{Style.BRIGHT}http://localhost:{LOCAL_PORT}/{secret_url_component}{Style.RESET_ALL} in your browser to launch MAVEN")
    print(" It may take a few minutes to load the first time")
    print("\nTo exit, press Ctrl+C here")

    env |= {'STREAMLIT_SERVER_ADDRESS':'127.0.0.1', 
            'STREAMLIT_SERVER_PORT':f'{PORT}', 
            'STREAMLIT_SERVER_BASE_URL_PATH':f'/{secret_url_component}/',
            'STREAMLIT_SERVER_HEADLESS':'true',
            'STREAMLIT_BROWSER_GATHER_USAGE_STATS':'false'}
    cmd = [sys.executable, "-m", "streamlit", "run", APP]
    proc = subprocess.Popen(cmd, env=env, stdin=None, text=True, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, bufsize=1)

    # Send an empty line through the original terminal every 5 mins.
    heartbeat_stop = threading.Event()

    def heartbeat():
        while not heartbeat_stop.wait(300):
            print(flush=True)

    if is_remote:
        threading.Thread(target=heartbeat, daemon=True).start()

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
                or "URL: " in line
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
    finally:
        heartbeat_stop.set()
