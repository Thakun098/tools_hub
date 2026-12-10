"""Record Tools Hub startup time and build sizes as one TSV row per metric.

Usage: python scripts/bench_baseline.py <label> [--exe PATH] [--runs N]
Run with an interpreter that has flask (e.g. plugins/free_srt/venv).
"""

import argparse
import datetime
import os
import socket
import statistics
import subprocess
import sys
import time
import urllib.request

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
OUT = os.path.join(ROOT, ".audit", "bench.tsv")


def free_port():
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        return probe.getsockname()[1]


def time_to_health(command, cwd, timeout=60):
    port = free_port()
    env = dict(os.environ, PORT=str(port), TOOLS_HUB_NO_BROWSER="1", PYTHONPATH=ROOT)
    url = f"http://127.0.0.1:{port}/api/hub/health"
    start = time.perf_counter()
    process = subprocess.Popen(command, cwd=cwd, env=env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    try:
        while time.perf_counter() - start < timeout:
            try:
                with urllib.request.urlopen(url, timeout=0.5) as response:
                    if response.status == 200:
                        return time.perf_counter() - start
            except OSError:
                time.sleep(0.05)
        raise RuntimeError(f"no health response from {command}")
    finally:
        subprocess.run(["taskkill", "/F", "/T", "/PID", str(process.pid)], capture_output=True)


def folder_bytes(path):
    total = 0
    for base, _, files in os.walk(path):
        total += sum(os.path.getsize(os.path.join(base, name)) for name in files)
    return total


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("label")
    parser.add_argument("--exe", default=os.path.join(ROOT, "dist", "release-core", "ToolsHub", "ToolsHub.exe"))
    parser.add_argument("--runs", type=int, default=5)
    args = parser.parse_args()

    rows = []
    dev = [time_to_health([sys.executable, "launcher.py"], ROOT) for _ in range(args.runs)]
    rows.append(("dev_start_to_health_s", statistics.median(dev)))
    if os.path.isfile(args.exe):
        exe_dir = os.path.dirname(args.exe)
        packaged = [time_to_health([args.exe], exe_dir) for _ in range(args.runs)]
        rows.append(("packaged_start_to_health_s", statistics.median(packaged)))
        rows.append(("packaged_dir_mb", folder_bytes(exe_dir) / 1e6))

    os.makedirs(os.path.dirname(OUT), exist_ok=True)
    new_file = not os.path.exists(OUT)
    stamp = datetime.datetime.now().isoformat(timespec="seconds")
    with open(OUT, "a", encoding="utf-8") as out:
        if new_file:
            out.write("time\tlabel\tmetric\tvalue\n")
        for metric, value in rows:
            line = f"{stamp}\t{args.label}\t{metric}\t{value:.3f}"
            out.write(line + "\n")
            print(line)


if __name__ == "__main__":
    main()
