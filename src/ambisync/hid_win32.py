"""Shared 64-bit-safe Win32 HID device discovery and overlapped transport."""

from __future__ import annotations

from collections.abc import Callable
import ctypes
from ctypes import wintypes
import struct
from dataclasses import dataclass

_setupapi = ctypes.WinDLL("setupapi", use_last_error=True)
_hid = ctypes.WinDLL("hid", use_last_error=True)
_kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)

_DIGCF_PRESENT = 0x02
_DIGCF_DEVICEINTERFACE = 0x10
_GENERIC_READ = 0x80000000
_GENERIC_WRITE = 0x40000000
_FILE_SHARE_READ = 0x01
_FILE_SHARE_WRITE = 0x02
_OPEN_EXISTING = 3
_FILE_FLAG_OVERLAPPED = 0x40000000
_ERROR_IO_PENDING = 997
_WAIT_OBJECT_0 = 0
_INVALID_HANDLE_VALUE = wintypes.HANDLE(-1).value


class _GUID(ctypes.Structure):
    _fields_ = [
        ("Data1", wintypes.DWORD),
        ("Data2", wintypes.WORD),
        ("Data3", wintypes.WORD),
        ("Data4", ctypes.c_ubyte * 8),
    ]


class _SP_DEVICE_INTERFACE_DATA(ctypes.Structure):
    _fields_ = [
        ("cbSize", wintypes.DWORD),
        ("InterfaceClassGuid", _GUID),
        ("Flags", wintypes.DWORD),
        ("Reserved", ctypes.POINTER(ctypes.c_ulong)),
    ]


class _HIDD_ATTRIBUTES(ctypes.Structure):
    _fields_ = [
        ("Size", wintypes.ULONG),
        ("VendorID", wintypes.USHORT),
        ("ProductID", wintypes.USHORT),
        ("VersionNumber", wintypes.USHORT),
    ]


class _HIDP_CAPS(ctypes.Structure):
    _fields_ = [
        ("Usage", wintypes.USHORT),
        ("UsagePage", wintypes.USHORT),
        ("InputReportByteLength", wintypes.USHORT),
        ("OutputReportByteLength", wintypes.USHORT),
        ("FeatureReportByteLength", wintypes.USHORT),
        ("Reserved", wintypes.USHORT * 17),
        ("NumberLinkCollectionNodes", wintypes.USHORT),
        ("NumberInputButtonCaps", wintypes.USHORT),
        ("NumberInputValueCaps", wintypes.USHORT),
        ("NumberInputDataIndices", wintypes.USHORT),
        ("NumberOutputButtonCaps", wintypes.USHORT),
        ("NumberOutputValueCaps", wintypes.USHORT),
        ("NumberOutputDataIndices", wintypes.USHORT),
        ("NumberFeatureButtonCaps", wintypes.USHORT),
        ("NumberFeatureValueCaps", wintypes.USHORT),
        ("NumberFeatureDataIndices", wintypes.USHORT),
    ]


class _OVERLAPPED(ctypes.Structure):
    _fields_ = [
        ("Internal", ctypes.c_size_t),
        ("InternalHigh", ctypes.c_size_t),
        ("Offset", wintypes.DWORD),
        ("OffsetHigh", wintypes.DWORD),
        ("hEvent", wintypes.HANDLE),
    ]


_setupapi.SetupDiGetClassDevsW.argtypes = [ctypes.c_void_p, wintypes.LPCWSTR, wintypes.HWND, wintypes.DWORD]
_setupapi.SetupDiGetClassDevsW.restype = wintypes.HANDLE
_setupapi.SetupDiDestroyDeviceInfoList.argtypes = [wintypes.HANDLE]
_setupapi.SetupDiDestroyDeviceInfoList.restype = wintypes.BOOL
_setupapi.SetupDiEnumDeviceInterfaces.argtypes = [
    wintypes.HANDLE, ctypes.c_void_p, ctypes.POINTER(_GUID), wintypes.DWORD, ctypes.POINTER(_SP_DEVICE_INTERFACE_DATA)
]
_setupapi.SetupDiEnumDeviceInterfaces.restype = wintypes.BOOL
_setupapi.SetupDiGetDeviceInterfaceDetailW.argtypes = [
    wintypes.HANDLE, ctypes.POINTER(_SP_DEVICE_INTERFACE_DATA), ctypes.c_void_p,
    wintypes.DWORD, ctypes.POINTER(wintypes.DWORD), ctypes.c_void_p,
]
_setupapi.SetupDiGetDeviceInterfaceDetailW.restype = wintypes.BOOL

_kernel32.CreateFileW.argtypes = [
    wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD, ctypes.c_void_p, wintypes.DWORD, wintypes.DWORD, wintypes.HANDLE
]
_kernel32.CreateFileW.restype = wintypes.HANDLE
_kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
_kernel32.CloseHandle.restype = wintypes.BOOL
_kernel32.WriteFile.argtypes = [wintypes.HANDLE, ctypes.c_void_p, wintypes.DWORD, ctypes.POINTER(wintypes.DWORD), ctypes.c_void_p]
_kernel32.WriteFile.restype = wintypes.BOOL
_kernel32.ReadFile.argtypes = [wintypes.HANDLE, ctypes.c_void_p, wintypes.DWORD, ctypes.POINTER(wintypes.DWORD), ctypes.c_void_p]
_kernel32.ReadFile.restype = wintypes.BOOL
_kernel32.CreateEventW.argtypes = [ctypes.c_void_p, wintypes.BOOL, wintypes.BOOL, wintypes.LPCWSTR]
_kernel32.CreateEventW.restype = wintypes.HANDLE
_kernel32.ResetEvent.argtypes = [wintypes.HANDLE]
_kernel32.ResetEvent.restype = wintypes.BOOL
_kernel32.WaitForSingleObject.argtypes = [wintypes.HANDLE, wintypes.DWORD]
_kernel32.WaitForSingleObject.restype = wintypes.DWORD
_kernel32.GetOverlappedResult.argtypes = [wintypes.HANDLE, ctypes.POINTER(_OVERLAPPED), ctypes.POINTER(wintypes.DWORD), wintypes.BOOL]
_kernel32.GetOverlappedResult.restype = wintypes.BOOL
_kernel32.CancelIoEx.argtypes = [wintypes.HANDLE, ctypes.POINTER(_OVERLAPPED)]
_kernel32.CancelIoEx.restype = wintypes.BOOL

_hid.HidD_GetHidGuid.argtypes = [ctypes.POINTER(_GUID)]
_hid.HidD_GetAttributes.argtypes = [wintypes.HANDLE, ctypes.POINTER(_HIDD_ATTRIBUTES)]
_hid.HidD_GetAttributes.restype = wintypes.BOOLEAN
_hid.HidD_GetPreparsedData.argtypes = [wintypes.HANDLE, ctypes.POINTER(ctypes.c_void_p)]
_hid.HidD_GetPreparsedData.restype = wintypes.BOOLEAN
_hid.HidD_FreePreparsedData.argtypes = [ctypes.c_void_p]
_hid.HidD_FreePreparsedData.restype = wintypes.BOOLEAN
_hid.HidP_GetCaps.argtypes = [ctypes.c_void_p, ctypes.POINTER(_HIDP_CAPS)]
_hid.HidP_GetCaps.restype = wintypes.LONG
_hid.HidD_SetFeature.argtypes = [wintypes.HANDLE, ctypes.c_void_p, wintypes.ULONG]
_hid.HidD_SetFeature.restype = wintypes.BOOLEAN
_hid.HidD_GetFeature.argtypes = [wintypes.HANDLE, ctypes.c_void_p, wintypes.ULONG]
_hid.HidD_GetFeature.restype = wintypes.BOOLEAN
_hid.HidD_GetProductString.argtypes = [wintypes.HANDLE, ctypes.c_void_p, wintypes.ULONG]
_hid.HidD_GetProductString.restype = wintypes.BOOLEAN


@dataclass(frozen=True, slots=True)
class HidDeviceInfo:
    """Metadata describing a single matching Windows HID interface."""

    path: str
    vid: int
    pid: int
    usage_page: int
    usage: int
    in_len: int
    out_len: int
    feat_len: int
    product_name: str = ""


def _read_product_string(handle: int) -> str:
    buf = ctypes.create_unicode_buffer(128)
    try:
        if _hid.HidD_GetProductString(handle, buf, ctypes.sizeof(buf)):
            return buf.value.strip()
    except Exception:
        pass
    return ""


def enumerate_hid_devices(
    vid: int | None = None,
    pid: int | None = None,
    usage_page: int | None = None,
    usage: int | None = None,
) -> list[HidDeviceInfo]:
    """Enumerate present HID interfaces matching optional VID/PID/usage filters."""
    guid = _GUID()
    _hid.HidD_GetHidGuid(ctypes.byref(guid))
    devinfo = _setupapi.SetupDiGetClassDevsW(
        ctypes.byref(guid), None, None, _DIGCF_PRESENT | _DIGCF_DEVICEINTERFACE
    )
    if devinfo == _INVALID_HANDLE_VALUE:
        return []

    found: list[HidDeviceInfo] = []
    try:
        idx = 0
        while True:
            ifd = _SP_DEVICE_INTERFACE_DATA()
            ifd.cbSize = ctypes.sizeof(_SP_DEVICE_INTERFACE_DATA)
            if not _setupapi.SetupDiEnumDeviceInterfaces(devinfo, None, ctypes.byref(guid), idx, ctypes.byref(ifd)):
                break
            idx += 1

            req = wintypes.DWORD(0)
            _setupapi.SetupDiGetDeviceInterfaceDetailW(devinfo, ctypes.byref(ifd), None, 0, ctypes.byref(req), None)
            if req.value < 8:
                continue
            buf = ctypes.create_string_buffer(req.value)
            struct.pack_into("<I", buf, 0, 8)
            if not _setupapi.SetupDiGetDeviceInterfaceDetailW(devinfo, ctypes.byref(ifd), buf, req.value, None, None):
                continue

            path = ctypes.wstring_at(ctypes.addressof(buf) + 4)
            h = _kernel32.CreateFileW(path, 0, _FILE_SHARE_READ | _FILE_SHARE_WRITE, None, _OPEN_EXISTING, 0, None)
            if h == _INVALID_HANDLE_VALUE:
                continue
            try:
                attrs = _HIDD_ATTRIBUTES()
                attrs.Size = ctypes.sizeof(_HIDD_ATTRIBUTES)
                if not _hid.HidD_GetAttributes(h, ctypes.byref(attrs)):
                    continue
                if vid is not None and attrs.VendorID != vid:
                    continue
                if pid is not None and attrs.ProductID != pid:
                    continue
                pp = ctypes.c_void_p()
                if not _hid.HidD_GetPreparsedData(h, ctypes.byref(pp)):
                    continue
                caps = _HIDP_CAPS()
                status = _hid.HidP_GetCaps(pp, ctypes.byref(caps))
                _hid.HidD_FreePreparsedData(pp)
                if status < 0:
                    continue
                if usage_page is not None and caps.UsagePage != usage_page:
                    continue
                if usage is not None and caps.Usage != usage:
                    continue
                found.append(
                    HidDeviceInfo(
                        path=path,
                        vid=attrs.VendorID,
                        pid=attrs.ProductID,
                        usage_page=caps.UsagePage,
                        usage=caps.Usage,
                        in_len=caps.InputReportByteLength,
                        out_len=caps.OutputReportByteLength,
                        feat_len=caps.FeatureReportByteLength,
                        product_name=_read_product_string(h),
                    )
                )
            finally:
                _kernel32.CloseHandle(h)
    finally:
        _setupapi.SetupDiDestroyDeviceInfoList(devinfo)
    return found


class HidHandle:
    """Overlapped Win32 HID device handle supporting Feature, Output, and Input reports."""

    def __init__(self, path: str) -> None:
        self.path = path
        self._handle: int | None = None
        self._write_event: int | None = None
        self._read_event: int | None = None

    def open(self) -> bool:
        if self._handle is not None:
            return True
        h = _kernel32.CreateFileW(
            self.path,
            _GENERIC_READ | _GENERIC_WRITE,
            _FILE_SHARE_READ | _FILE_SHARE_WRITE,
            None,
            _OPEN_EXISTING,
            _FILE_FLAG_OVERLAPPED,
            None,
        )
        if h == _INVALID_HANDLE_VALUE:
            return False
        self._handle = h
        return True

    def close(self) -> None:
        if self._handle is not None:
            _kernel32.CloseHandle(self._handle)
            self._handle = None
        for attr in ("_write_event", "_read_event"):
            ev = getattr(self, attr)
            if ev:
                _kernel32.CloseHandle(ev)
                setattr(self, attr, None)

    def _ensure_event(self, attr: str) -> int | None:
        ev = getattr(self, attr)
        if not ev:
            ev = _kernel32.CreateEventW(None, True, False, None)
            if not ev:
                return None
            setattr(self, attr, ev)
        _kernel32.ResetEvent(ev)
        return ev

    def set_feature(self, data: bytes) -> bool:
        if self._handle is None:
            return False
        arr = (ctypes.c_ubyte * len(data)).from_buffer_copy(data)
        return bool(_hid.HidD_SetFeature(self._handle, arr, len(data)))

    def get_feature(self, report_id: int, length: int = 64) -> bytes | None:
        if self._handle is None or length < 1:
            return None
        arr = (ctypes.c_ubyte * length)()
        arr[0] = report_id & 0xFF
        if not _hid.HidD_GetFeature(self._handle, arr, length):
            return None
        return bytes(arr)

    def write_report(self, data: bytes, timeout_ms: int = 500) -> bool:
        if self._handle is None:
            return False
        ev = self._ensure_event("_write_event")
        if not ev:
            return False
        ov = _OVERLAPPED()
        ov.hEvent = ev
        written = wintypes.DWORD(0)
        arr = (ctypes.c_ubyte * len(data)).from_buffer_copy(data)
        ok = _kernel32.WriteFile(self._handle, arr, len(data), ctypes.byref(written), ctypes.byref(ov))
        if not ok:
            if ctypes.get_last_error() != _ERROR_IO_PENDING:
                return False
            wait = _kernel32.WaitForSingleObject(ev, timeout_ms)
            if wait != _WAIT_OBJECT_0:
                _kernel32.CancelIoEx(self._handle, ctypes.byref(ov))
                _kernel32.GetOverlappedResult(self._handle, ctypes.byref(ov), ctypes.byref(written), True)
                return False
            if not _kernel32.GetOverlappedResult(self._handle, ctypes.byref(ov), ctypes.byref(written), False):
                return False
        return written.value == len(data)

    def read_report(self, size: int = 64, timeout_ms: int = 500) -> bytes | None:
        if self._handle is None:
            return None
        ev = self._ensure_event("_read_event")
        if not ev:
            return None
        ov = _OVERLAPPED()
        ov.hEvent = ev
        read_len = wintypes.DWORD(0)
        buf = (ctypes.c_ubyte * size)()
        ok = _kernel32.ReadFile(self._handle, buf, size, ctypes.byref(read_len), ctypes.byref(ov))
        if not ok:
            if ctypes.get_last_error() != _ERROR_IO_PENDING:
                return None
            wait = _kernel32.WaitForSingleObject(ev, timeout_ms)
            if wait != _WAIT_OBJECT_0:
                _kernel32.CancelIoEx(self._handle, ctypes.byref(ov))
                _kernel32.GetOverlappedResult(self._handle, ctypes.byref(ov), ctypes.byref(read_len), True)
                return None
            if not _kernel32.GetOverlappedResult(self._handle, ctypes.byref(ov), ctypes.byref(read_len), False):
                return None
        return bytes(buf[: read_len.value])


def open_first_hid(vid: int, pid: int, usage_page: int, usage: int) -> HidHandle | None:
    """Open the first matching HID interface, or return None if unavailable."""
    for dev in enumerate_hid_devices(vid, pid, usage_page=usage_page, usage=usage):
        handle = HidHandle(dev.path)
        if handle.open():
            return handle
    return None


def open_matching_hid(
    predicate: Callable[[HidDeviceInfo], bool],
    vid: int | None = None,
) -> HidHandle | None:
    """Open the first present HID interface matching `predicate`."""
    for dev in enumerate_hid_devices(vid=vid):
        if predicate(dev):
            handle = HidHandle(dev.path)
            if handle.open():
                return handle
    return None
