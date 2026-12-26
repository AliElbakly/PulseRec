import ctypes
import ctypes.wintypes
import threading
from pathlib import Path
from typing import Callable, Optional

# Pure Win32 System Tray Icon using ctypes (zero external dependencies)
WM_DESTROY = 0x0002
WM_COMMAND = 0x0111
WM_USER = 0x0400
WM_TRAYICON = WM_USER + 20
WM_BRING_FRONT = WM_USER + 21
WM_LBUTTONDBLCLK = 0x0203
WM_RBUTTONUP = 0x0205

NIM_ADD = 0x00000000
NIM_DELETE = 0x00000002
NIF_MESSAGE = 0x00000001
NIF_ICON = 0x00000002
NIF_TIP = 0x00000004

IMAGE_ICON = 1
LR_LOADFROMFILE = 0x00000010
LR_DEFAULTSIZE = 0x00000040
TPM_BOTTOMALIGN = 0x0020
TPM_LEFTALIGN = 0x0000
MF_STRING = 0x00000000
MF_SEPARATOR = 0x00000800

ID_OPEN_UI = 1001
ID_OPEN_BAR = 1005
ID_TOGGLE_REC = 1002
ID_OPEN_FOLDER = 1003
ID_QUIT = 1004


class NOTIFYICONDATAW(ctypes.Structure):
    _fields_ = [
        ("cbSize", ctypes.wintypes.DWORD),
        ("hWnd", ctypes.wintypes.HWND),
        ("uID", ctypes.wintypes.UINT),
        ("uFlags", ctypes.wintypes.UINT),
        ("uCallbackMessage", ctypes.wintypes.UINT),
        ("hIcon", ctypes.wintypes.HICON),
        ("szTip", ctypes.wintypes.WCHAR * 128),
        ("dwState", ctypes.wintypes.DWORD),
        ("dwStateMask", ctypes.wintypes.DWORD),
        ("szInfo", ctypes.wintypes.WCHAR * 256),
        ("uVersion", ctypes.wintypes.UINT),
        ("szInfoTitle", ctypes.wintypes.WCHAR * 64),
        ("dwInfoFlags", ctypes.wintypes.DWORD),
    ]


class WNDCLASSW(ctypes.Structure):
    _fields_ = [
        ("style", ctypes.wintypes.UINT),
        ("lpfnWndProc", ctypes.WINFUNCTYPE(ctypes.c_longlong, ctypes.wintypes.HWND, ctypes.wintypes.UINT, ctypes.wintypes.WPARAM, ctypes.wintypes.LPARAM)),
        ("cbClsExtra", ctypes.c_int),
        ("cbWndExtra", ctypes.c_int),
        ("hInstance", ctypes.wintypes.HINSTANCE),
        ("hIcon", ctypes.wintypes.HICON),
        ("hCursor", ctypes.wintypes.HICON),
        ("hbrBackground", ctypes.wintypes.HBRUSH),
        ("lpszMenuName", ctypes.wintypes.LPCWSTR),
        ("lpszClassName", ctypes.wintypes.LPCWSTR),
    ]


class SystemTrayThread(threading.Thread):
    def __init__(
        self,
        icon_path: Path,
        on_open_ui: Callable[[], None],
        on_toggle_record: Callable[[], None],
        on_open_folder: Callable[[], None],
        on_quit: Callable[[], None],
        on_open_bar: Optional[Callable[[], None]] = None,
    ) -> None:
        super().__init__(daemon=True)
        self._icon_path = icon_path
        self._on_open_ui = on_open_ui
        self._on_open_bar = on_open_bar
        self._on_toggle_record = on_toggle_record
        self._on_open_folder = on_open_folder
        self._on_quit = on_quit
        self._hwnd: Optional[int] = None

    def run(self) -> None:
        user32 = ctypes.windll.user32
        shell32 = ctypes.windll.shell32
        kernel32 = ctypes.windll.kernel32

        # Explicit 64-bit Win32 signatures so handles and LPCWSTR strings are never truncated
        kernel32.GetModuleHandleW.argtypes = [ctypes.wintypes.LPCWSTR]
        kernel32.GetModuleHandleW.restype = ctypes.wintypes.HMODULE
        user32.CreatePopupMenu.argtypes = []
        user32.CreatePopupMenu.restype = ctypes.wintypes.HMENU
        user32.AppendMenuW.argtypes = [
            ctypes.wintypes.HMENU,
            ctypes.wintypes.UINT,
            ctypes.c_size_t,
            ctypes.wintypes.LPCWSTR,
        ]
        user32.AppendMenuW.restype = ctypes.wintypes.BOOL
        user32.TrackPopupMenu.argtypes = [
            ctypes.wintypes.HMENU,
            ctypes.wintypes.UINT,
            ctypes.c_int,
            ctypes.c_int,
            ctypes.c_int,
            ctypes.wintypes.HWND,
            ctypes.c_void_p,
        ]
        user32.TrackPopupMenu.restype = ctypes.wintypes.BOOL
        user32.DestroyMenu.argtypes = [ctypes.wintypes.HMENU]
        user32.DestroyMenu.restype = ctypes.wintypes.BOOL
        user32.SetForegroundWindow.argtypes = [ctypes.wintypes.HWND]
        user32.SetForegroundWindow.restype = ctypes.wintypes.BOOL
        user32.PostMessageW.argtypes = [
            ctypes.wintypes.HWND,
            ctypes.wintypes.UINT,
            ctypes.wintypes.WPARAM,
            ctypes.wintypes.LPARAM,
        ]
        user32.PostMessageW.restype = ctypes.wintypes.BOOL
        user32.DefWindowProcW.argtypes = [
            ctypes.wintypes.HWND,
            ctypes.wintypes.UINT,
            ctypes.wintypes.WPARAM,
            ctypes.wintypes.LPARAM,
        ]
        user32.DefWindowProcW.restype = ctypes.c_ssize_t
        user32.CreateWindowExW.argtypes = [
            ctypes.wintypes.DWORD,
            ctypes.wintypes.LPCWSTR,
            ctypes.wintypes.LPCWSTR,
            ctypes.wintypes.DWORD,
            ctypes.c_int,
            ctypes.c_int,
            ctypes.c_int,
            ctypes.c_int,
            ctypes.wintypes.HWND,
            ctypes.wintypes.HMENU,
            ctypes.wintypes.HINSTANCE,
            ctypes.wintypes.LPVOID,
        ]
        user32.CreateWindowExW.restype = ctypes.wintypes.HWND
        user32.LoadImageW.argtypes = [
            ctypes.wintypes.HINSTANCE,
            ctypes.wintypes.LPCWSTR,
            ctypes.wintypes.UINT,
            ctypes.c_int,
            ctypes.c_int,
            ctypes.wintypes.UINT,
        ]
        user32.LoadImageW.restype = ctypes.wintypes.HANDLE
        user32.LoadIconW.argtypes = [ctypes.wintypes.HINSTANCE, ctypes.c_void_p]
        user32.LoadIconW.restype = ctypes.wintypes.HICON

        hinst = kernel32.GetModuleHandleW(None)

        WNDPROC = ctypes.WINFUNCTYPE(
            ctypes.c_longlong,
            ctypes.wintypes.HWND,
            ctypes.wintypes.UINT,
            ctypes.wintypes.WPARAM,
            ctypes.wintypes.LPARAM,
        )

        def _wnd_proc(hwnd, msg, wparam, lparam):
            if msg == WM_TRAYICON:
                if lparam == WM_LBUTTONDBLCLK:
                    threading.Thread(target=self._on_open_ui, daemon=True).start()
                elif lparam == WM_RBUTTONUP:
                    menu = user32.CreatePopupMenu()
                    user32.AppendMenuW(menu, MF_STRING, ID_OPEN_UI, "Open PulseRec")
                    if self._on_open_bar:
                        user32.AppendMenuW(menu, MF_STRING, ID_OPEN_BAR, "Floating Record Bar")
                    user32.AppendMenuW(menu, MF_STRING, ID_TOGGLE_REC, "Start / Stop Recording")
                    user32.AppendMenuW(menu, MF_STRING, ID_OPEN_FOLDER, "Open Recordings Folder")
                    user32.AppendMenuW(menu, MF_SEPARATOR, 0, None)
                    user32.AppendMenuW(menu, MF_STRING, ID_QUIT, "Quit PulseRec")
                    pt = ctypes.wintypes.POINT()
                    user32.GetCursorPos(ctypes.byref(pt))
                    user32.SetForegroundWindow(hwnd)
                    user32.TrackPopupMenu(menu, TPM_LEFTALIGN | TPM_BOTTOMALIGN, pt.x, pt.y, 0, hwnd, None)
                    user32.PostMessageW(hwnd, 0, 0, 0)  # WM_NULL so clicking outside dismisses cleanly
                    user32.DestroyMenu(menu)
                return 0
            if msg == WM_COMMAND:
                cmd_id = wparam & 0xFFFF
                if cmd_id == ID_OPEN_UI:
                    threading.Thread(target=self._on_open_ui, daemon=True).start()
                elif cmd_id == ID_OPEN_BAR and self._on_open_bar:
                    threading.Thread(target=self._on_open_bar, daemon=True).start()
                elif cmd_id == ID_TOGGLE_REC:
                    threading.Thread(target=self._on_toggle_record, daemon=True).start()
                elif cmd_id == ID_OPEN_FOLDER:
                    threading.Thread(target=self._on_open_folder, daemon=True).start()
                elif cmd_id == ID_QUIT:
                    threading.Thread(target=self._on_quit, daemon=True).start()
                return 0
            if msg == WM_BRING_FRONT:
                threading.Thread(target=self._on_open_ui, daemon=True).start()
                return 0
            if msg == WM_DESTROY:
                user32.PostQuitMessage(0)
                return 0
            return user32.DefWindowProcW(hwnd, msg, wparam, lparam)

        self._proc_ref = WNDPROC(_wnd_proc)
        cls_name = "PulseRecTrayClass"
        wc = WNDCLASSW()
        wc.lpfnWndProc = self._proc_ref
        wc.hInstance = hinst
        wc.lpszClassName = cls_name
        user32.RegisterClassW(ctypes.byref(wc))

        hwnd = user32.CreateWindowExW(0, cls_name, "PulseRecTray", 0, 0, 0, 0, 0, None, None, hinst, None)
        if not hwnd:
            return
        self._hwnd = hwnd

        hicon = None
        if self._icon_path.exists():
            hicon = user32.LoadImageW(None, str(self._icon_path), IMAGE_ICON, 0, 0, LR_LOADFROMFILE | LR_DEFAULTSIZE)
        if not hicon:
            hicon = user32.LoadIconW(None, 32512)

        nid = NOTIFYICONDATAW()
        nid.cbSize = ctypes.sizeof(NOTIFYICONDATAW)
        nid.hWnd = hwnd
        nid.uID = 1
        nid.uFlags = NIF_MESSAGE | NIF_ICON | NIF_TIP
        nid.uCallbackMessage = WM_TRAYICON
        nid.hIcon = hicon
        nid.szTip = "PulseRec — Offline Screen & Audio Recorder"
        shell32.Shell_NotifyIconW(NIM_ADD, ctypes.byref(nid))

        msg = ctypes.wintypes.MSG()
        try:
            while user32.GetMessageW(ctypes.byref(msg), None, 0, 0) > 0:
                user32.TranslateMessage(ctypes.byref(msg))
                user32.DispatchMessageW(ctypes.byref(msg))
        finally:
            shell32.Shell_NotifyIconW(NIM_DELETE, ctypes.byref(nid))

    def stop(self) -> None:
        if self._hwnd:
            try:
                ctypes.windll.user32.PostMessageW(self._hwnd, WM_DESTROY, 0, 0)
            except Exception:
                pass
