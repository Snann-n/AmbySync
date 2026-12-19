"""Win32 session lock/unlock, power suspend/resume, and global hotkey listener."""

from __future__ import annotations

import ctypes
import logging
import os
import threading
from collections.abc import Callable
from ctypes import wintypes

_log = logging.getLogger("ambisync.win_events")

_user32 = ctypes.WinDLL("user32", use_last_error=True)
_kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
_wtsapi32 = ctypes.WinDLL("wtsapi32", use_last_error=True)

_LRESULT = ctypes.c_ssize_t
_WNDPROC = ctypes.WINFUNCTYPE(_LRESULT, wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM)

WM_CLOSE = 0x0010
WM_DESTROY = 0x0002
WM_POWERBROADCAST = 0x0218
WM_WTSSESSION_CHANGE = 0x02B1
WM_HOTKEY = 0x0312

PBT_APMSUSPEND = 0x0004
PBT_APMRESUMESUSPEND = 0x0007
PBT_APMRESUMEAUTOMATIC = 0x0012
PBT_POWERSETTINGCHANGE = 0x8013
DEVICE_NOTIFY_WINDOW_HANDLE = 0
PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
GUID_CONSOLE_DISPLAY_STATE = "6FE69556-704A-47A0-8F24-C28D936FDA47"

WTS_SESSION_LOCK = 0x7
WTS_SESSION_UNLOCK = 0x8
NOTIFY_FOR_THIS_SESSION = 0

MOD_ALT = 0x0001
MOD_CONTROL = 0x0002
MOD_SHIFT = 0x0004
MOD_NOREPEAT = 0x4000


DEFAULT_HOTKEYS: tuple[tuple[str, int, int], ...] = (
    ("Ctrl+Alt+A", MOD_CONTROL | MOD_ALT | MOD_NOREPEAT, ord("A")),
    ("Ctrl+Shift+F9", MOD_CONTROL | MOD_SHIFT | MOD_NOREPEAT, 0x78),
    ("Ctrl+Shift+A", MOD_CONTROL | MOD_SHIFT | MOD_NOREPEAT, ord("A")),
)


class _WNDCLASSEXW(ctypes.Structure):
    _fields_ = [
        ("cbSize", wintypes.UINT),
        ("style", wintypes.UINT),
        ("lpfnWndProc", _WNDPROC),
        ("cbClsExtra", ctypes.c_int),
        ("cbWndExtra", ctypes.c_int),
        ("hInstance", wintypes.HINSTANCE),
        ("hIcon", wintypes.HICON),
        ("hCursor", wintypes.HANDLE),
        ("hbrBackground", wintypes.HBRUSH),
        ("lpszMenuName", wintypes.LPCWSTR),
        ("lpszClassName", wintypes.LPCWSTR),
        ("hIconSm", wintypes.HICON),
    ]


_kernel32.GetModuleHandleW.argtypes = [wintypes.LPCWSTR]
_kernel32.GetModuleHandleW.restype = wintypes.HMODULE
_user32.DefWindowProcW.argtypes = [wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM]
_user32.DefWindowProcW.restype = _LRESULT
_user32.RegisterClassExW.argtypes = [ctypes.POINTER(_WNDCLASSEXW)]
_user32.RegisterClassExW.restype = wintypes.ATOM
_user32.CreateWindowExW.argtypes = [
    wintypes.DWORD, wintypes.LPCWSTR, wintypes.LPCWSTR, wintypes.DWORD,
    ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int,
    wintypes.HWND, wintypes.HMENU, wintypes.HINSTANCE, ctypes.c_void_p,
]
_user32.CreateWindowExW.restype = wintypes.HWND
_user32.DestroyWindow.argtypes = [wintypes.HWND]
_user32.DestroyWindow.restype = wintypes.BOOL
_user32.PostMessageW.argtypes = [wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM]
_user32.PostMessageW.restype = wintypes.BOOL
_user32.PostQuitMessage.argtypes = [ctypes.c_int]
_user32.PostQuitMessage.restype = None
_user32.GetMessageW.argtypes = [ctypes.POINTER(wintypes.MSG), wintypes.HWND, wintypes.UINT, wintypes.UINT]
_user32.GetMessageW.restype = wintypes.BOOL
_user32.TranslateMessage.argtypes = [ctypes.POINTER(wintypes.MSG)]
_user32.TranslateMessage.restype = wintypes.BOOL
_user32.DispatchMessageW.argtypes = [ctypes.POINTER(wintypes.MSG)]
_user32.DispatchMessageW.restype = _LRESULT
_user32.RegisterHotKey.argtypes = [wintypes.HWND, ctypes.c_int, wintypes.UINT, wintypes.UINT]
_user32.RegisterHotKey.restype = wintypes.BOOL
_user32.UnregisterHotKey.argtypes = [wintypes.HWND, ctypes.c_int]
_user32.UnregisterHotKey.restype = wintypes.BOOL
_wtsapi32.WTSRegisterSessionNotification.argtypes = [wintypes.HWND, wintypes.DWORD]
_wtsapi32.WTSRegisterSessionNotification.restype = wintypes.BOOL
_wtsapi32.WTSUnRegisterSessionNotification.argtypes = [wintypes.HWND]
_wtsapi32.WTSUnRegisterSessionNotification.restype = wintypes.BOOL
_user32.RegisterPowerSettingNotification.argtypes = [wintypes.HANDLE, ctypes.c_void_p, wintypes.DWORD]
_user32.RegisterPowerSettingNotification.restype = wintypes.HANDLE
_user32.UnregisterPowerSettingNotification.argtypes = [wintypes.HANDLE]
_user32.UnregisterPowerSettingNotification.restype = wintypes.BOOL
_user32.GetForegroundWindow.restype = wintypes.HWND
_user32.GetWindowThreadProcessId.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.DWORD)]
_user32.GetWindowThreadProcessId.restype = wintypes.DWORD
_kernel32.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
_kernel32.OpenProcess.restype = wintypes.HANDLE
_kernel32.QueryFullProcessImageNameW.argtypes = [wintypes.HANDLE, wintypes.DWORD, wintypes.LPWSTR, ctypes.POINTER(wintypes.DWORD)]
_kernel32.QueryFullProcessImageNameW.restype = wintypes.BOOL
_kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
_kernel32.CloseHandle.restype = wintypes.BOOL


class _GUID(ctypes.Structure):
    _fields_ = [("Data1", wintypes.DWORD), ("Data2", wintypes.WORD), ("Data3", wintypes.WORD), ("Data4", ctypes.c_ubyte * 8)]


_DISPLAY_GUID = _GUID(0x6FE69556, 0x704A, 0x47A0, (ctypes.c_ubyte * 8)(0x8F, 0x24, 0xC2, 0x8D, 0x93, 0x6F, 0xDA, 0x47))


class _POWERBROADCAST_SETTING(ctypes.Structure):
    _fields_ = [("PowerSetting", _GUID), ("DataLength", wintypes.DWORD), ("Data", ctypes.c_ubyte * 1)]


def get_foreground_process_name() -> str | None:
    """Return the lowercase executable name of the foreground window, if available."""
    hwnd = _user32.GetForegroundWindow()
    if not hwnd:
        return None
    pid = wintypes.DWORD()
    if not _user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid)) or not pid.value:
        return None
    process = _kernel32.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, False, pid.value)
    if not process:
        return None
    try:
        length = wintypes.DWORD(32768)
        path = ctypes.create_unicode_buffer(length.value)
        if not _kernel32.QueryFullProcessImageNameW(process, 0, path, ctypes.byref(length)):
            return None
        return os.path.basename(path.value).lower()
    finally:
        _kernel32.CloseHandle(process)


class WinEventMonitor:
    """Listens on a hidden top-level Win32 HWND for lock/sleep events and global hotkey."""

    HOTKEY_ID = 1

    def __init__(
        self,
        on_lock: Callable[[], None] | None = None,
        on_unlock: Callable[[], None] | None = None,
        on_hotkey: Callable[[], None] | None = None,
        hotkeys: tuple[tuple[str, int, int], ...] = DEFAULT_HOTKEYS,
    ) -> None:
        self._on_lock = on_lock
        self._on_unlock = on_unlock
        self._on_hotkey = on_hotkey
        self._hotkeys = hotkeys
        self._hwnd: int | None = None
        self._thread: threading.Thread | None = None
        self._ready = threading.Event()
        self._wndproc_ref: _WNDPROC | None = None
        self._hotkey_registered = False
        self._hotkey_label = ""
        self._wts_registered = False
        self._power_notification = None

    @property
    def hotkey_active(self) -> bool:
        return self._hotkey_registered

    @property
    def hotkey_label(self) -> str:
        return self._hotkey_label

    def _safe_call(self, cb: Callable[[], None] | None) -> None:
        if cb is None:
            return
        try:
            cb()
        except Exception as exc:
            _log.debug("WinEvent callback error: %r", exc)

    def _handle_message(self, hwnd: int, msg: int, wparam: int, lparam: int) -> int:
        if msg == WM_WTSSESSION_CHANGE:
            if wparam == WTS_SESSION_LOCK:
                self._safe_call(self._on_lock)
            elif wparam == WTS_SESSION_UNLOCK:
                self._safe_call(self._on_unlock)
            return 0
        if msg == WM_POWERBROADCAST:
            if wparam == PBT_APMSUSPEND:
                self._safe_call(self._on_lock)
            elif wparam in (PBT_APMRESUMEAUTOMATIC, PBT_APMRESUMESUSPEND):
                self._safe_call(self._on_unlock)
            elif wparam == PBT_POWERSETTINGCHANGE:
                try:
                    setting = ctypes.cast(lparam, ctypes.POINTER(_POWERBROADCAST_SETTING)).contents
                    if bytes(setting.PowerSetting) == bytes(_DISPLAY_GUID):
                        state = ctypes.cast(ctypes.addressof(setting) + _POWERBROADCAST_SETTING.Data.offset, ctypes.POINTER(wintypes.DWORD)).contents.value
                        self._safe_call(self._on_lock if state == 0 else self._on_unlock)
                except (ValueError, OSError):
                    pass
            return 1
        if msg == WM_HOTKEY and wparam == self.HOTKEY_ID:
            self._safe_call(self._on_hotkey)
            return 0
        if msg == WM_CLOSE:
            _user32.DestroyWindow(hwnd)
            return 0
        if msg == WM_DESTROY:
            _user32.PostQuitMessage(0)
            return 0
        return int(_user32.DefWindowProcW(hwnd, msg, wparam, lparam))

    def start(self) -> None:
        if self._thread is not None:
            return
        self._ready.clear()
        self._thread = threading.Thread(target=self._run, name="ambisync-win-events", daemon=True)
        self._thread.start()
        self._ready.wait(timeout=1.5)

    def stop(self) -> None:
        hwnd = self._hwnd
        if hwnd:
            try:
                _user32.PostMessageW(hwnd, WM_CLOSE, 0, 0)
            except Exception:
                pass
        if self._thread is not None:
            self._thread.join(timeout=1.5)
            self._thread = None
        self._hwnd = None
        self._hotkey_registered = False
        self._wts_registered = False

    def _run(self) -> None:
        hinst = _kernel32.GetModuleHandleW(None)
        cls_name = f"AmbiSyncEventSink_{id(self)}"
        wndproc = _WNDPROC(self._handle_message)
        self._wndproc_ref = wndproc

        wc = _WNDCLASSEXW()
        wc.cbSize = ctypes.sizeof(_WNDCLASSEXW)
        wc.lpfnWndProc = wndproc
        wc.hInstance = hinst
        wc.lpszClassName = cls_name
        _user32.RegisterClassExW(ctypes.byref(wc))

        # Hidden top-level window (not HWND_MESSAGE) so WM_POWERBROADCAST is delivered.
        hwnd = _user32.CreateWindowExW(
            0, cls_name, "AmbiSyncEventSink", 0, 0, 0, 0, 0, None, None, hinst, None
        )
        self._hwnd = hwnd or None
        if hwnd:
            self._wts_registered = bool(_wtsapi32.WTSRegisterSessionNotification(hwnd, NOTIFY_FOR_THIS_SESSION))
            self._power_notification = _user32.RegisterPowerSettingNotification(hwnd, ctypes.byref(_DISPLAY_GUID), DEVICE_NOTIFY_WINDOW_HANDLE)
            for label, mod, vk in self._hotkeys:
                if _user32.RegisterHotKey(hwnd, self.HOTKEY_ID, mod, vk):
                    self._hotkey_registered = True
                    self._hotkey_label = label
                    break
        self._ready.set()
        if not hwnd:
            return

        msg = wintypes.MSG()
        try:
            while _user32.GetMessageW(ctypes.byref(msg), None, 0, 0) > 0:
                _user32.TranslateMessage(ctypes.byref(msg))
                _user32.DispatchMessageW(ctypes.byref(msg))
        finally:
            if self._hotkey_registered:
                _user32.UnregisterHotKey(hwnd, self.HOTKEY_ID)
            if self._wts_registered:
                _wtsapi32.WTSUnRegisterSessionNotification(hwnd)
            if self._power_notification:
                _user32.UnregisterPowerSettingNotification(self._power_notification)
            self._hwnd = None
            self._hotkey_registered = False
            self._wts_registered = False
