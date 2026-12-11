"""Win32 Job Object process-group helper so child processes never orphan on exit."""

import ctypes
import logging
import sys
import threading

log = logging.getLogger("hub")

JOB_OBJECT_EXTENDED_LIMIT_INFORMATION_CLASS = 9
JOB_OBJECT_LIMIT_BREAKAWAY_OK = 0x00000800
JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE = 0x00002000
PROCESS_SET_QUOTA = 0x0100
PROCESS_TERMINATE = 0x0001


if sys.platform == "win32":
    from ctypes import wintypes

    class _JOBOBJECT_BASIC_LIMIT_INFORMATION(ctypes.Structure):
        _fields_ = [
            ("PerProcessUserTimeLimit", ctypes.c_int64),
            ("PerJobUserTimeLimit", ctypes.c_int64),
            ("LimitFlags", wintypes.DWORD),
            ("MinimumWorkingSetSize", ctypes.c_size_t),
            ("MaximumWorkingSetSize", ctypes.c_size_t),
            ("ActiveProcessLimit", wintypes.DWORD),
            ("Affinity", ctypes.c_size_t),
            ("PriorityClass", wintypes.DWORD),
            ("SchedulingClass", wintypes.DWORD),
        ]

    class _IO_COUNTERS(ctypes.Structure):
        _fields_ = [
            ("ReadOperationCount", ctypes.c_uint64),
            ("WriteOperationCount", ctypes.c_uint64),
            ("OtherOperationCount", ctypes.c_uint64),
            ("ReadTransferCount", ctypes.c_uint64),
            ("WriteTransferCount", ctypes.c_uint64),
            ("OtherTransferCount", ctypes.c_uint64),
        ]

    class _JOBOBJECT_EXTENDED_LIMIT_INFORMATION(ctypes.Structure):
        _fields_ = [
            ("BasicLimitInformation", _JOBOBJECT_BASIC_LIMIT_INFORMATION),
            ("IoInfo", _IO_COUNTERS),
            ("ProcessMemoryLimit", ctypes.c_size_t),
            ("JobMemoryLimit", ctypes.c_size_t),
            ("PeakProcessMemoryUsed", ctypes.c_size_t),
            ("PeakJobMemoryUsed", ctypes.c_size_t),
        ]


def _get_kernel32():
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel32.CreateJobObjectW.argtypes = [ctypes.c_void_p, ctypes.c_wchar_p]
    kernel32.CreateJobObjectW.restype = ctypes.c_void_p
    kernel32.SetInformationJobObject.argtypes = [
        ctypes.c_void_p,
        ctypes.c_int,
        ctypes.c_void_p,
        ctypes.c_uint32,
    ]
    kernel32.SetInformationJobObject.restype = ctypes.c_int
    kernel32.AssignProcessToJobObject.argtypes = [ctypes.c_void_p, ctypes.c_void_p]
    kernel32.AssignProcessToJobObject.restype = ctypes.c_int
    kernel32.OpenProcess.argtypes = [ctypes.c_uint32, ctypes.c_int, ctypes.c_uint32]
    kernel32.OpenProcess.restype = ctypes.c_void_p
    kernel32.CloseHandle.argtypes = [ctypes.c_void_p]
    kernel32.CloseHandle.restype = ctypes.c_int
    return kernel32


class ProcessGroup:
    """Manages a Win32 Job Object configured with KILL_ON_JOB_CLOSE.

    Safe no-op on non-Windows platforms.
    """

    def __init__(self):
        self._lock = threading.Lock()
        self._handle = None
        self._kernel32 = None
        if sys.platform == "win32":
            self._init_job()

    def _init_job(self):
        try:
            kernel32 = _get_kernel32()
            job = kernel32.CreateJobObjectW(None, None)
            if not job:
                log.warning("Could not create Win32 Job Object (err=%s)", ctypes.get_last_error())
                return
            info = _JOBOBJECT_EXTENDED_LIMIT_INFORMATION()
            info.BasicLimitInformation.LimitFlags = (
                JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE | JOB_OBJECT_LIMIT_BREAKAWAY_OK
            )
            ok = kernel32.SetInformationJobObject(
                job,
                JOB_OBJECT_EXTENDED_LIMIT_INFORMATION_CLASS,
                ctypes.byref(info),
                ctypes.sizeof(info),
            )
            if not ok:
                err = ctypes.get_last_error()
                kernel32.CloseHandle(job)
                log.warning("Could not configure Win32 Job Object (err=%s)", err)
                return
            self._kernel32 = kernel32
            self._handle = job
        except Exception as error:
            log.warning("Win32 Job Object unavailable: %s", error)

    @property
    def active(self):
        return self._handle is not None

    def assign_process(self, pid_or_popen):
        """Assign a subprocess.Popen or numeric PID to the job object.

        Returns True if assigned, False on non-Windows or if assignment fails.
        """
        if sys.platform != "win32" or pid_or_popen is None:
            return False
        with self._lock:
            if not self._handle or not self._kernel32:
                return False
            handle = self._handle
            kernel32 = self._kernel32

        proc_handle = None
        should_close = False
        try:
            raw_handle = getattr(pid_or_popen, "_handle", None)
            if raw_handle is not None:
                proc_handle = int(raw_handle)
            else:
                pid = int(getattr(pid_or_popen, "pid", pid_or_popen))
                proc_handle = kernel32.OpenProcess(PROCESS_SET_QUOTA | PROCESS_TERMINATE, False, pid)
                if not proc_handle:
                    return False
                should_close = True
            return bool(kernel32.AssignProcessToJobObject(handle, proc_handle))
        except Exception as error:
            log.debug("Failed to assign process to Job Object: %s", error)
            return False
        finally:
            if should_close and proc_handle:
                try:
                    kernel32.CloseHandle(proc_handle)
                except Exception:
                    pass

    def close(self):
        """Close the Job Object handle, terminating any remaining child processes."""
        with self._lock:
            handle = self._handle
            kernel32 = self._kernel32
            self._handle = None
        if handle and kernel32:
            try:
                kernel32.CloseHandle(handle)
            except Exception:
                pass


_default_lock = threading.Lock()
_default_group = None


def get_default_process_group():
    global _default_group
    if _default_group is None:
        with _default_lock:
            if _default_group is None:
                _default_group = ProcessGroup()
    return _default_group


def assign_process(pid_or_popen):
    """Assign a subprocess.Popen or PID to the default Tools Hub process group."""
    return get_default_process_group().assign_process(pid_or_popen)
