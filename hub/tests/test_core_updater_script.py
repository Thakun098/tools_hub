import ctypes
import hashlib
import json
import os
import shutil
import socket
import subprocess
import sys
import tempfile
import time
import unittest
import urllib.request

from hub.services.updates import (
    CORE_UPDATE_RESULT_FILENAME,
    CORE_UPDATER_SCRIPT_REL_PATH,
    default_core_update_result_path,
    get_core_updater_script_path,
)

_LOCAL_OPENER = urllib.request.build_opener(urllib.request.ProxyHandler({}))

_STUB_CSHARP_TEMPLATE = r"""
using System;
using System.IO;
using System.Net;
using System.Net.Sockets;
using System.Text;
using System.Threading;

public class ToolsHubStub {
    private const string ExeTag = "__EXE_TAG__";

    private static void LogEvent(string msg) {
        string logPath = Environment.GetEnvironmentVariable("STUB_EVENT_LOG");
        if (string.IsNullOrEmpty(logPath)) return;
        try {
            File.AppendAllText(logPath, msg + Environment.NewLine, new UTF8Encoding(false));
        } catch {}
    }

    private static string ReadTrimmed(string path, string fallback) {
        try {
            if (File.Exists(path)) return File.ReadAllText(path, Encoding.UTF8).Trim();
        } catch {}
        return fallback;
    }

    public static int Main(string[] args) {
        string baseDir = AppDomain.CurrentDomain.BaseDirectory;
        string internalDir = Path.Combine(baseDir, "_internal");
        string mode = ReadTrimmed(Path.Combine(internalDir, "stub_mode.txt"), "healthy");
        string version = ReadTrimmed(Path.Combine(internalDir, "stub_version.txt"), "1.0.0");
        string portStr = Environment.GetEnvironmentVariable("PORT");
        int port = 0;
        if (!string.IsNullOrEmpty(portStr)) int.TryParse(portStr, out port);
        string restarting = Environment.GetEnvironmentVariable("TOOLS_HUB_RESTARTING") ?? "";
        int pid = System.Diagnostics.Process.GetCurrentProcess().Id;
        string exitAfterStr = Environment.GetEnvironmentVariable("STUB_EXIT_AFTER_MS");
        int exitAfterMs = 0;
        if (!string.IsNullOrEmpty(exitAfterStr)) int.TryParse(exitAfterStr, out exitAfterMs);

        LogEvent(string.Format(
            "START|exe={0}|version={1}|mode={2}|port={3}|restarting={4}|pid={5}|args={6}",
            ExeTag, version, mode, port, restarting, pid, string.Join(" ", args)
        ));

        if (exitAfterMs > 0) {
            Thread.Sleep(exitAfterMs);
            LogEvent(string.Format("EXIT|exe={0}|version={1}|pid={2}", ExeTag, version, pid));
            return 0;
        }

        if (mode == "exit_fail") {
            Thread.Sleep(50);
            LogEvent(string.Format("EXIT_FAIL|exe={0}|version={1}|pid={2}", ExeTag, version, pid));
            return 1;
        }

        if (mode == "hang") {
            Thread.Sleep(Timeout.Infinite);
            return 0;
        }

        if (port <= 0) {
            Thread.Sleep(Timeout.Infinite);
            return 0;
        }

        TcpListener listener = new TcpListener(IPAddress.Loopback, port);
        listener.Start();
        while (true) {
            TcpClient client = listener.AcceptTcpClient();
            ThreadPool.QueueUserWorkItem(delegate(object state) {
                TcpClient c = (TcpClient)state;
                try {
                    using (NetworkStream stream = c.GetStream()) {
                        byte[] buf = new byte[2048];
                        stream.ReadTimeout = 2000;
                        int read = stream.Read(buf, 0, buf.Length);
                        string reqText = read > 0 ? Encoding.ASCII.GetString(buf, 0, read) : "";
                        bool isHealth = reqText.StartsWith("GET /api/hub/health ");
                        string body;
                        string statusLine;
                        if (mode == "bad_health") {
                            statusLine = "HTTP/1.1 503 Service Unavailable";
                            body = "{\"app\":\"tools-hub\",\"status\":\"starting\"}";
                        } else if (isHealth) {
                            statusLine = "HTTP/1.1 200 OK";
                            body = string.Format(
                                "{{\"app\":\"tools-hub\",\"status\":\"ok\",\"version\":\"{0}\",\"exe_tag\":\"{1}\"}}",
                                version, ExeTag
                            );
                        } else {
                            statusLine = "HTTP/1.1 404 Not Found";
                            body = "{\"error\":\"not found\"}";
                        }
                        byte[] bodyBytes = Encoding.UTF8.GetBytes(body);
                        string header = statusLine + "\r\nContent-Type: application/json\r\nContent-Length: "
                            + bodyBytes.Length + "\r\nConnection: close\r\n\r\n";
                        byte[] headerBytes = Encoding.ASCII.GetBytes(header);
                        stream.Write(headerBytes, 0, headerBytes.Length);
                        stream.Write(bodyBytes, 0, bodyBytes.Length);
                        stream.Flush();
                    }
                } catch {}
                finally {
                    try { c.Close(); } catch {}
                }
            }, client);
        }
    }
}
"""


def _free_port():
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        return probe.getsockname()[1]


def _sha256_file(path):
    digest = hashlib.sha256()
    with open(path, "rb") as handle:
        while True:
            chunk = handle.read(65536)
            if not chunk:
                break
            digest.update(chunk)
    return digest.hexdigest()


def _kill_pid(pid):
    if sys.platform != "win32" or not pid or pid <= 0:
        return
    PROCESS_TERMINATE = 0x0001
    SYNCHRONIZE = 0x00100000
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    handle = kernel32.OpenProcess(PROCESS_TERMINATE | SYNCHRONIZE, False, int(pid))
    if not handle:
        return
    try:
        kernel32.TerminateProcess(handle, 1)
        kernel32.WaitForSingleObject(handle, 5000)
    finally:
        kernel32.CloseHandle(handle)


def _pid_alive(pid):
    if sys.platform != "win32" or not pid or pid <= 0:
        return False
    SYNCHRONIZE = 0x00100000
    WAIT_TIMEOUT = 0x00000102
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    handle = kernel32.OpenProcess(SYNCHRONIZE, False, int(pid))
    if not handle:
        return False
    try:
        return kernel32.WaitForSingleObject(handle, 0) == WAIT_TIMEOUT
    finally:
        kernel32.CloseHandle(handle)


def _fetch_health(port):
    url = f"http://127.0.0.1:{port}/api/hub/health"
    with _LOCAL_OPENER.open(url, timeout=2) as response:
        return response.status, json.load(response)


def _compile_stub_exe(out_path, exe_tag):
    source = _STUB_CSHARP_TEMPLATE.replace("__EXE_TAG__", exe_tag)
    src_path = out_path + ".cs"
    with open(src_path, "w", encoding="utf-8") as handle:
        handle.write(source)
    ps_cmd = (
        f"Add-Type -Path '{src_path}' "
        f"-OutputAssembly '{out_path}' "
        f"-OutputType WindowsApplication"
    )
    res = subprocess.run(
        ["powershell.exe", "-NoProfile", "-NonInteractive", "-Command", ps_cmd],
        capture_output=True,
        text=True,
        check=False,
    )
    if res.returncode != 0 or not os.path.isfile(out_path):
        raise RuntimeError(f"Failed to compile stub exe: {res.stdout}\n{res.stderr}")


class CoreUpdaterHelperPathTests(unittest.TestCase):
    def test_script_and_result_path_helpers(self):
        script_path = get_core_updater_script_path()
        self.assertTrue(os.path.isfile(script_path), script_path)
        self.assertTrue(script_path.endswith(CORE_UPDATER_SCRIPT_REL_PATH))

        fake_root = os.path.join("C:\\", "portable", "ToolsHub", "_internal")
        resolved = get_core_updater_script_path(resource_root=fake_root)
        self.assertEqual(resolved, os.path.join(os.path.abspath(fake_root), CORE_UPDATER_SCRIPT_REL_PATH))

        runtime_root = os.path.join("C:\\", "portable", "ToolsHub")
        self.assertEqual(
            default_core_update_result_path(runtime_root + os.sep),
            os.path.join("C:\\", "portable", CORE_UPDATE_RESULT_FILENAME),
        )


@unittest.skipUnless(sys.platform == "win32", "Windows-only core updater subprocess tests")
class CoreUpdaterScriptSubprocessTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls._bin_dir = tempfile.TemporaryDirectory(prefix="toolshub-stub-bins-")
        cls.v1_exe = os.path.join(cls._bin_dir.name, "ToolsHub_v1.exe")
        cls.v2_exe = os.path.join(cls._bin_dir.name, "ToolsHub_v2.exe")
        _compile_stub_exe(cls.v1_exe, "exe-v1")
        _compile_stub_exe(cls.v2_exe, "exe-v2")
        cls.v1_sha = _sha256_file(cls.v1_exe)
        cls.v2_sha = _sha256_file(cls.v2_exe)
        assert cls.v1_sha != cls.v2_sha

    @classmethod
    def tearDownClass(cls):
        cls._bin_dir.cleanup()

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="toolshub-updater-test-")
        self.addCleanup(self._cleanup_processes_and_dir)
        self.tracked_pids = []
        self.tracked_popens = []
        self.root = self.tmp.name
        self.runtime_dir = os.path.join(self.root, "ToolsHub")
        self.staging_dir = os.path.join(self.root, "staging")
        self.backup_dir = os.path.join(self.root, "backup")
        self.result_path = os.path.join(self.root, "ToolsHub-update-result.json")
        self.log_path = os.path.join(self.root, "ToolsHub-update.log")
        self.event_log = os.path.join(self.root, "stub-events.log")
        self.script_path = get_core_updater_script_path()

    def _cleanup_processes_and_dir(self):
        # Terminate any PIDs recorded in event log or result file so temp cleanup never hits WinError 32.
        pids = set(self.tracked_pids)
        if os.path.isfile(self.result_path):
            try:
                with open(self.result_path, encoding="utf-8") as handle:
                    data = json.load(handle)
                if isinstance(data.get("pid"), int):
                    pids.add(data["pid"])
            except Exception:
                pass
        if os.path.isfile(self.event_log):
            try:
                with open(self.event_log, encoding="utf-8") as handle:
                    for line in handle:
                        for token in line.strip().split("|"):
                            if token.startswith("pid="):
                                pids.add(int(token.split("=", 1)[1]))
            except Exception:
                pass
        for pid in pids:
            _kill_pid(pid)
        for proc in self.tracked_popens:
            try:
                if proc.poll() is None:
                    proc.kill()
                proc.wait(timeout=5)
            except Exception:
                pass
        self.tmp.cleanup()

    def _write_core_tree(self, target_dir, exe_src, version, mode, extra_internal_files=None):
        os.makedirs(os.path.join(target_dir, "_internal"), exist_ok=True)
        shutil.copy2(exe_src, os.path.join(target_dir, "ToolsHub.exe"))
        with open(os.path.join(target_dir, "_internal", "stub_version.txt"), "w", encoding="utf-8") as f:
            f.write(version)
        with open(os.path.join(target_dir, "_internal", "stub_mode.txt"), "w", encoding="utf-8") as f:
            f.write(mode)
        for rel_path, content in (extra_internal_files or {}).items():
            full = os.path.join(target_dir, "_internal", rel_path)
            os.makedirs(os.path.dirname(full), exist_ok=True)
            with open(full, "w", encoding="utf-8") as f:
                f.write(content)

    def _seed_user_data(self, port):
        expected = {}
        user_files = {
            os.path.join("plugins", "demo_plugin", "plugin.json"): '{"id":"demo_plugin","version":"1.2.3"}',
            os.path.join("data", "plugins", "demo_plugin", "settings.json"): '{"theme":"dark"}',
            os.path.join("models", "whisper", "model.bin"): "model-bytes-preserved",
            os.path.join("runtimes", "whisper", "bin.txt"): "runtime-preserved",
            os.path.join("uploads", "demo_plugin", "input.wav"): "upload-preserved",
            os.path.join("outputs", "demo_plugin", "out.srt"): "1\n00:00:00,000 --> 00:00:01,000\nhi\n",
            "hub.log": "existing hub log line\n",
            "hub_startup.log": "existing startup log\n",
            "hub_port.txt": str(port),
        }
        for rel, content in user_files.items():
            full = os.path.join(self.runtime_dir, rel)
            os.makedirs(os.path.dirname(full), exist_ok=True)
            with open(full, "w", encoding="utf-8") as f:
                f.write(content)
            expected[rel] = content
        return expected

    def _assert_user_data_intact(self, expected):
        for rel, content in expected.items():
            full = os.path.join(self.runtime_dir, rel)
            self.assertTrue(os.path.isfile(full), f"User file missing: {rel}")
            with open(full, encoding="utf-8") as f:
                self.assertEqual(f.read(), content, f"User file modified: {rel}")

    def _run_updater(
        self,
        exiting_pid,
        port,
        *,
        from_version="1.0.0",
        to_version="2.0.0",
        exit_timeout=10,
        health_timeout=10,
        move_retry_timeout=1,
        poll_interval_ms=100,
    ):
        launch_env_json = json.dumps({
            "STUB_EVENT_LOG": self.event_log,
            "TOOLS_HUB_NO_BROWSER": "1",
        })
        cmd = [
            "powershell.exe",
            "-NoProfile",
            "-NonInteractive",
            "-WindowStyle", "Hidden",
            "-ExecutionPolicy", "Bypass",
            "-File", self.script_path,
            "-StagingDir", self.staging_dir,
            "-RuntimeDir", self.runtime_dir,
            "-ExitingPid", str(exiting_pid),
            "-Port", str(port),
            "-FromVersion", from_version,
            "-ToVersion", to_version,
            "-BackupDir", self.backup_dir,
            "-ResultPath", self.result_path,
            "-LogPath", self.log_path,
            "-ExitTimeoutSeconds", str(exit_timeout),
            "-HealthTimeoutSeconds", str(health_timeout),
            "-MoveRetryTimeoutSeconds", str(move_retry_timeout),
            "-PollIntervalMs", str(poll_interval_ms),
            "-LaunchEnvJson", launch_env_json,
        ]
        stdout_path = os.path.join(self.root, f"updater-stdout-{exiting_pid}.log")
        stderr_path = os.path.join(self.root, f"updater-stderr-{exiting_pid}.log")
        with open(stdout_path, "w", encoding="utf-8") as out_f, open(stderr_path, "w", encoding="utf-8") as err_f:
            proc = subprocess.Popen(
                cmd,
                stdout=out_f,
                stderr=err_f,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            )
            self.tracked_popens.append(proc)
            returncode = proc.wait(timeout=30)
        with open(stdout_path, encoding="utf-8", errors="replace") as out_f:
            stdout_text = out_f.read()
        with open(stderr_path, encoding="utf-8", errors="replace") as err_f:
            stderr_text = err_f.read()
        return subprocess.CompletedProcess(cmd, returncode, stdout_text, stderr_text)

    def _spawn_exiting_stub(self, exit_after_ms=200):
        env = os.environ.copy()
        env["STUB_EVENT_LOG"] = self.event_log
        env["STUB_EXIT_AFTER_MS"] = str(exit_after_ms)
        proc = subprocess.Popen(
            [os.path.join(self.runtime_dir, "ToolsHub.exe")],
            cwd=self.runtime_dir,
            env=env,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        self.tracked_pids.append(proc.pid)
        self.tracked_popens.append(proc)
        return proc

    def _read_events(self):
        if not os.path.isfile(self.event_log):
            return []
        with open(self.event_log, encoding="utf-8") as handle:
            return [line.strip() for line in handle if line.strip()]

    def test_happy_path_waits_for_pid_swaps_core_preserves_user_data_and_verifies_health(self):
        port = _free_port()
        self._write_core_tree(
            self.runtime_dir, self.v1_exe, "1.0.0", "healthy",
            extra_internal_files={"old_only.txt": "remove-me", "nested/lib.txt": "v1"},
        )
        user_data = self._seed_user_data(port)
        self._write_core_tree(
            self.staging_dir, self.v2_exe, "2.0.0", "healthy",
            extra_internal_files={"new_only.txt": "v2-ready", "nested/lib.txt": "v2"},
        )

        # Hold lock via real running v1 ToolsHub.exe for 700ms before exiting.
        exiting = self._spawn_exiting_stub(exit_after_ms=700)
        res = self._run_updater(exiting.pid, port)
        exiting.wait(timeout=5)

        self.assertEqual(res.returncode, 0, f"stderr={res.stderr}\nstdout={res.stdout}")
        self.assertFalse(os.path.exists(os.path.join(self.runtime_dir, "_internal", "old_only.txt")))
        self.assertTrue(os.path.isfile(os.path.join(self.runtime_dir, "_internal", "new_only.txt")))
        self.assertEqual(_sha256_file(os.path.join(self.runtime_dir, "ToolsHub.exe")), self.v2_sha)
        self.assertEqual(_sha256_file(os.path.join(self.backup_dir, "ToolsHub.exe")), self.v1_sha)
        self.assertTrue(os.path.isfile(os.path.join(self.backup_dir, "_internal", "old_only.txt")))
        self._assert_user_data_intact(user_data)

        with open(self.result_path, encoding="utf-8") as f:
            result = json.load(f)
        self.assertEqual(result["status"], "success")
        self.assertIsNone(result["error"])
        self.assertEqual(result["from_version"], "1.0.0")
        self.assertEqual(result["to_version"], "2.0.0")
        self.assertEqual(result["port"], port)
        self.assertEqual(result["backup_dir"], self.backup_dir)
        self.assertEqual(result["staging_dir"], self.staging_dir)
        self.assertTrue(result["started_at"])
        self.assertTrue(result["finished_at"])
        self.assertTrue(_pid_alive(result["pid"]))

        status, health = _fetch_health(port)
        self.assertEqual(status, 200)
        self.assertEqual(health["version"], "2.0.0")
        self.assertEqual(health["exe_tag"], "exe-v2")

        events = self._read_events()
        exit_idx = next(i for i, e in enumerate(events) if e.startswith(f"EXIT|exe=exe-v1|version=1.0.0|pid={exiting.pid}"))
        v2_start_idx = next(i for i, e in enumerate(events) if e.startswith("START|exe=exe-v2|"))
        self.assertLess(exit_idx, v2_start_idx)
        self.assertIn("restarting=1", events[v2_start_idx])
        self.assertIn(f"port={port}", events[v2_start_idx])

    def test_exit_timeout_leaves_runtime_untouched(self):
        port = _free_port()
        self._write_core_tree(self.runtime_dir, self.v1_exe, "1.0.0", "healthy")
        user_data = self._seed_user_data(port)
        self._write_core_tree(self.staging_dir, self.v2_exe, "2.0.0", "healthy")

        env = os.environ.copy()
        env["PORT"] = str(_free_port())
        env["STUB_EVENT_LOG"] = self.event_log
        still_running = subprocess.Popen(
            [os.path.join(self.runtime_dir, "ToolsHub.exe")],
            cwd=self.runtime_dir,
            env=env,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        self.tracked_pids.append(still_running.pid)
        self.tracked_popens.append(still_running)

        res = self._run_updater(still_running.pid, port, exit_timeout=1)
        self.assertNotEqual(res.returncode, 0)
        self.assertEqual(_sha256_file(os.path.join(self.runtime_dir, "ToolsHub.exe")), self.v1_sha)
        self.assertTrue(os.path.isfile(os.path.join(self.staging_dir, "ToolsHub.exe")))
        self._assert_user_data_intact(user_data)

        with open(self.result_path, encoding="utf-8") as f:
            result = json.load(f)
        self.assertEqual(result["status"], "rolled_back")
        self.assertIn("Timed out", result["error"])
        self.assertFalse(result["rollback_relaunched"])

    def test_rollback_on_early_exit_of_new_executable(self):
        port = _free_port()
        self._write_core_tree(
            self.runtime_dir, self.v1_exe, "1.0.0", "healthy",
            extra_internal_files={"marker.txt": "v1-marker"},
        )
        user_data = self._seed_user_data(port)
        self._write_core_tree(
            self.staging_dir, self.v2_exe, "2.0.0", "exit_fail",
            extra_internal_files={"marker.txt": "v2-marker"},
        )

        exiting = self._spawn_exiting_stub(exit_after_ms=100)
        res = self._run_updater(exiting.pid, port, health_timeout=8)
        exiting.wait(timeout=5)

        self.assertNotEqual(res.returncode, 0)
        self.assertEqual(_sha256_file(os.path.join(self.runtime_dir, "ToolsHub.exe")), self.v1_sha)
        with open(os.path.join(self.runtime_dir, "_internal", "marker.txt"), encoding="utf-8") as f:
            self.assertEqual(f.read(), "v1-marker")
        self._assert_user_data_intact(user_data)

        with open(self.result_path, encoding="utf-8") as f:
            result = json.load(f)
        self.assertEqual(result["status"], "rolled_back")
        self.assertIn("exited early", result["error"])
        self.assertTrue(result["rollback_relaunched"])
        self.assertTrue(result["rollback_relaunch_healthy"])
        self.assertTrue(_pid_alive(result["pid"]))

        status, health = _fetch_health(port)
        self.assertEqual(status, 200)
        self.assertEqual(health["version"], "1.0.0")
        self.assertEqual(health["exe_tag"], "exe-v1")

    def test_rollback_kills_hanging_new_process_on_health_timeout_and_relaunches_v1(self):
        port = _free_port()
        self._write_core_tree(self.runtime_dir, self.v1_exe, "1.0.0", "healthy")
        user_data = self._seed_user_data(port)
        self._write_core_tree(self.staging_dir, self.v2_exe, "2.0.0", "hang")

        exiting = self._spawn_exiting_stub(exit_after_ms=100)
        res = self._run_updater(exiting.pid, port, health_timeout=2)
        exiting.wait(timeout=5)

        self.assertNotEqual(res.returncode, 0)
        self.assertEqual(_sha256_file(os.path.join(self.runtime_dir, "ToolsHub.exe")), self.v1_sha)
        self._assert_user_data_intact(user_data)

        events = self._read_events()
        v2_pids = [
            int(token.split("=", 1)[1])
            for line in events if line.startswith("START|exe=exe-v2|")
            for token in line.split("|") if token.startswith("pid=")
        ]
        self.assertEqual(len(v2_pids), 1)
        self.assertFalse(_pid_alive(v2_pids[0]), "Hanging v2 process should have been terminated")

        with open(self.result_path, encoding="utf-8") as f:
            result = json.load(f)
        self.assertEqual(result["status"], "rolled_back")
        self.assertIn("Timed out", result["error"])
        self.assertTrue(result["rollback_relaunched"])
        self.assertTrue(result["rollback_relaunch_healthy"])

        status, health = _fetch_health(port)
        self.assertEqual(status, 200)
        self.assertEqual(health["version"], "1.0.0")
        self.assertEqual(health["exe_tag"], "exe-v1")

    def test_rollback_on_missing_staged_internal_dir_relaunches_previous_version(self):
        port = _free_port()
        self._write_core_tree(self.runtime_dir, self.v1_exe, "1.0.0", "healthy")
        user_data = self._seed_user_data(port)
        os.makedirs(self.staging_dir, exist_ok=True)
        shutil.copy2(self.v2_exe, os.path.join(self.staging_dir, "ToolsHub.exe"))
        # Intentionally omit staging/_internal

        exiting = self._spawn_exiting_stub(exit_after_ms=100)
        res = self._run_updater(exiting.pid, port)
        exiting.wait(timeout=5)

        self.assertNotEqual(res.returncode, 0)
        self.assertEqual(_sha256_file(os.path.join(self.runtime_dir, "ToolsHub.exe")), self.v1_sha)
        self._assert_user_data_intact(user_data)

        with open(self.result_path, encoding="utf-8") as f:
            result = json.load(f)
        self.assertEqual(result["status"], "rolled_back")
        self.assertIn("_internal", result["error"])
        self.assertTrue(result["rollback_relaunched"])
        self.assertTrue(result["rollback_relaunch_healthy"])

        status, health = _fetch_health(port)
        self.assertEqual(status, 200)
        self.assertEqual(health["version"], "1.0.0")

    def test_rollback_on_locked_target_internal_restores_exe_and_relaunches_previous_version(self):
        port = _free_port()
        self._write_core_tree(
            self.runtime_dir, self.v1_exe, "1.0.0", "healthy",
            extra_internal_files={"locked.dll": "keep-locked"},
        )
        user_data = self._seed_user_data(port)
        self._write_core_tree(self.staging_dir, self.v2_exe, "2.0.0", "healthy")

        exiting = self._spawn_exiting_stub(exit_after_ms=100)
        locked_path = os.path.join(self.runtime_dir, "_internal", "locked.dll")
        # Opening without FILE_SHARE_DELETE on Windows prevents Directory.Move on _internal.
        with open(locked_path, "rb"):
            res = self._run_updater(exiting.pid, port, move_retry_timeout=1)
        exiting.wait(timeout=5)

        self.assertNotEqual(res.returncode, 0)
        self.assertEqual(_sha256_file(os.path.join(self.runtime_dir, "ToolsHub.exe")), self.v1_sha)
        self.assertTrue(os.path.isfile(locked_path))
        self._assert_user_data_intact(user_data)

        with open(self.result_path, encoding="utf-8") as f:
            result = json.load(f)
        self.assertEqual(result["status"], "rolled_back")
        self.assertIn("Failed to move", result["error"])
        self.assertTrue(result["rollback_relaunched"])
        self.assertTrue(result["rollback_relaunch_healthy"])

        status, health = _fetch_health(port)
        self.assertEqual(status, 200)
        self.assertEqual(health["version"], "1.0.0")
        self.assertEqual(health["exe_tag"], "exe-v1")


if __name__ == "__main__":
    unittest.main()
