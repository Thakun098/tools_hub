"""Launch Tools Hub as a portable local application."""
import json
import os
import socket
import subprocess
import sys
import threading
import time
import traceback
import urllib.request
import webbrowser


def write_startup_error():
    base = os.path.dirname(os.path.abspath(sys.executable)) if getattr(sys, "frozen", False) else os.path.dirname(os.path.abspath(__file__))
    try:
        with open(os.path.join(base, "hub_startup.log"), "a", encoding="utf-8") as log_file:
            log_file.write(traceback.format_exc())
            log_file.write("\n")
    except OSError:
        pass


def run_server(application, port):
    try:
        application.run(host="127.0.0.1", port=port, debug=False, use_reloader=False, threaded=True)
    except BaseException:
        write_startup_error()
        raise


PORT_FILE = "hub_port.txt"


def runtime_dir():
    if getattr(sys, "frozen", False):
        return os.path.dirname(os.path.abspath(sys.executable))
    return os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def port_file():
    return os.path.join(runtime_dir(), PORT_FILE)


def find_port():
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        return probe.getsockname()[1]


def port_is_free(port):
    with socket.socket() as probe:
        try:
            probe.bind(("127.0.0.1", port))
        except OSError:
            return False
        return True


def read_saved_port():
    try:
        with open(port_file(), encoding="utf-8") as handle:
            port = int(handle.read().strip())
    except (OSError, ValueError):
        return None
    return port if 0 < port < 65536 else None


def save_port(port):
    try:
        with open(port_file(), "w", encoding="utf-8") as handle:
            handle.write(str(port))
    except OSError:
        pass


def hub_running(port):
    try:
        with urllib.request.urlopen(f"http://127.0.0.1:{port}/api/hub/health", timeout=1) as response:
            health = json.load(response)
        return health.get("app") == "tools-hub" and health.get("status") == "ok"
    except Exception:
        return False


def wait_for_port_release(port, timeout=15):
    deadline = time.time() + timeout
    while time.time() < deadline and not port_is_free(port):
        time.sleep(0.1)


def restart_process():
    """Start a fresh Tools Hub on the same port, then end this one so it can take over."""
    command = [sys.executable, *sys.argv[1:]] if getattr(sys, "frozen", False) else [sys.executable, *sys.argv]
    subprocess.Popen(command, cwd=os.getcwd(), env=dict(os.environ, TOOLS_HUB_RESTARTING="1"))
    threading.Timer(0.5, os._exit, args=(0,)).start()


def choose_port(saved_port):
    if saved_port is not None and port_is_free(saved_port):
        return saved_port
    port = find_port()
    save_port(port)
    return port


def open_browser(url):
    if os.environ.get("TOOLS_HUB_NO_BROWSER") != "1":
        webbrowser.open(url)


def wait_for_server(url, timeout=15):
    deadline = time.time() + timeout
    while time.time() < deadline:
        try:
            with urllib.request.urlopen(url, timeout=0.5):
                return True
        except Exception:
            time.sleep(0.15)
    return False


def main():
    env_port = os.environ.get("PORT")
    preferred = int(env_port) if env_port else read_saved_port()
    restarting = os.environ.pop("TOOLS_HUB_RESTARTING", None) == "1"
    if restarting and preferred is not None:
        wait_for_port_release(preferred)
    elif preferred is not None and hub_running(preferred):
        url = f"http://127.0.0.1:{preferred}/"
        print(f"[hub] Tools Hub is already running on {url}")
        open_browser(url)
        return
    port = preferred if env_port else choose_port(preferred)
    os.environ["PORT"] = str(port)
    try:
        from hub.app import app
        app.config["HUB_RESTART"] = restart_process
        url = f"http://127.0.0.1:{port}/"
        print(f"[hub] Starting Tools Hub on {url}")
        server = threading.Thread(target=run_server, args=(app, port), daemon=True)
        server.start()
        if not wait_for_server(url):
            raise RuntimeError("Tools Hub server did not start within the expected time")
        if not restarting:
            open_browser(url)
        while server.is_alive():
            time.sleep(1)
    except BaseException:
        write_startup_error()
        raise
