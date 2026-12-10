"""Process helpers shared by Runtime operations and workers."""

import os
import signal
import subprocess

from .jobs import JobCancelled, check_cancelled


def process_options():
    if os.name == "nt":
        return {"creationflags": subprocess.CREATE_NEW_PROCESS_GROUP | subprocess.CREATE_NO_WINDOW}
    return {"start_new_session": True}


def runtime_environment(runtime, executable):
    environment = os.environ.copy()
    directories = []
    candidates = [os.path.dirname(executable)]
    if runtime is not None:
        candidates.extend((os.path.dirname(runtime.FFMPEG_EXE), os.path.dirname(runtime.WHISPER_EXE)))
    for candidate in candidates:
        if candidate and os.path.isdir(candidate) and candidate not in directories:
            directories.append(candidate)
    if runtime is not None and os.name == "nt" and hasattr(os, "add_dll_directory"):
        for directory in directories:
            runtime.add_dll_directory(directory)
    if directories:
        environment["PATH"] = os.pathsep.join(directories + [environment.get("PATH", "")])
    return environment


def terminate_process_tree(process):
    if process is None or process.poll() is not None:
        return
    try:
        if os.name == "nt":
            subprocess.run(["taskkill", "/PID", str(process.pid), "/T", "/F"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, check=False)
        else:
            os.killpg(os.getpgid(process.pid), signal.SIGTERM)
        process.wait(timeout=3)
    except (OSError, subprocess.SubprocessError):
        try:
            process.kill()
            process.wait(timeout=2)
        except (OSError, subprocess.SubprocessError):
            pass


def assign_to_process_group(runtime, process):
    """Assign a spawned child process to Tools Hub's optional Win32 Job Object."""
    if runtime is None or process is None:
        return
    group = getattr(runtime, "process_group", None)
    if group is None:
        return
    assign = getattr(group, "assign_process", None)
    if callable(assign):
        try:
            assign(process)
        except Exception:
            pass


def set_active_process(runtime, job, process):
    assign_to_process_group(runtime, process)
    runtime.jobs.set_process(job, process)
    if job["_cancel_event"].is_set():
        terminate_process_tree(process)
        raise JobCancelled()
