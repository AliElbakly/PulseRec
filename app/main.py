import argparse
import asyncio
import ctypes
import ctypes.wintypes
import os
import secrets
import shutil
import socket
import subprocess
import tempfile
import threading
import webbrowser
from pathlib import Path
from typing import Optional

from aiohttp import web

from area_picker import pick_screen_area
from devices import list_audio_devices, list_monitors, list_windows
from recorder import MEDIA_EXTENSIONS, RecorderManager
from tray import SystemTrayThread

BASE_DIR = Path(__file__).resolve().parent
UI_DIR = BASE_DIR / "ui"
ICON_PATH = BASE_DIR / "native" / "icon.ico"
SESSION_TOKEN_KEY = web.AppKey("session_token", str)

OFFLINE_CSP = (
    "default-src 'self'; "
    "connect-src 'self'; "
    "img-src 'self' data:; "
    "style-src 'self' 'unsafe-inline'; "
    "script-src 'self'; "
    "media-src 'self'; "
    "font-src 'self'; "
    "object-src 'none'; "
    "base-uri 'self'; "
    "form-action 'self'"
)


class GlobalHotkeyThread(threading.Thread):
    MOD_CONTROL = 0x0002
    MOD_SHIFT = 0x0004
    MOD_NOREPEAT = 0x4000
    WM_HOTKEY = 0x0312
    WM_QUIT = 0x0012
    HK_TOGGLE_RECORD = 1
    HK_TOGGLE_PAUSE = 2

    def __init__(self, manager: RecorderManager) -> None:
        super().__init__(daemon=True)
        self._manager = manager
        self._thread_id: Optional[int] = None

    def run(self) -> None:
        user32 = ctypes.windll.user32
        kernel32 = ctypes.windll.kernel32
        self._thread_id = kernel32.GetCurrentThreadId()

        mods = self.MOD_CONTROL | self.MOD_SHIFT | self.MOD_NOREPEAT
        user32.RegisterHotKey(None, self.HK_TOGGLE_RECORD, mods, ord("R"))
        user32.RegisterHotKey(None, self.HK_TOGGLE_PAUSE, mods, ord("P"))

        msg = ctypes.wintypes.MSG()
        try:
            while user32.GetMessageW(ctypes.byref(msg), None, 0, 0) > 0:
                if msg.message == self.WM_HOTKEY:
                    if msg.wParam == self.HK_TOGGLE_RECORD:
                        threading.Thread(target=self._handle_toggle_record, daemon=True).start()
                    elif msg.wParam == self.HK_TOGGLE_PAUSE:
                        threading.Thread(target=self._handle_toggle_pause, daemon=True).start()
        finally:
            user32.UnregisterHotKey(None, self.HK_TOGGLE_RECORD)
            user32.UnregisterHotKey(None, self.HK_TOGGLE_PAUSE)

    def _handle_toggle_record(self) -> None:
        try:
            if self._manager.state == "idle":
                self._manager.start_recording()
            elif self._manager.state in ("recording", "paused"):
                self._manager.stop_recording()
        except Exception:
            pass

    def _handle_toggle_pause(self) -> None:
        try:
            if self._manager.state in ("recording", "paused"):
                self._manager.toggle_pause()
        except Exception:
            pass

    def stop(self) -> None:
        if self._thread_id:
            try:
                ctypes.windll.user32.PostThreadMessageW(self._thread_id, self.WM_QUIT, 0, 0)
            except Exception:
                pass


def _pick_folder_dialog(initial_dir: str) -> Optional[str]:
    import tkinter as tk
    from tkinter import filedialog

    root = tk.Tk()
    root.withdraw()
    try:
        root.attributes("-topmost", True)
    except Exception:
        pass
    selected = filedialog.askdirectory(
        title="Choose Recordings Folder",
        initialdir=initial_dir if os.path.isdir(initial_dir) else str(BASE_DIR),
    )
    root.destroy()
    return selected or None


def _find_free_port(preferred: int = 18765) -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        try:
            s.bind(("127.0.0.1", preferred))
            return preferred
        except OSError:
            s.bind(("127.0.0.1", 0))
            return int(s.getsockname()[1])


def _lock_window_frame(title_prefix: str, timeout_sec: float = 6.0) -> None:
    """Strip resize border and maximize box from the main app window so its scale stays locked."""
    import time

    user32 = ctypes.windll.user32
    GWL_STYLE = -16
    WS_MAXIMIZEBOX = 0x00010000
    WS_THICKFRAME = 0x00040000
    SWP_NOSIZE = 0x0001
    SWP_NOMOVE = 0x0002
    SWP_NOZORDER = 0x0004
    SWP_FRAMECHANGED = 0x0020

    WNDENUMPROC = ctypes.WINFUNCTYPE(ctypes.wintypes.BOOL, ctypes.wintypes.HWND, ctypes.wintypes.LPARAM)
    user32.EnumWindows.argtypes = [WNDENUMPROC, ctypes.wintypes.LPARAM]
    user32.EnumWindows.restype = ctypes.wintypes.BOOL
    user32.IsWindowVisible.argtypes = [ctypes.wintypes.HWND]
    user32.IsWindowVisible.restype = ctypes.wintypes.BOOL
    user32.GetWindowTextLengthW.argtypes = [ctypes.wintypes.HWND]
    user32.GetWindowTextLengthW.restype = ctypes.c_int
    user32.GetWindowTextW.argtypes = [ctypes.wintypes.HWND, ctypes.wintypes.LPWSTR, ctypes.c_int]
    user32.GetWindowTextW.restype = ctypes.c_int
    user32.GetWindowLongW.argtypes = [ctypes.wintypes.HWND, ctypes.c_int]
    user32.GetWindowLongW.restype = ctypes.c_long
    user32.SetWindowLongW.argtypes = [ctypes.wintypes.HWND, ctypes.c_int, ctypes.c_long]
    user32.SetWindowLongW.restype = ctypes.c_long
    user32.SetWindowPos.argtypes = [
        ctypes.wintypes.HWND, ctypes.wintypes.HWND,
        ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.wintypes.UINT,
    ]
    user32.SetWindowPos.restype = ctypes.wintypes.BOOL

    deadline = time.monotonic() + timeout_sec
    found_hwnd = None

    while time.monotonic() < deadline and not found_hwnd:
        matches = []

        @WNDENUMPROC
        def _cb(hwnd, _lparam):
            if not user32.IsWindowVisible(hwnd):
                return True
            length = user32.GetWindowTextLengthW(hwnd)
            if length > 0:
                buf = ctypes.create_unicode_buffer(length + 1)
                user32.GetWindowTextW(hwnd, buf, length + 1)
                if buf.value.startswith(title_prefix):
                    matches.append(hwnd)
                    return False
            return True

        user32.EnumWindows(_cb, 0)
        if matches:
            found_hwnd = matches[0]
            break
        time.sleep(0.15)

    if not found_hwnd:
        return

    # Give app.js a moment to finish window.resizeTo(1040, 585) before locking the frame
    time.sleep(0.45)
    style = user32.GetWindowLongW(found_hwnd, GWL_STYLE)
    locked_style = style & ~(WS_THICKFRAME | WS_MAXIMIZEBOX)
    if locked_style != style:
        user32.SetWindowLongW(found_hwnd, GWL_STYLE, locked_style)
        user32.SetWindowPos(
            found_hwnd, None, 0, 0, 0, 0,
            SWP_NOMOVE | SWP_NOSIZE | SWP_NOZORDER | SWP_FRAMECHANGED,
        )


def _launch_app_window(url: str, width: int = 1040, height: int = 585, lock_size: bool = False) -> None:
    edge_paths = [
        r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe",
        r"C:\Program Files\Microsoft\Edge\Application\msedge.exe",
        shutil.which("msedge") or "",
    ]
    chrome_paths = [
        r"C:\Program Files\Google\Chrome\Application\chrome.exe",
        r"C:\Program Files (x86)\Google\Chrome\Application\chrome.exe",
        shutil.which("chrome") or "",
    ]
    for browser in edge_paths + chrome_paths:
        if browser and os.path.isfile(browser):
            try:
                subprocess.Popen(
                    [browser, f"--app={url}", f"--window-size={width},{height}"],
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                )
                if lock_size:
                    threading.Thread(
                        target=_lock_window_frame,
                        args=("PulseRec — Screen & Audio Recorder",),
                        daemon=True,
                    ).start()
                return
            except Exception:
                pass
    webbrowser.open(url)


def _is_local_origin(origin: str) -> bool:
    if not origin:
        return True
    return origin.startswith("http://127.0.0.1:") or origin.startswith("http://localhost:")


def create_app(
    manager: RecorderManager,
    session_token: Optional[str] = None,
    on_quit_callback=None,
) -> web.Application:
    token = session_token or secrets.token_urlsafe(24)

    @web.middleware
    async def security_middleware(request: web.Request, handler):
        # Enforce Origin + per-session CSRF token on all mutating API requests
        if request.path.startswith("/api/") and request.method in ("POST", "PUT", "PATCH", "DELETE"):
            origin = request.headers.get("Origin", "")
            if origin and not _is_local_origin(origin):
                return web.json_response({"error": "Forbidden cross-origin request"}, status=403)
            provided = request.headers.get("X-PulseRec-Token", "")
            if not secrets.compare_digest(provided, token):
                return web.json_response({"error": "Missing or invalid session token"}, status=403)

        resp = await handler(request)
        resp.headers["Content-Security-Policy"] = OFFLINE_CSP
        resp.headers["Referrer-Policy"] = "no-referrer"
        resp.headers["X-Content-Type-Options"] = "nosniff"
        return resp

    app = web.Application(middlewares=[security_middleware], client_max_size=1024 * 1024 * 512)
    app[SESSION_TOKEN_KEY] = token

    async def index(request: web.Request) -> web.Response:
        html = (UI_DIR / "index.html").read_text(encoding="utf-8")
        meta = f'<meta name="pulserec-token" content="{token}" />'
        html = html.replace("</head>", f"  {meta}\n</head>", 1)
        return web.Response(text=html, content_type="text/html")

    async def compact_bar(request: web.Request) -> web.Response:
        html = (UI_DIR / "bar.html").read_text(encoding="utf-8")
        meta = f'<meta name="pulserec-token" content="{token}" />'
        html = html.replace("</head>", f"  {meta}\n</head>", 1)
        return web.Response(text=html, content_type="text/html")

    async def pick_area_ep(request: web.Request) -> web.Response:
        rect = await asyncio.to_thread(pick_screen_area)
        if rect:
            updated = await asyncio.to_thread(
                manager.update_settings,
                {"captureMode": "area", "areaRect": rect, "recordScreen": True},
            )
            return web.json_response({"picked": True, "areaRect": rect, "settings": updated})
        return web.json_response({"picked": False, "settings": manager.settings})

    async def open_bar_window_ep(request: web.Request) -> web.Response:
        bar_url = f"http://{request.host}/bar"
        await asyncio.to_thread(_launch_app_window, bar_url, 730, 225)
        return web.json_response({"ok": True, "url": bar_url})

    async def bootstrap(request: web.Request) -> web.Response:
        monitors = await asyncio.to_thread(list_monitors)
        windows = await asyncio.to_thread(list_windows)
        audio = await asyncio.to_thread(list_audio_devices)
        return web.json_response(
            {
                "monitors": monitors,
                "windows": windows,
                "audio": audio,
                "status": manager.get_status(),
                "recordings": manager.list_recordings(),
            }
        )

    async def get_devices(request: web.Request) -> web.Response:
        monitors = await asyncio.to_thread(list_monitors)
        windows = await asyncio.to_thread(list_windows)
        audio = await asyncio.to_thread(list_audio_devices)
        return web.json_response({"monitors": monitors, "windows": windows, "audio": audio})

    async def get_status(request: web.Request) -> web.Response:
        return web.json_response(manager.get_status())

    async def post_settings(request: web.Request) -> web.Response:
        try:
            body = await request.json()
            updated = await asyncio.to_thread(manager.update_settings, body)
            return web.json_response(
                {
                    "settings": updated,
                    "recordings": manager.list_recordings(),
                    "status": manager.get_status(),
                }
            )
        except Exception as exc:
            return web.json_response({"error": str(exc)}, status=400)

    async def start_record(request: web.Request) -> web.Response:
        try:
            status = await asyncio.to_thread(manager.start_recording)
            return web.json_response(status)
        except Exception as exc:
            return web.json_response({"error": str(exc)}, status=400)

    async def toggle_pause(request: web.Request) -> web.Response:
        try:
            status = await asyncio.to_thread(manager.toggle_pause)
            return web.json_response(status)
        except Exception as exc:
            return web.json_response({"error": str(exc)}, status=400)

    async def stop_record(request: web.Request) -> web.Response:
        try:
            status = await asyncio.to_thread(manager.stop_recording)
            return web.json_response({"status": status, "recordings": manager.list_recordings()})
        except Exception as exc:
            return web.json_response({"error": str(exc)}, status=400)

    async def choose_folder(request: web.Request) -> web.Response:
        current = manager.settings.get("saveDir", str(BASE_DIR))
        selected = await asyncio.to_thread(_pick_folder_dialog, current)
        if selected:
            updated = await asyncio.to_thread(manager.update_settings, {"saveDir": selected})
            return web.json_response(
                {"changed": True, "settings": updated, "recordings": manager.list_recordings()}
            )
        return web.json_response({"changed": False, "settings": manager.settings})

    async def open_folder(request: web.Request) -> web.Response:
        folder = Path(manager.settings["saveDir"]).resolve()
        folder.mkdir(parents=True, exist_ok=True)
        try:
            subprocess.Popen(["explorer.exe", str(folder)])
            return web.json_response({"ok": True, "path": str(folder)})
        except Exception as exc:
            return web.json_response({"error": str(exc)}, status=500)

    async def list_recordings_ep(request: web.Request) -> web.Response:
        return web.json_response(
            {"saveDir": manager.settings["saveDir"], "recordings": manager.list_recordings()}
        )

    async def locate_recording(request: web.Request) -> web.Response:
        try:
            body = await request.json()
            path = manager.resolve_recording_path(body.get("name", ""))
            subprocess.Popen(["explorer", "/select,", str(path)])
            return web.json_response({"ok": True, "path": str(path)})
        except Exception as exc:
            return web.json_response({"error": str(exc)}, status=404)

    async def open_recording(request: web.Request) -> web.Response:
        try:
            body = await request.json()
            path = manager.resolve_recording_path(body.get("name", ""))
            os.startfile(str(path))
            return web.json_response({"ok": True, "path": str(path)})
        except Exception as exc:
            return web.json_response({"error": str(exc)}, status=404)

    async def delete_recording(request: web.Request) -> web.Response:
        try:
            manager.delete_recording(request.match_info["name"])
            return web.json_response({"ok": True, "recordings": manager.list_recordings()})
        except Exception as exc:
            return web.json_response({"error": str(exc)}, status=404)

    async def enhance_recording_ep(request: web.Request) -> web.Response:
        try:
            body = await request.json()
            created = await asyncio.to_thread(
                manager.enhance_recording, body.get("name", ""), body.get("strength")
            )
            return web.json_response(
                {"ok": True, "created": created, "recordings": manager.list_recordings()}
            )
        except Exception as exc:
            return web.json_response({"error": str(exc)}, status=400)

    async def upload_enhance_ep(request: web.Request) -> web.Response:
        """Accepts a dropped local audio/video file, enhances with DeepFilterNet3 AI, saves to Recordings."""
        tmp_dir = Path(tempfile.mkdtemp(prefix="pulserec_drop_"))
        try:
            reader = await request.multipart()
            strength = None
            saved_input: Optional[Path] = None
            while True:
                part = await reader.next()
                if part is None:
                    break
                if part.name == "strength":
                    strength = (await part.text()).strip()
                elif part.name == "file" and part.filename:
                    safe_name = Path(part.filename).name
                    ext = Path(safe_name).suffix.lower()
                    if ext not in MEDIA_EXTENSIONS:
                        return web.json_response({"error": f"Unsupported file format: {ext}"}, status=400)
                    saved_input = tmp_dir / safe_name
                    with saved_input.open("wb") as f:
                        while True:
                            chunk = await part.read_chunk(1024 * 256)
                            if not chunk:
                                break
                            f.write(chunk)
            if not saved_input or not saved_input.exists():
                return web.json_response({"error": "No media file uploaded"}, status=400)
            created = await asyncio.to_thread(manager.enhance_uploaded_file, saved_input, strength)
            return web.json_response(
                {"ok": True, "created": created, "recordings": manager.list_recordings()}
            )
        except Exception as exc:
            return web.json_response({"error": str(exc)}, status=400)
        finally:
            shutil.rmtree(tmp_dir, ignore_errors=True)

    async def stream_recording(request: web.Request) -> web.StreamResponse:
        try:
            path = manager.resolve_recording_path(request.match_info["name"])
            return web.FileResponse(path)
        except FileNotFoundError:
            raise web.HTTPNotFound(text="Recording not found")

    async def live_connect(request: web.Request) -> web.Response:
        try:
            body = await request.json()
            st = await asyncio.to_thread(
                manager.connect_live_clarity,
                body.get("mode", "loopback"),
                body.get("inDeviceId", ""),
                body.get("outDeviceId", ""),
                body.get("strength", "medium"),
            )
            return web.json_response({"ok": True, "liveClarity": st})
        except Exception as exc:
            return web.json_response({"error": str(exc)}, status=400)

    async def live_disconnect(request: web.Request) -> web.Response:
        st = await asyncio.to_thread(manager.disconnect_live_clarity)
        return web.json_response({"ok": True, "liveClarity": st})

    async def live_bypass(request: web.Request) -> web.Response:
        try:
            body = await request.json()
            st = await asyncio.to_thread(manager.set_live_bypass, bool(body.get("bypass", False)))
            return web.json_response({"ok": True, "liveClarity": st})
        except Exception as exc:
            return web.json_response({"error": str(exc)}, status=400)

    async def live_open_mixer(request: web.Request) -> web.Response:
        try:
            os.startfile("ms-settings:apps-volume")
            return web.json_response({"ok": True})
        except Exception as exc:
            return web.json_response({"error": str(exc)}, status=500)

    async def shutdown_app(request: web.Request) -> web.Response:
        async def _delayed_exit():
            await asyncio.sleep(0.2)
            if on_quit_callback:
                on_quit_callback()
            else:
                manager.shutdown()
                os._exit(0)

        asyncio.create_task(_delayed_exit())
        return web.json_response({"ok": True})

    async def on_shutdown(a: web.Application) -> None:
        manager.shutdown()

    app.on_shutdown.append(on_shutdown)

    app.router.add_get("/", index)
    app.router.add_get("/bar", compact_bar)
    app.router.add_post("/api/area/pick", pick_area_ep)
    app.router.add_post("/api/bar/open", open_bar_window_ep)
    app.router.add_get("/api/bootstrap", bootstrap)
    app.router.add_get("/api/devices", get_devices)
    app.router.add_get("/api/status", get_status)
    app.router.add_post("/api/settings", post_settings)
    app.router.add_post("/api/record/start", start_record)
    app.router.add_post("/api/record/pause", toggle_pause)
    app.router.add_post("/api/record/stop", stop_record)
    app.router.add_post("/api/folder/choose", choose_folder)
    app.router.add_post("/api/folder/open", open_folder)
    app.router.add_get("/api/recordings", list_recordings_ep)
    app.router.add_post("/api/recordings/locate", locate_recording)
    app.router.add_post("/api/recordings/open", open_recording)
    app.router.add_post("/api/recordings/enhance", enhance_recording_ep)
    app.router.add_post("/api/recordings/upload-enhance", upload_enhance_ep)
    app.router.add_post("/api/live/connect", live_connect)
    app.router.add_post("/api/live/disconnect", live_disconnect)
    app.router.add_post("/api/live/bypass", live_bypass)
    app.router.add_post("/api/live/open-mixer", live_open_mixer)
    app.router.add_delete("/api/recordings/{name}", delete_recording)
    app.router.add_get("/api/recordings/{name}/stream", stream_recording)
    app.router.add_post("/api/shutdown", shutdown_app)
    app.router.add_static("/ui", UI_DIR)

    return app


SINGLE_INSTANCE_MUTEX = "Local\\PulseRec_SingleInstance_v1"
ERROR_ALREADY_EXISTS = 183
WM_BRING_FRONT = 0x0400 + 21


def _acquire_single_instance_mutex():
    """Return mutex handle if this is the sole PulseRec instance, else signal existing and return None."""
    kernel32 = ctypes.windll.kernel32
    user32 = ctypes.windll.user32
    kernel32.CreateMutexW.argtypes = [ctypes.c_void_p, ctypes.wintypes.BOOL, ctypes.wintypes.LPCWSTR]
    kernel32.CreateMutexW.restype = ctypes.wintypes.HANDLE
    user32.FindWindowW.argtypes = [ctypes.wintypes.LPCWSTR, ctypes.wintypes.LPCWSTR]
    user32.FindWindowW.restype = ctypes.wintypes.HWND
    user32.PostMessageW.argtypes = [
        ctypes.wintypes.HWND, ctypes.wintypes.UINT, ctypes.wintypes.WPARAM, ctypes.wintypes.LPARAM
    ]

    h_mutex = kernel32.CreateMutexW(None, True, SINGLE_INSTANCE_MUTEX)
    if kernel32.GetLastError() == ERROR_ALREADY_EXISTS:
        if h_mutex:
            kernel32.CloseHandle(h_mutex)
        hwnd = user32.FindWindowW("PulseRecTrayClass", "PulseRecTray")
        if hwnd:
            user32.PostMessageW(hwnd, WM_BRING_FRONT, 0, 0)
        return None
    return h_mutex


def _cleanup_stale_live_procs() -> None:
    try:
        subprocess.run(
            ["taskkill", "/F", "/IM", "live_enhance.exe"],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            creationflags=subprocess.CREATE_NO_WINDOW,
        )
    except Exception:
        pass


def main() -> None:
    parser = argparse.ArgumentParser(description="PulseRec - Offline Screen & Audio Recorder")
    parser.add_argument("--port", type=int, default=18765)
    parser.add_argument("--no-window", action="store_true")
    args = parser.parse_args()

    instance_mutex = None
    if not args.no_window:
        instance_mutex = _acquire_single_instance_mutex()
        if instance_mutex is None:
            print("PulseRec is already running. Focusing existing window.", flush=True)
            return

    _cleanup_stale_live_procs()
    port = _find_free_port(args.port)
    url = f"http://127.0.0.1:{port}"
    manager = RecorderManager()
    hotkeys = GlobalHotkeyThread(manager)
    hotkeys.start()

    tray: Optional[SystemTrayThread] = None
    def _clean_quit():
        hotkeys.stop()
        if tray:
            tray.stop()
        manager.shutdown()
        os._exit(0)

    if not args.no_window:
        def _tray_toggle():
            try:
                if manager.state == "idle":
                    manager.start_recording()
                elif manager.state in ("recording", "paused"):
                    manager.stop_recording()
            except Exception:
                pass

        def _tray_folder():
            folder = Path(manager.settings["saveDir"]).resolve()
            folder.mkdir(parents=True, exist_ok=True)
            try:
                subprocess.Popen(["explorer.exe", str(folder)])
            except Exception:
                pass

        tray = SystemTrayThread(
            icon_path=ICON_PATH,
            on_open_ui=lambda: _launch_app_window(url, 1040, 585, True),
            on_open_bar=lambda: _launch_app_window(f"{url}/bar", 730, 225),
            on_toggle_record=_tray_toggle,
            on_open_folder=_tray_folder,
            on_quit=_clean_quit,
        )
        tray.start()

    app = create_app(manager, on_quit_callback=_clean_quit)
    print(f"PulseRec (100% Offline, Local-Only) running at {url}", flush=True)

    if not args.no_window:
        async def _open_browser(_app):
            loop = asyncio.get_running_loop()
            loop.call_later(0.45, _launch_app_window, url, 1040, 585, True)

        app.on_startup.append(_open_browser)

    try:
        web.run_app(app, host="127.0.0.1", port=port, print=None)
    except KeyboardInterrupt:
        pass
    finally:
        hotkeys.stop()
        if tray:
            tray.stop()
        manager.shutdown()


if __name__ == "__main__":
    main()
