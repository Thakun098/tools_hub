"""Process helpers shared by Runtime operations and workers."""

import os
import signal
import subprocess

from .jobs import JobCancelled, check_cancelled


def process_options():
    return {"creationflags": subprocess.CREATE_NEW_PROCESS_GROUP} if os.name == "nt" else {"start_new_session": True}


def runtime_environment(runtime, executable):
    environment = os.environ.copy()
    directories = []
    for candidate in (os.path.dirname(executable), os.path.dirname(runtime.FFMPEG_EXE), os.path.dirname(runtime.WHISPER_EXE)):
        if candidate and os.path.isdir(candidate) and candidate not in directories:
            directories.append(candidate)
    if os.name == "nt" and hasattr(os, "add_dll_directory"):
        for directory in directories:
            try:
                runtime._dll_directory_handles.append(os.add_dll_directory(directory))
            except OSError:
                pass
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


def set_active_process(runtime, job, process):
    with runtime.state_lock:
        job["_process"] = process
    if job["_cancel_event"].is_set():
        terminate_process_tree(process)
        raise JobCancelled()
