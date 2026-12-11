"""Zero-dependency Win32 system tray icon using ctypes."""

import ctypes
import logging
import os
import sys
import threading

log = logging.getLogger("hub")

WM_DESTROY = 0x0002
WM_CLOSE = 0x0010
WM_USER = 0x0400
WM_TRAYICON = WM_USER + 20
WM_LBUTTONUP = 0x0202
WM_LBUTTONDBLCLK = 0x0203
WM_RBUTTONUP = 0x0205
WM_CONTEXTMENU = 0x007B

NIM_ADD = 0x00000000
NIM_DELETE = 0x00000002
NIF_MESSAGE = 0x00000001
NIF_ICON = 0x00000002
NIF_TIP = 0x00000004

MF_STRING = 0x00000000
MF_SEPARATOR = 0x00000800
TPM_RETURNCMD = 0x0100
TPM_RIGHTBUTTON = 0x0002
TPM_NONOTIFY = 0x0080

IDI_APPLICATION = 32512

CMD_OPEN = 1001
CMD_RESTART = 1002
CMD_QUIT = 1003


if sys.platform == "win32":
    from ctypes import wintypes

    LRESULT = ctypes.c_ssize_t
    WNDPROC = ctypes.WINFUNCTYPE(LRESULT, wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM)

    class _WNDCLASSW(ctypes.Structure):
        _fields_ = [
            ("style", wintypes.UINT),
            ("lpfnWndProc", WNDPROC),
            ("cbClsExtra", ctypes.c_int),
            ("cbWndExtra", ctypes.c_int),
            ("hInstance", wintypes.HINSTANCE),
            ("hIcon", wintypes.HICON),
            ("hCursor", wintypes.HANDLE),
            ("hbrBackground", wintypes.HBRUSH),
            ("lpszMenuName", wintypes.LPCWSTR),
            ("lpszClassName", wintypes.LPCWSTR),
        ]

    class _NOTIFYICONDATAW(ctypes.Structure):
        _fields_ = [
            ("cbSize", wintypes.DWORD),
            ("hWnd", wintypes.HWND),
            ("uID", wintypes.UINT),
            ("uFlags", wintypes.UINT),
            ("uCallbackMessage", wintypes.UINT),
            ("hIcon", wintypes.HICON),
            ("szTip", wintypes.WCHAR * 128),
        ]

    def _configure_win32_bindings(user32, kernel32=None, shell32=None):
        """Declare explicit 64-bit-safe argtypes and restype on all Win32 calls."""
        if user32 is not None:
            user32.DefWindowProcW.argtypes = [wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM]
            user32.DefWindowProcW.restype = LRESULT
            user32.LoadIconW.argtypes = [wintypes.HINSTANCE, ctypes.c_void_p]
            user32.LoadIconW.restype = wintypes.HICON
            user32.CreateWindowExW.argtypes = [
                wintypes.DWORD, wintypes.LPCWSTR, wintypes.LPCWSTR, wintypes.DWORD,
                ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int,
                wintypes.HWND, wintypes.HMENU, wintypes.HINSTANCE, wintypes.LPVOID,
            ]
            user32.CreateWindowExW.restype = wintypes.HWND
            user32.RegisterClassW.argtypes = [ctypes.POINTER(_WNDCLASSW)]
            user32.RegisterClassW.restype = wintypes.ATOM
            user32.UnregisterClassW.argtypes = [wintypes.LPCWSTR, wintypes.HINSTANCE]
            user32.UnregisterClassW.restype = wintypes.BOOL
            user32.DestroyWindow.argtypes = [wintypes.HWND]
            user32.DestroyWindow.restype = wintypes.BOOL
            user32.PostQuitMessage.argtypes = [ctypes.c_int]
            user32.PostQuitMessage.restype = None
            user32.PostMessageW.argtypes = [wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM]
            user32.PostMessageW.restype = wintypes.BOOL
            user32.GetMessageW.argtypes = [ctypes.POINTER(wintypes.MSG), wintypes.HWND, wintypes.UINT, wintypes.UINT]
            user32.GetMessageW.restype = wintypes.BOOL
            user32.TranslateMessage.argtypes = [ctypes.POINTER(wintypes.MSG)]
            user32.TranslateMessage.restype = wintypes.BOOL
            user32.DispatchMessageW.argtypes = [ctypes.POINTER(wintypes.MSG)]
            user32.DispatchMessageW.restype = LRESULT
            user32.CreatePopupMenu.argtypes = []
            user32.CreatePopupMenu.restype = wintypes.HMENU
            user32.AppendMenuW.argtypes = [wintypes.HMENU, wintypes.UINT, wintypes.WPARAM, wintypes.LPCWSTR]
            user32.AppendMenuW.restype = wintypes.BOOL
            user32.GetCursorPos.argtypes = [ctypes.POINTER(wintypes.POINT)]
            user32.GetCursorPos.restype = wintypes.BOOL
            user32.SetForegroundWindow.argtypes = [wintypes.HWND]
            user32.SetForegroundWindow.restype = wintypes.BOOL
            user32.TrackPopupMenu.argtypes = [
                wintypes.HMENU, wintypes.UINT,
                ctypes.c_int, ctypes.c_int, ctypes.c_int,
                wintypes.HWND, ctypes.POINTER(wintypes.RECT),
            ]
            user32.TrackPopupMenu.restype = wintypes.BOOL
            user32.DestroyMenu.argtypes = [wintypes.HMENU]
            user32.DestroyMenu.restype = wintypes.BOOL
        if kernel32 is not None:
            kernel32.GetModuleHandleW.argtypes = [wintypes.LPCWSTR]
            kernel32.GetModuleHandleW.restype = wintypes.HMODULE
        if shell32 is not None:
            shell32.Shell_NotifyIconW.argtypes = [wintypes.DWORD, ctypes.POINTER(_NOTIFYICONDATAW)]
            shell32.Shell_NotifyIconW.restype = wintypes.BOOL
else:
    def _configure_win32_bindings(user32, kernel32=None, shell32=None):
        return None


def _tray_disabled():
    if sys.platform != "win32":
        return True
    if os.environ.get("TOOLS_HUB_NO_TRAY") == "1":
        return True
    return False


class SystemTray:
    """Minimal Win32 notification-area icon with Open / Restart / Quit menu."""

    def __init__(self, tooltip="Tools Hub", on_open=None, on_restart=None, on_quit=None):
        self.tooltip = (tooltip or "Tools Hub")[:127]
        self.on_open = on_open
        self.on_restart = on_restart
        self.on_quit = on_quit
        self._thread = None
        self._hwnd = None
        self._user32 = None
        self._ready = threading.Event()
        self._started = False
        self._wndproc = None

    def start(self):
        if _tray_disabled():
            return False
        if self._thread is not None and self._thread.is_alive():
            return True
        self._ready.clear()
        self._started = False
        self._thread = threading.Thread(target=self._run_loop, name="tools-hub-tray", daemon=True)
        self._thread.start()
        self._ready.wait(timeout=2.0)
        return self._started

    def stop(self):
        hwnd = self._hwnd
        if hwnd and sys.platform == "win32":
            try:
                user32 = self._user32
                if user32 is None:
                    user32 = ctypes.WinDLL("user32", use_last_error=True)
                    _configure_win32_bindings(user32)
                user32.PostMessageW(hwnd, WM_CLOSE, 0, 0)
            except Exception:
                pass
        if self._thread is not None and self._thread.is_alive():
            self._thread.join(timeout=2.0)
        self._hwnd = None
        self._user32 = None
        self._started = False

    def _dispatch(self, callback):
        if callable(callback):
            threading.Thread(target=self._safe_call, args=(callback,), daemon=True).start()

    @staticmethod
    def _safe_call(callback):
        try:
            callback()
        except Exception:
            log.exception("System tray action failed")

    def _show_menu(self, user32, hwnd):
        menu = user32.CreatePopupMenu()
        if not menu:
            return
        try:
            user32.AppendMenuW(menu, MF_STRING, CMD_OPEN, "Open Tools Hub")
            if callable(self.on_restart):
                user32.AppendMenuW(menu, MF_STRING, CMD_RESTART, "Restart")
            user32.AppendMenuW(menu, MF_SEPARATOR, 0, None)
            user32.AppendMenuW(menu, MF_STRING, CMD_QUIT, "Quit Tools Hub")
            pt = wintypes.POINT()
            user32.GetCursorPos(ctypes.byref(pt))
            user32.SetForegroundWindow(hwnd)
            cmd = user32.TrackPopupMenu(
                menu,
                TPM_RETURNCMD | TPM_RIGHTBUTTON | TPM_NONOTIFY,
                pt.x,
                pt.y,
                0,
                hwnd,
                None,
            )
            user32.PostMessageW(hwnd, 0, 0, 0)
            if cmd == CMD_OPEN:
                self._dispatch(self.on_open)
            elif cmd == CMD_RESTART:
                self._dispatch(self.on_restart)
            elif cmd == CMD_QUIT:
                self._dispatch(self.on_quit)
        finally:
            user32.DestroyMenu(menu)

    def _run_loop(self):
        try:
            user32 = ctypes.WinDLL("user32", use_last_error=True)
            kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
            shell32 = ctypes.WinDLL("shell32", use_last_error=True)
            _configure_win32_bindings(user32, kernel32, shell32)
            self._user32 = user32

            class_name = f"ToolsHubTrayWindow_{os.getpid()}_{threading.get_ident()}"
            hinstance = kernel32.GetModuleHandleW(None)
            icon = user32.LoadIconW(None, ctypes.c_void_p(IDI_APPLICATION))

            def wnd_proc(hwnd, msg, wparam, lparam):
                if msg == WM_TRAYICON:
                    event = lparam & 0xFFFF
                    if event in (WM_LBUTTONUP, WM_LBUTTONDBLCLK):
                        self._dispatch(self.on_open)
                        return 0
                    if event in (WM_RBUTTONUP, WM_CONTEXTMENU):
                        self._show_menu(user32, hwnd)
                        return 0
                elif msg == WM_CLOSE:
                    user32.DestroyWindow(hwnd)
                    return 0
                elif msg == WM_DESTROY:
                    user32.PostQuitMessage(0)
                    return 0
                return user32.DefWindowProcW(hwnd, msg, wparam, lparam)

            self._wndproc = WNDPROC(wnd_proc)
            wc = _WNDCLASSW()
            wc.lpfnWndProc = self._wndproc
            wc.hInstance = hinstance
            wc.hIcon = icon
            wc.lpszClassName = class_name
            if not user32.RegisterClassW(ctypes.byref(wc)):
                self._ready.set()
                return

            hwnd = user32.CreateWindowExW(
                0, class_name, "Tools Hub", 0, 0, 0, 0, 0, None, None, hinstance, None
            )
            if not hwnd:
                user32.UnregisterClassW(class_name, hinstance)
                self._ready.set()
                return

            self._hwnd = hwnd
            nid = _NOTIFYICONDATAW()
            nid.cbSize = ctypes.sizeof(_NOTIFYICONDATAW)
            nid.hWnd = hwnd
            nid.uID = 1
            nid.uFlags = NIF_MESSAGE | NIF_ICON | NIF_TIP
            nid.uCallbackMessage = WM_TRAYICON
            nid.hIcon = icon
            nid.szTip = self.tooltip

            if not shell32.Shell_NotifyIconW(NIM_ADD, ctypes.byref(nid)):
                user32.DestroyWindow(hwnd)
                user32.UnregisterClassW(class_name, hinstance)
                self._hwnd = None
                self._ready.set()
                return

            self._started = True
            self._ready.set()
            msg = wintypes.MSG()
            try:
                while user32.GetMessageW(ctypes.byref(msg), None, 0, 0) > 0:
                    user32.TranslateMessage(ctypes.byref(msg))
                    user32.DispatchMessageW(ctypes.byref(msg))
            finally:
                shell32.Shell_NotifyIconW(NIM_DELETE, ctypes.byref(nid))
                user32.UnregisterClassW(class_name, hinstance)
                self._hwnd = None
        except Exception as error:
            log.warning("Win32 system tray disabled: %s", error)
            self._ready.set()


def start_tray(on_open=None, on_restart=None, on_quit=None, tooltip="Tools Hub"):
    """Start the optional system tray icon. Returns SystemTray or None if disabled/failed."""
    if _tray_disabled():
        return None
    tray = SystemTray(tooltip=tooltip, on_open=on_open, on_restart=on_restart, on_quit=on_quit)
    if tray.start():
        return tray
    return None
