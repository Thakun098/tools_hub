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

from hub.services.tray import start_tray

PORT_FILE = "hub_port.txt"
WAITRESS_THREADS = 24

_server_lock = threading.Lock()
_active_server = None
_active_app = None
_local_opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))


def runtime_dir():
    if getattr(sys, "frozen", False):
        return os.path.dirname(os.path.abspath(sys.executable))
    return os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def write_startup_error():
    base = runtime_dir()
    try:
        os.makedirs(base, exist_ok=True)
        with open(os.path.join(base, "hub_startup.log"), "a", encoding="utf-8") as log_file:
            log_file.write(traceback.format_exc())
            log_file.write("\n")
    except OSError:
        pass


def create_wsgi_server(application, port):
    """Create a production WSGI server using waitress, falling back to werkzeug."""
    try:
        from waitress.server import create_server as waitress_create_server
    except ImportError:
        waitress_create_server = None

    if waitress_create_server is not None:
        return waitress_create_server(application, host="127.0.0.1", port=port, threads=WAITRESS_THREADS)

    from werkzeug.serving import make_server

    return make_server("127.0.0.1", port, application, threaded=True)


def _close_app_tasks(application):
    if application is None:
        return
    extensions = getattr(application, "extensions", None)
    if isinstance(extensions, dict):
        tasks = extensions.get("hub_tasks")
        if tasks is not None and callable(getattr(tasks, "close", None)):
            try:
                tasks.close()
            except Exception:
                pass


def stop_server():
    """Gracefully stop the active WSGI server if one is running."""
    global _active_server, _active_app
    with _server_lock:
        srv = _active_server
        application = _active_app
        _active_server = None
        _active_app = None
    _close_app_tasks(application)
    if srv is None:
        return
    try:
        if hasattr(srv, "close") and not hasattr(srv, "serve_forever"):
            if hasattr(srv, "task_dispatcher"):
                try:
                    srv.task_dispatcher.shutdown(timeout=2)
                except Exception:
                    pass
            srv.close()
        elif hasattr(srv, "shutdown"):
            srv.shutdown()
            if hasattr(srv, "server_close"):
                srv.server_close()
        elif hasattr(srv, "close"):
            srv.close()
    except Exception:
        pass


def run_server(application, port):
    global _active_server, _active_app
    try:
        srv = create_wsgi_server(application, port)
        with _server_lock:
            _active_server = srv
            _active_app = application
        try:
            if hasattr(srv, "run"):
                srv.run()
            else:
                srv.serve_forever()
        finally:
            _close_app_tasks(application)
            with _server_lock:
                if _active_server is srv:
                    _active_server = None
                    _active_app = None
    except BaseException:
        write_startup_error()
        raise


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
        with _local_opener.open(f"http://127.0.0.1:{port}/api/hub/health", timeout=1) as response:
            health = json.load(response)
        return health.get("app") == "tools-hub" and health.get("status") == "ok"
    except Exception:
        return False


def wait_for_port_release(port, timeout=15):
    deadline = time.time() + timeout
    while time.time() < deadline and not port_is_free(port):
        time.sleep(0.1)


def _restart_env():
    env = dict(os.environ)
    env["TOOLS_HUB_RESTARTING"] = "1"
    if env.pop("TOOLS_HUB_PORT_AUTO", None) == "1":
        env.pop("PORT", None)
    return env


def restart_process():
    """Start a fresh Tools Hub on the same port, then gracefully close this server."""
    command = [sys.executable, *sys.argv[1:]] if getattr(sys, "frozen", False) else [sys.executable, *sys.argv]
    subprocess.Popen(command, cwd=os.getcwd(), env=_restart_env())
    threading.Timer(0.25, stop_server).start()


def shutdown_process():
    """Gracefully stop this Tools Hub server so the process exits cleanly."""
    threading.Timer(0.25, stop_server).start()


def choose_port(saved_port):
    if saved_port is not None and port_is_free(saved_port):
        return saved_port
    port = find_port()
    save_port(port)
    return port


def _run_tray_transition(application, action, callback, state_key, status_value, url):
    extensions = getattr(application, "extensions", None)
    transition = extensions.get("hub_lifecycle_transition") if isinstance(extensions, dict) else None
    if callable(transition):
        _payload, status_code = transition(action, callback, state_key, status_value, force=False)
        if status_code != 200:
            open_browser(url)
            return False
        return True
    callback()
    return True


def create_tray_callbacks(application, url, on_open=None, on_restart=None, on_quit=None):
    """Build tray callbacks that enforce Active Task and Plugin lifecycle guards."""
    open_cb = on_open if callable(on_open) else (lambda: open_browser(url))
    restart_cb = on_restart if callable(on_restart) else (lambda: restart_process())
    quit_cb = on_quit if callable(on_quit) else (lambda: shutdown_process())
    return {
        "on_open": open_cb,
        "on_restart": lambda: _run_tray_transition(
            application, "restart", restart_cb, "restart_requested", "restarting", url
        ),
        "on_quit": lambda: _run_tray_transition(
            application, "shut down", quit_cb, "shutdown_requested", "shutting_down", url
        ),
    }


def open_browser(url):
    if os.environ.get("TOOLS_HUB_NO_BROWSER") != "1":
        webbrowser.open(url)


def wait_for_server(url, timeout=15, server_thread=None):
    health_url = url if url.endswith("/api/hub/health") else f"{url.rstrip('/')}/api/hub/health"
    deadline = time.time() + timeout
    while time.time() < deadline:
        if server_thread is not None and not server_thread.is_alive():
            return False
        try:
            with _local_opener.open(health_url, timeout=0.5) as response:
                health = json.load(response)
            if health.get("app") == "tools-hub" and health.get("status") == "ok":
                return True
        except Exception:
            time.sleep(0.15)
    return False


def main():
    tray = None
    process_group = None
    try:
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
        if env_port:
            port = preferred
            os.environ.pop("TOOLS_HUB_PORT_AUTO", None)
        else:
            port = choose_port(preferred)
            os.environ["PORT"] = str(port)
            os.environ["TOOLS_HUB_PORT_AUTO"] = "1"

        from hub.app import app

        app.config["HUB_RESTART"] = restart_process
        app.config["HUB_SHUTDOWN"] = shutdown_process
        process_group = app.extensions.get("hub_process_group")
        url = f"http://127.0.0.1:{port}/"
        print(f"[hub] Starting Tools Hub on {url}")
        server = threading.Thread(target=run_server, args=(app, port), daemon=True)
        server.start()
        if not wait_for_server(url, server_thread=server):
            raise RuntimeError("Tools Hub server did not start within the expected time")
        if not restarting:
            open_browser(url)
        tray = start_tray(**create_tray_callbacks(app, url))
        while server.is_alive():
            time.sleep(0.2)
    except BaseException:
        write_startup_error()
        raise
    finally:
        if tray is not None:
            tray.stop()
        if process_group is not None:
            process_group.close()
