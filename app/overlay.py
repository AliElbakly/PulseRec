import ctypes
import ctypes.wintypes
import threading
import time
from typing import Optional

GWL_EXSTYLE = -20
WS_EX_LAYERED = 0x00080000
WS_EX_TRANSPARENT = 0x00000020
WS_EX_TOPMOST = 0x00000008
WS_EX_NOACTIVATE = 0x08000000

VK_NAMES = {
    0x08: "Backspace", 0x09: "Tab", 0x0D: "Enter", 0x1B: "Esc", 0x20: "Space",
    0x25: "←", 0x26: "↑", 0x27: "→", 0x28: "↓", 0x2E: "Del",
}


class RecordingOverlay:
    """Lightweight click-through Win32/Tkinter overlay for cursor halo, click rings, and keystrokes."""

    def __init__(self) -> None:
        self._stop_evt = threading.Event()
        self._thread: Optional[threading.Thread] = None

    def start(self, highlight_cursor: bool, highlight_click: bool, show_keys: bool) -> None:
        self.stop()
        if not (highlight_cursor or highlight_click or show_keys):
            return
        self._stop_evt.clear()
        self._thread = threading.Thread(
            target=self._run,
            args=(highlight_cursor, highlight_click, show_keys),
            daemon=True,
        )
        self._thread.start()

    def stop(self) -> None:
        self._stop_evt.set()
        if self._thread and self._thread.is_alive():
            self._thread.join(timeout=1.5)
        self._thread = None

    def _run(self, highlight_cursor: bool, highlight_click: bool, show_keys: bool) -> None:
        try:
            import tkinter as tk
        except Exception:
            return

        user32 = ctypes.windll.user32
        root = tk.Tk()
        root.overrideredirect(True)
        root.attributes("-topmost", True)
        transparent_color = "#010203"
        root.configure(bg=transparent_color)
        root.attributes("-transparentcolor", transparent_color)

        sw = root.winfo_screenwidth()
        sh = root.winfo_screenheight()
        root.geometry(f"{sw}x{sh}+0+0")
        root.update_idletasks()

        # Make window click-through so user interacts normally with apps underneath
        try:
            user32.GetParent.argtypes = [ctypes.wintypes.HWND]
            user32.GetParent.restype = ctypes.wintypes.HWND
            user32.GetWindowLongW.argtypes = [ctypes.wintypes.HWND, ctypes.c_int]
            user32.GetWindowLongW.restype = ctypes.c_long
            user32.SetWindowLongW.argtypes = [ctypes.wintypes.HWND, ctypes.c_int, ctypes.c_long]
            user32.SetWindowLongW.restype = ctypes.c_long
            hwnd = user32.GetParent(root.winfo_id()) or root.winfo_id()
            style = user32.GetWindowLongW(hwnd, GWL_EXSTYLE)
            user32.SetWindowLongW(
                hwnd, GWL_EXSTYLE, style | WS_EX_LAYERED | WS_EX_TRANSPARENT | WS_EX_TOPMOST | WS_EX_NOACTIVATE
            )
        except Exception:
            pass

        canvas = tk.Canvas(root, bg=transparent_color, highlightthickness=0)
        canvas.pack(fill=tk.BOTH, expand=True)

        halo_id = canvas.create_oval(0, 0, 0, 0, outline="#c8ff2e", width=3) if highlight_cursor else None
        click_id = canvas.create_oval(0, 0, 0, 0, outline="#ff4d5a", width=4) if highlight_click else None
        key_bg = canvas.create_rectangle(0, 0, 0, 0, fill="#14181e", outline="#c8ff2e", width=2) if show_keys else None
        key_txt = canvas.create_text(sw // 2, sh - 76, text="", fill="#ffffff", font=("Segoe UI", 16, "bold")) if show_keys else None

        pt = ctypes.wintypes.POINT()
        prev_down = False
        click_until = 0.0
        click_pos = (0, 0)
        last_key_time = 0.0
        prev_keys = set()

        def tick():
            nonlocal prev_down, click_until, click_pos, last_key_time, prev_keys
            if self._stop_evt.is_set():
                root.quit()
                return

            now = time.monotonic()
            user32.GetCursorPos(ctypes.byref(pt))
            cx, cy = pt.x, pt.y

            if halo_id is not None:
                r = 22
                canvas.coords(halo_id, cx - r, cy - r, cx + r, cy + r)

            if click_id is not None:
                is_down = bool(user32.GetAsyncKeyState(0x01) & 0x8000) or bool(user32.GetAsyncKeyState(0x02) & 0x8000)
                if is_down and not prev_down:
                    click_until = now + 0.25
                    click_pos = (cx, cy)
                prev_down = is_down
                if now < click_until:
                    prog = 1.0 - (click_until - now) / 0.25
                    r = int(14 + prog * 26)
                    canvas.coords(click_id, click_pos[0] - r, click_pos[1] - r, click_pos[0] + r, click_pos[1] + r)
                else:
                    canvas.coords(click_id, -10, -10, -10, -10)

            if show_keys and key_txt is not None and key_bg is not None:
                pressed = set()
                label_parts = []
                if user32.GetAsyncKeyState(0x11) & 0x8000:
                    label_parts.append("Ctrl")
                if user32.GetAsyncKeyState(0x10) & 0x8000:
                    label_parts.append("Shift")
                if user32.GetAsyncKeyState(0x12) & 0x8000:
                    label_parts.append("Alt")
                for vk in list(range(0x30, 0x5B)) + list(VK_NAMES.keys()):
                    if user32.GetAsyncKeyState(vk) & 0x8000:
                        pressed.add(vk)
                new_keys = pressed - prev_keys
                prev_keys = pressed
                if new_keys:
                    vk = next(iter(new_keys))
                    name = VK_NAMES.get(vk, chr(vk) if 0x30 <= vk <= 0x5A else "")
                    if name:
                        label_parts.append(name)
                        text = " + ".join(label_parts)
                        canvas.itemconfig(key_txt, text=text)
                        bbox = canvas.bbox(key_txt)
                        if bbox:
                            canvas.coords(key_bg, bbox[0] - 18, bbox[1] - 10, bbox[2] + 18, bbox[3] + 10)
                        last_key_time = now
                elif now - last_key_time > 1.3:
                    canvas.itemconfig(key_txt, text="")
                    canvas.coords(key_bg, -10, -10, -10, -10)

            root.after(20, tick)

        root.after(20, tick)
        try:
            root.mainloop()
        finally:
            try:
                root.destroy()
            except Exception:
                pass
