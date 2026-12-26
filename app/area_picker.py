import ctypes
from typing import Dict, Optional

from devices import set_dpi_awareness


def pick_screen_area() -> Optional[Dict[str, int]]:
    """Open a fullscreen translucent drag-to-select overlay with a dashed highlight border."""
    set_dpi_awareness()
    import tkinter as tk

    result: Optional[Dict[str, int]] = None
    root = tk.Tk()
    root.overrideredirect(True)
    root.attributes("-topmost", True)
    root.attributes("-alpha", 0.28)
    root.configure(bg="#0a0c10")

    # Span virtual screen (all monitors)
    user32 = ctypes.windll.user32
    vx = int(user32.GetSystemMetrics(76))  # SM_XVIRTUALSCREEN
    vy = int(user32.GetSystemMetrics(77))  # SM_YVIRTUALSCREEN
    vw = int(user32.GetSystemMetrics(78)) or root.winfo_screenwidth()
    vh = int(user32.GetSystemMetrics(79)) or root.winfo_screenheight()
    root.geometry(f"{vw}x{vh}+{vx}+{vy}")

    canvas = tk.Canvas(root, bg="#0a0c10", highlightthickness=0, cursor="crosshair")
    canvas.pack(fill=tk.BOTH, expand=True)

    hint = canvas.create_text(
        vw // 2,
        48,
        text="Drag to select recording area  •  Press ESC to cancel",
        fill="#d8ff4d",
        font=("Segoe UI", 14, "bold"),
    )

    drag = {"x0": 0, "y0": 0, "rect": None, "label": None}

    def on_down(e):
        drag["x0"], drag["y0"] = e.x, e.y
        if drag["rect"]:
            canvas.delete(drag["rect"])
        if drag["label"]:
            canvas.delete(drag["label"])
        drag["rect"] = canvas.create_rectangle(
            e.x, e.y, e.x, e.y, outline="#c8ff2e", width=3, dash=(10, 6)
        )
        drag["label"] = canvas.create_text(
            e.x, max(20, e.y - 16), text="", fill="#ffffff", font=("Segoe UI", 11, "bold")
        )

    def on_move(e):
        if not drag["rect"]:
            return
        x1, y1 = min(drag["x0"], e.x), min(drag["y0"], e.y)
        x2, y2 = max(drag["x0"], e.x), max(drag["y0"], e.y)
        canvas.coords(drag["rect"], x1, y1, x2, y2)
        canvas.coords(drag["label"], (x1 + x2) // 2, max(20, y1 - 16))
        canvas.itemconfig(drag["label"], text=f"{x2 - x1} × {y2 - y1}")

    def on_up(e):
        nonlocal result
        x1, y1 = min(drag["x0"], e.x), min(drag["y0"], e.y)
        x2, y2 = max(drag["x0"], e.x), max(drag["y0"], e.y)
        w, h = x2 - x1, y2 - y1
        if w >= 64 and h >= 64:
            # Ensure even dimensions for H.264 / HEVC
            w -= w % 2
            h -= h % 2
            result = {"x": vx + int(x1), "y": vy + int(y1), "width": int(w), "height": int(h)}
        root.quit()

    def on_esc(_e):
        root.quit()

    canvas.bind("<ButtonPress-1>", on_down)
    canvas.bind("<B1-Motion>", on_move)
    canvas.bind("<ButtonRelease-1>", on_up)
    root.bind("<Escape>", on_esc)
    root.focus_force()
    root.mainloop()
    try:
        root.destroy()
    except Exception:
        pass
    return result
