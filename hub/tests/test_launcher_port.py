import http.server
import json
import os
import socket
import tempfile
import threading
import unittest
from unittest import mock

from hub import launcher


def free_port():
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        return probe.getsockname()[1]


class HealthHandler(http.server.BaseHTTPRequestHandler):
    def do_GET(self):
        body = json.dumps({"app": "tools-hub", "status": "ok"}).encode()
        self.send_response(200 if self.path == "/api/hub/health" else 404)
        self.send_header("Content-Type", "application/json")
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *args):
        pass


class LauncherPortTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.port_path = os.path.join(self.tmp.name, launcher.PORT_FILE)
        env = {k: v for k, v in os.environ.items() if k not in ("PORT", "TOOLS_HUB_NO_BROWSER")}
        for patcher in (
            mock.patch.object(launcher, "runtime_dir", return_value=self.tmp.name),
            mock.patch.dict(os.environ, env, clear=True),
            mock.patch.object(launcher, "wait_for_server", return_value=True),
        ):
            patcher.start()
            self.addCleanup(patcher.stop)
        self.started_ports = []
        self.run_server = mock.patch.object(
            launcher, "run_server", side_effect=lambda app, port: self.started_ports.append(port)
        ).start()
        self.addCleanup(mock.patch.stopall)
        self.browser = mock.patch.object(launcher.webbrowser, "open").start()

    def save(self, port):
        with open(self.port_path, "w", encoding="utf-8") as handle:
            handle.write(str(port))

    def saved(self):
        with open(self.port_path, encoding="utf-8") as handle:
            return int(handle.read())

    def test_saved_free_port_is_reused(self):
        port = free_port()
        self.save(port)
        launcher.main()
        self.assertEqual(self.started_ports, [port])
        self.assertEqual(self.saved(), port)
        self.browser.assert_called_once_with(f"http://127.0.0.1:{port}/")

    def test_busy_saved_port_falls_back_and_is_resaved(self):
        with socket.socket() as busy:
            busy.bind(("127.0.0.1", 0))
            busy.listen()
            busy_port = busy.getsockname()[1]
            self.save(busy_port)
            launcher.main()
        self.assertEqual(len(self.started_ports), 1)
        self.assertNotEqual(self.started_ports[0], busy_port)
        self.assertEqual(self.saved(), self.started_ports[0])

    def test_first_launch_saves_chosen_port(self):
        launcher.main()
        self.assertEqual(self.saved(), self.started_ports[0])

    def test_running_instance_opens_browser_and_exits_without_server(self):
        server = http.server.HTTPServer(("127.0.0.1", 0), HealthHandler)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        port = server.server_address[1]
        self.save(port)
        self.assertIsNone(launcher.main())
        self.run_server.assert_not_called()
        self.browser.assert_called_once_with(f"http://127.0.0.1:{port}/")

    def test_running_instance_with_no_browser_flag_exits_quietly(self):
        os.environ["TOOLS_HUB_NO_BROWSER"] = "1"
        server = http.server.HTTPServer(("127.0.0.1", 0), HealthHandler)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        self.save(server.server_address[1])
        launcher.main()
        self.run_server.assert_not_called()
        self.browser.assert_not_called()


if __name__ == "__main__":
    unittest.main()
