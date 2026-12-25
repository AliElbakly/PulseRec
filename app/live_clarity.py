import json
import subprocess
import threading
from pathlib import Path
from typing import Any, Dict, Optional

BASE_DIR = Path(__file__).resolve().parent
LIVE_ENHANCE_BIN = BASE_DIR / "native" / "live_enhance.exe"


class LiveClarityController:
    """Manages the standalone RNNoise C++ real-time headset audio enhancer."""

    def __init__(self) -> None:
        self._lock = threading.RLock()
        self._proc: Optional[subprocess.Popen] = None
        self.state: Dict[str, Any] = {
            "connected": False,
            "bypass": False,
            "mode": "loopback",
            "inDeviceId": "",
            "outDeviceId": "",
            "strength": "medium",
            "inDb": -90.0,
            "outDb": -90.0,
            "nrDb": 0.0,
            "error": None,
        }

    def get_state(self) -> Dict[str, Any]:
        with self._lock:
            return dict(self.state)

    def _stop_proc(self, proc: Optional[subprocess.Popen]) -> None:
        if proc is None:
            return
        try:
            if proc.poll() is None and proc.stdin:
                proc.stdin.write("STOP\n")
                proc.stdin.flush()
                proc.stdin.close()
        except Exception:
            pass
        try:
            proc.wait(timeout=4)
        except Exception:
            try:
                proc.terminate()
                proc.wait(timeout=2)
            except Exception:
                try:
                    proc.kill()
                except Exception:
                    pass
        for pipe in (proc.stdin, proc.stdout, proc.stderr):
            if pipe is not None:
                try:
                    pipe.close()
                except Exception:
                    pass

    def connect(
        self,
        mode: str = "loopback",
        in_device_id: str = "",
        out_device_id: str = "",
        strength: str = "medium",
    ) -> Dict[str, Any]:
        with self._lock:
            if not LIVE_ENHANCE_BIN.exists():
                raise RuntimeError("Live audio enhancer binary not found.")
            self.disconnect()

            if mode not in ("mic", "loopback"):
                mode = "loopback"
            if strength not in ("light", "medium", "strong"):
                strength = "medium"

            cmd = [str(LIVE_ENHANCE_BIN), "--mode", mode, "--strength", strength]
            if in_device_id:
                cmd += ["--in", in_device_id]
            if out_device_id:
                cmd += ["--out", out_device_id]

            proc = subprocess.Popen(
                cmd,
                stdin=subprocess.PIPE,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.PIPE,
                text=True,
                creationflags=subprocess.CREATE_NO_WINDOW,
            )

            err_msg: Optional[str] = None
            connected = False
            assert proc.stderr is not None
            first_line = proc.stderr.readline().strip()
            if first_line.startswith("{"):
                try:
                    info = json.loads(first_line)
                    if info.get("connected"):
                        connected = True
                    elif info.get("error"):
                        err_msg = str(info["error"])
                except Exception:
                    pass

            if not connected:
                self._stop_proc(proc)
                msg = err_msg or "Could not connect live audio clarity."
                self.state["connected"] = False
                self.state["error"] = msg
                raise RuntimeError(msg)

            self._proc = proc
            self.state.update(
                {
                    "connected": True,
                    "bypass": False,
                    "mode": mode,
                    "inDeviceId": in_device_id,
                    "outDeviceId": out_device_id,
                    "strength": strength,
                    "inDb": -90.0,
                    "outDb": -90.0,
                    "nrDb": 0.0,
                    "error": None,
                }
            )

            def _read_live():
                try:
                    assert proc.stderr is not None
                    for line in proc.stderr:
                        line = line.strip()
                        if not line.startswith("{"):
                            continue
                        try:
                            d = json.loads(line)
                            if "in_db" in d:
                                self.state["inDb"] = float(d.get("in_db", -90.0))
                                self.state["outDb"] = float(d.get("out_db", -90.0))
                                self.state["nrDb"] = float(d.get("nr_db", 0.0))
                        except Exception:
                            pass
                except Exception:
                    pass
                finally:
                    with self._lock:
                        if self._proc is proc:
                            self._proc = None
                            self.state["connected"] = False

            threading.Thread(target=_read_live, daemon=True).start()
            return dict(self.state)

    def set_bypass(self, bypass: bool) -> Dict[str, Any]:
        with self._lock:
            self.state["bypass"] = bool(bypass)
            if self._proc and self._proc.poll() is None and self._proc.stdin:
                try:
                    self._proc.stdin.write("BYPASS 1\n" if bypass else "BYPASS 0\n")
                    self._proc.stdin.flush()
                except Exception:
                    pass
            return dict(self.state)

    def disconnect(self) -> Dict[str, Any]:
        with self._lock:
            proc = self._proc
            self._proc = None
            self.state["connected"] = False
            self.state["bypass"] = False
            self.state["inDb"] = -90.0
            self.state["outDb"] = -90.0
            self.state["nrDb"] = 0.0
        self._stop_proc(proc)
        return dict(self.state)
