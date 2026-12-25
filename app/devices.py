import ctypes
import ctypes.wintypes
import json
import subprocess
from pathlib import Path
from typing import Any, Dict, List

BASE_DIR = Path(__file__).resolve().parent
NATIVE_BIN = BASE_DIR / "native" / "wasapi_capture.exe"


def set_dpi_awareness() -> None:
    try:
        ctypes.windll.user32.SetProcessDpiAwarenessContext(ctypes.c_void_p(-4))
    except Exception:
        try:
            ctypes.windll.shcore.SetProcessDpiAwareness(2)
        except Exception:
            pass


def list_monitors() -> List[Dict[str, Any]]:
    set_dpi_awareness()
    monitors: List[Dict[str, Any]] = []

    class RECT(ctypes.Structure):
        _fields_ = [
            ("left", ctypes.c_long),
            ("top", ctypes.c_long),
            ("right", ctypes.c_long),
            ("bottom", ctypes.c_long),
        ]

    class MONITORINFOEXW(ctypes.Structure):
        _fields_ = [
            ("cbSize", ctypes.wintypes.DWORD),
            ("rcMonitor", RECT),
            ("rcWork", RECT),
            ("dwFlags", ctypes.wintypes.DWORD),
            ("szDevice", ctypes.wintypes.WCHAR * 32),
        ]

    MONITORENUMPROC = ctypes.WINFUNCTYPE(
        ctypes.c_int,
        ctypes.wintypes.HMONITOR,
        ctypes.wintypes.HDC,
        ctypes.POINTER(RECT),
        ctypes.wintypes.LPARAM,
    )

    def _callback(hmon, hdc, lprect, lparam):
        info = MONITORINFOEXW()
        info.cbSize = ctypes.sizeof(MONITORINFOEXW)
        if ctypes.windll.user32.GetMonitorInfoW(hmon, ctypes.byref(info)):
            r = info.rcMonitor
            idx = len(monitors)
            is_primary = bool(info.dwFlags & 1)
            monitors.append(
                {
                    "id": idx,
                    "name": f"Display {idx + 1}" + (" (Primary)" if is_primary else ""),
                    "shortName": f"Display {idx + 1}",
                    "primary": is_primary,
                    "x": int(r.left),
                    "y": int(r.top),
                    "width": int(r.right - r.left),
                    "height": int(r.bottom - r.top),
                }
            )
        return 1

    try:
        cb = MONITORENUMPROC(_callback)
        ctypes.windll.user32.EnumDisplayMonitors(0, 0, cb, 0)
    except Exception:
        pass

    if not monitors:
        w = ctypes.windll.user32.GetSystemMetrics(0) or 1920
        h = ctypes.windll.user32.GetSystemMetrics(1) or 1080
        monitors.append(
            {
                "id": 0,
                "name": "Display 1 (Primary)",
                "shortName": "Display 1",
                "primary": True,
                "x": 0,
                "y": 0,
                "width": int(w),
                "height": int(h),
            }
        )

    monitors.sort(key=lambda m: (not m["primary"], m["id"]))
    for idx, m in enumerate(monitors):
        m["id"] = idx
        m["shortName"] = f"Display {idx + 1}"
        m["name"] = f"Display {idx + 1}" + (" (Primary)" if m["primary"] else "")
    return monitors


def list_windows() -> List[Dict[str, Any]]:
    """Enumerate visible top-level application windows for Window Capture."""
    user32 = ctypes.windll.user32
    windows: List[Dict[str, Any]] = []
    seen = set()

    WNDENUMPROC = ctypes.WINFUNCTYPE(ctypes.c_bool, ctypes.wintypes.HWND, ctypes.wintypes.LPARAM)

    def _cb(hwnd, _lparam):
        if not user32.IsWindowVisible(hwnd):
            return True
        length = user32.GetWindowTextLengthW(hwnd)
        if length <= 0:
            return True
        buf = ctypes.create_unicode_buffer(length + 1)
        user32.GetWindowTextW(hwnd, buf, length + 1)
        title = buf.value.strip()
        if not title or title in seen:
            return True
        if title in ("Program Manager", "Windows Input Experience", "Settings"):
            return True
        seen.add(title)
        windows.append({"title": title})
        return True

    try:
        user32.EnumWindows(WNDENUMPROC(_cb), 0)
    except Exception:
        pass

    return windows[:40]


def list_audio_devices() -> Dict[str, List[Dict[str, Any]]]:
    if not NATIVE_BIN.exists():
        return {"render": [], "capture": []}
    try:
        proc = subprocess.run(
            [str(NATIVE_BIN), "--list"],
            capture_output=True,
            text=True,
            timeout=6,
            creationflags=subprocess.CREATE_NO_WINDOW,
        )
        if proc.returncode == 0 and proc.stdout.strip():
            return json.loads(proc.stdout.strip())
    except Exception:
        pass
    return {"render": [], "capture": []}
