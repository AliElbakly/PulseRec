import json
import shutil
import subprocess
import threading
import time
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, List, Optional

from devices import NATIVE_BIN, list_audio_devices, list_monitors, list_windows
from encoders import encoder_args, find_ffmpeg, probe_available_encoders
from enhancer import enhance_media_file, video_enhance_filter
from live_clarity import LiveClarityController
from muxer import mux_recording_outputs
from overlay import RecordingOverlay

BASE_DIR = Path(__file__).resolve().parent
PROJECT_ROOT = BASE_DIR.parent
SETTINGS_FILE = BASE_DIR / "settings.json"
DEFAULT_SAVE_DIR = PROJECT_ROOT / "Recordings"

MEDIA_EXTENSIONS = {".mp4", ".mkv", ".webm", ".wav", ".mp3", ".m4a", ".opus", ".ogg", ".mov", ".avi"}


class RecorderManager:
    def __init__(self) -> None:
        self._lock = threading.RLock()
        self.settings = self._load_settings()
        Path(self.settings["saveDir"]).mkdir(parents=True, exist_ok=True)

        self.available_encoders: List[Dict[str, Any]] = probe_available_encoders()
        self.live_clarity = LiveClarityController()
        self.overlay = RecordingOverlay()
        self._auto_stop_timer: Optional[threading.Timer] = None

        self.state: str = "idle"  # idle | recording | paused | finalizing
        self.error: Optional[str] = None
        self.last_recording: Optional[Dict[str, Any]] = None

        self._start_time: float = 0.0
        self._paused_accum: float = 0.0
        self._pause_started: float = 0.0
        self._tmp_dir: Optional[Path] = None
        self._session_cfg: Dict[str, Any] = {}
        self._video_segments: List[Path] = []
        self._active_encoder_id: str = self._resolve_encoder_id()

        self._ffmpeg_proc: Optional[subprocess.Popen] = None
        self._sys_proc: Optional[subprocess.Popen] = None
        self._mic_proc: Optional[subprocess.Popen] = None

        self.meters: Dict[str, Dict[str, Any]] = {
            "system": {"rms": 0.0, "db": -90.0, "sr": 48000, "ch": 2},
            "mic": {"rms": 0.0, "db": -90.0, "sr": 48000, "ch": 1},
        }
        self._idle_sys_meter: Optional[subprocess.Popen] = None
        self._idle_mic_meter: Optional[subprocess.Popen] = None

        self._start_idle_meters()

    def _default_settings(self) -> Dict[str, Any]:
        return {
            "saveDir": str(DEFAULT_SAVE_DIR),
            "recordScreen": True,
            "captureMode": "display",  # display | window | area
            "windowTitle": "",
            "areaRect": {"x": 100, "y": 100, "width": 1280, "height": 720},
            "recordSystemAudio": True,
            "recordMic": False,
            "monitorId": 0,
            "systemDeviceId": "",
            "micDeviceId": "",
            "systemGain": 100,
            "micGain": 100,
            "encoder": "auto",
            "fps": 30,
            "resolution": "native",  # native | 1080 | 720 | 540
            "videoFormat": "mp4",
            "audioFormat": "m4a",
            "audioBitrate": "96k",
            "realtimeEnhance": False,
            "enhanceStrength": "medium",
            "drawMouse": True,
            "highlightClick": False,
            "highlightCursor": False,
            "showKeys": False,
            "countdownSec": 3,
            "autoStopSec": 0,
            "quality": "balanced",
            "theme": "dark",
        }

    def _load_settings(self) -> Dict[str, Any]:
        cfg = self._default_settings()
        if SETTINGS_FILE.exists():
            try:
                saved = json.loads(SETTINGS_FILE.read_text(encoding="utf-8"))
                if isinstance(saved, dict):
                    cfg.update(saved)
            except Exception:
                pass
        return cfg

    def _save_settings(self) -> None:
        try:
            SETTINGS_FILE.write_text(json.dumps(self.settings, indent=2), encoding="utf-8")
        except Exception:
            pass

    def _resolve_encoder_id(self) -> str:
        preferred = self.settings.get("encoder", "auto")
        avail_ids = [e["id"] for e in self.available_encoders]
        if preferred != "auto" and preferred in avail_ids:
            return preferred
        return avail_ids[0] if avail_ids else "libx264"

    def _encoder_label(self, codec_id: str) -> str:
        for e in self.available_encoders:
            if e["id"] == codec_id:
                return e["label"]
        return "CPU x264 H.264 (Universal)"

    def update_settings(self, patch: Dict[str, Any]) -> Dict[str, Any]:
        with self._lock:
            allowed = set(self._default_settings().keys())
            audio_changed = False
            for k, v in patch.items():
                if k not in allowed:
                    continue
                if k == "saveDir" and isinstance(v, str) and v.strip():
                    p = Path(v.strip()).expanduser()
                    p.mkdir(parents=True, exist_ok=True)
                    self.settings[k] = str(p)
                elif k in ("systemGain", "micGain"):
                    self.settings[k] = max(0, min(200, int(v)))
                elif k == "resolution":
                    if str(v) in ("native", "1080", "720", "540"):
                        self.settings[k] = str(v)
                elif k == "countdownSec":
                    self.settings[k] = max(0, min(30, int(v)))
                elif k == "autoStopSec":
                    self.settings[k] = max(0, min(86400, int(v)))
                elif k == "areaRect" and isinstance(v, dict):
                    w = max(64, int(v.get("width", 1280)))
                    h = max(64, int(v.get("height", 720)))
                    self.settings[k] = {
                        "x": int(v.get("x", 0)),
                        "y": int(v.get("y", 0)),
                        "width": w - (w % 2),
                        "height": h - (h % 2),
                    }
                else:
                    if k in ("recordSystemAudio", "recordMic", "systemDeviceId", "micDeviceId"):
                        if self.settings.get(k) != v:
                            audio_changed = True
                    self.settings[k] = v
            self._active_encoder_id = self._resolve_encoder_id()
            self._save_settings()
            if audio_changed and self.state == "idle":
                self._restart_idle_meters()
            return dict(self.settings)

    def _spawn_meter_reader(self, proc: subprocess.Popen, key: str) -> None:
        def _reader():
            try:
                assert proc.stderr is not None
                for line in proc.stderr:
                    line = line.strip()
                    if not line.startswith("{"):
                        continue
                    try:
                        data = json.loads(line)
                        if "rms" in data:
                            self.meters[key] = {
                                "rms": float(data.get("rms", 0.0)),
                                "db": float(data.get("db", -90.0)),
                                "sr": int(data.get("sr", 48000)),
                                "ch": int(data.get("ch", 2)),
                            }
                    except Exception:
                        pass
            except Exception:
                pass

        threading.Thread(target=_reader, daemon=True).start()

    def _send_stdin_cmd(self, proc: Optional[subprocess.Popen], cmd: str) -> None:
        if proc is None or proc.poll() is not None or not proc.stdin:
            return
        try:
            proc.stdin.write(cmd)
            proc.stdin.flush()
        except Exception:
            pass

    def _stop_proc(self, proc: Optional[subprocess.Popen], stop_cmd: str = "STOP\n") -> None:
        if proc is None:
            return
        try:
            if proc.poll() is None and proc.stdin:
                proc.stdin.write(stop_cmd)
                proc.stdin.flush()
                proc.stdin.close()
        except Exception:
            pass
        try:
            proc.wait(timeout=5)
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

    def _stop_idle_meters(self) -> None:
        self._stop_proc(self._idle_sys_meter, "STOP\n")
        self._idle_sys_meter = None
        self._stop_proc(self._idle_mic_meter, "STOP\n")
        self._idle_mic_meter = None

    def _start_idle_meters(self) -> None:
        if not NATIVE_BIN.exists():
            return
        if self.settings.get("recordSystemAudio"):
            cmd = [str(NATIVE_BIN), "--record", "--mode", "loopback", "--meter"]
            if self.settings.get("systemDeviceId"):
                cmd += ["--device", self.settings["systemDeviceId"]]
            try:
                self._idle_sys_meter = subprocess.Popen(
                    cmd,
                    stdin=subprocess.PIPE,
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.PIPE,
                    text=True,
                    creationflags=subprocess.CREATE_NO_WINDOW,
                )
                self._spawn_meter_reader(self._idle_sys_meter, "system")
            except Exception:
                self._idle_sys_meter = None
        else:
            self.meters["system"] = {"rms": 0.0, "db": -90.0, "sr": 48000, "ch": 2}

        if self.settings.get("recordMic"):
            cmd = [str(NATIVE_BIN), "--record", "--mode", "mic", "--meter"]
            if self.settings.get("micDeviceId"):
                cmd += ["--device", self.settings["micDeviceId"]]
            try:
                self._idle_mic_meter = subprocess.Popen(
                    cmd,
                    stdin=subprocess.PIPE,
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.PIPE,
                    text=True,
                    creationflags=subprocess.CREATE_NO_WINDOW,
                )
                self._spawn_meter_reader(self._idle_mic_meter, "mic")
            except Exception:
                self._idle_mic_meter = None
        else:
            self.meters["mic"] = {"rms": 0.0, "db": -90.0, "sr": 48000, "ch": 1}

    def _restart_idle_meters(self) -> None:
        self._stop_idle_meters()
        self._start_idle_meters()

    def _current_temp_bytes(self) -> int:
        if not self._tmp_dir or not self._tmp_dir.exists():
            return 0
        total = 0
        try:
            for p in self._tmp_dir.iterdir():
                if p.is_file():
                    total += p.stat().st_size
        except Exception:
            pass
        return total

    def get_status(self) -> Dict[str, Any]:
        with self._lock:
            elapsed = 0.0
            if self.state == "recording":
                elapsed = max(0.0, time.monotonic() - self._start_time - self._paused_accum)
            elif self.state in ("paused", "finalizing"):
                elapsed = max(0.0, self._pause_started - self._start_time - self._paused_accum)

            auto_stop_sec = int(self._session_cfg.get("autoStopSec", 0)) if self.state != "idle" else int(self.settings.get("autoStopSec", 0))
            auto_rem = max(0.0, auto_stop_sec - elapsed) if (auto_stop_sec > 0 and self.state in ("recording", "paused")) else 0.0

            free_bytes = 0
            try:
                sd = Path(self.settings["saveDir"])
                free_bytes = shutil.disk_usage(str(sd if sd.exists() else sd.parent)).free
            except Exception:
                pass

            return {
                "state": self.state,
                "elapsed": round(elapsed, 2),
                "autoStopRemaining": round(auto_rem, 1),
                "bytes": self._current_temp_bytes() if self.state != "idle" else 0,
                "diskFreeBytes": free_bytes,
                "meters": self.meters,
                "error": self.error,
                "lastRecording": self.last_recording,
                "activeEncoder": self._active_encoder_id,
                "activeEncoderLabel": self._encoder_label(self._active_encoder_id),
                "availableEncoders": self.available_encoders,
                "liveClarity": self.live_clarity.get_state(),
                "offline": True,
                "settings": dict(self.settings),
            }

    def _spawn_video_segment(self, tmp_dir: Path, cfg: Dict[str, Any], seg_index: int) -> subprocess.Popen:
        fps = max(10, min(60, int(cfg.get("fps", 30))))
        quality = cfg.get("quality", "balanced")
        draw_mouse = "1" if cfg.get("drawMouse", True) else "0"
        codec = cfg.get("resolvedEncoder", self._resolve_encoder_id())
        capture_mode = cfg.get("captureMode", "display")
        win_title = str(cfg.get("windowTitle", "")).strip()

        seg_path = tmp_dir / f"screen_{seg_index:03d}.mkv"
        self._video_segments.append(seg_path)

        ff_cmd = [
            find_ffmpeg(),
            "-y",
            "-hide_banner",
            "-loglevel",
            "error",
            "-f",
            "gdigrab",
            "-framerate",
            str(fps),
            "-draw_mouse",
            draw_mouse,
        ]

        vf_parts: List[str] = []
        if capture_mode == "window" and win_title:
            ff_cmd += ["-i", f"title={win_title}"]
            vf_parts.append("scale=trunc(iw/2)*2:trunc(ih/2)*2")
        elif capture_mode == "area":
            rect = cfg.get("areaRect") or {}
            w = max(64, int(rect.get("width", 1280)))
            h = max(64, int(rect.get("height", 720)))
            w -= w % 2
            h -= h % 2
            ff_cmd += [
                "-offset_x", str(int(rect.get("x", 0))),
                "-offset_y", str(int(rect.get("y", 0))),
                "-video_size", f"{w}x{h}",
                "-i", "desktop",
            ]
        else:
            monitors = list_monitors()
            mon_id = int(cfg.get("monitorId", 0))
            mon = monitors[mon_id] if 0 <= mon_id < len(monitors) else monitors[0]
            w = mon["width"] - (mon["width"] % 2)
            h = mon["height"] - (mon["height"] % 2)
            ff_cmd += [
                "-offset_x", str(mon["x"]),
                "-offset_y", str(mon["y"]),
                "-video_size", f"{w}x{h}",
                "-i", "desktop",
            ]

        res_opt = str(cfg.get("resolution", "native"))
        if res_opt in ("1080", "720", "540"):
            vf_parts.append(f"scale=-2:{res_opt}")

        if cfg.get("realtimeEnhance"):
            vf_parts.append(video_enhance_filter(str(cfg.get("enhanceStrength", "medium"))))
        if vf_parts:
            ff_cmd += ["-vf", ",".join(vf_parts)]

        ff_cmd += [*encoder_args(codec, quality), str(seg_path)]
        return subprocess.Popen(
            ff_cmd,
            stdin=subprocess.PIPE,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.PIPE,
            text=True,
            creationflags=subprocess.CREATE_NO_WINDOW,
        )

    def start_recording(self) -> Dict[str, Any]:
        with self._lock:
            if self.state != "idle":
                raise RuntimeError("Recording is already active.")

            cfg = dict(self.settings)
            rec_screen = bool(cfg.get("recordScreen"))
            rec_sys = bool(cfg.get("recordSystemAudio"))
            rec_mic = bool(cfg.get("recordMic"))

            if not (rec_screen or rec_sys or rec_mic):
                raise RuntimeError("Enable at least one source (Display, System Audio, or Microphone).")

            save_dir = Path(cfg["saveDir"])
            save_dir.mkdir(parents=True, exist_ok=True)
            self._stop_idle_meters()

            ts = datetime.now().strftime("%Y-%m-%d_%H-%M-%S")
            tmp_dir = save_dir / f".rec_tmp_{ts}"
            tmp_dir.mkdir(parents=True, exist_ok=True)

            self._tmp_dir = tmp_dir
            self._video_segments = []
            self._active_encoder_id = self._resolve_encoder_id()
            cfg["timestamp"] = ts
            cfg["resolvedEncoder"] = self._active_encoder_id
            self._session_cfg = cfg
            self.error = None

            try:
                if rec_sys:
                    sys_wav = tmp_dir / "system.wav"
                    cmd = [str(NATIVE_BIN), "--record", "--mode", "loopback", "--out", str(sys_wav), "--meter"]
                    if cfg.get("systemDeviceId"):
                        cmd += ["--device", cfg["systemDeviceId"]]
                    self._sys_proc = subprocess.Popen(
                        cmd, stdin=subprocess.PIPE, stdout=subprocess.DEVNULL,
                        stderr=subprocess.PIPE, text=True, creationflags=subprocess.CREATE_NO_WINDOW,
                    )
                    self._spawn_meter_reader(self._sys_proc, "system")

                if rec_mic:
                    mic_wav = tmp_dir / "mic.wav"
                    cmd = [str(NATIVE_BIN), "--record", "--mode", "mic", "--out", str(mic_wav), "--meter"]
                    if cfg.get("micDeviceId"):
                        cmd += ["--device", cfg["micDeviceId"]]
                    self._mic_proc = subprocess.Popen(
                        cmd, stdin=subprocess.PIPE, stdout=subprocess.DEVNULL,
                        stderr=subprocess.PIPE, text=True, creationflags=subprocess.CREATE_NO_WINDOW,
                    )
                    self._spawn_meter_reader(self._mic_proc, "mic")

                if rec_screen:
                    self._ffmpeg_proc = self._spawn_video_segment(tmp_dir, cfg, 1)

                self._start_time = time.monotonic()
                self._paused_accum = 0.0
                self._pause_started = 0.0
                self.state = "recording"

                if rec_screen:
                    self.overlay.start(
                        bool(cfg.get("highlightCursor")),
                        bool(cfg.get("highlightClick")),
                        bool(cfg.get("showKeys")),
                    )

                auto_sec = int(cfg.get("autoStopSec", 0))
                self._cancel_auto_stop()
                if auto_sec > 0:
                    self._auto_stop_timer = threading.Timer(auto_sec, self._auto_stop_fire)
                    self._auto_stop_timer.daemon = True
                    self._auto_stop_timer.start()
            except Exception as exc:
                self._cleanup_failed_start()
                self.error = str(exc)
                self.state = "idle"
                self._start_idle_meters()
                raise

            return self.get_status()

    def pause_recording(self) -> Dict[str, Any]:
        with self._lock:
            if self.state != "recording":
                raise RuntimeError("Recording is not currently running.")
            self.state = "paused"
            self._pause_started = time.monotonic()
            self._send_stdin_cmd(self._sys_proc, "PAUSE\n")
            self._send_stdin_cmd(self._mic_proc, "PAUSE\n")
            ff_proc = self._ffmpeg_proc
            self._ffmpeg_proc = None

        self._stop_proc(ff_proc, "q\n")
        return self.get_status()

    def resume_recording(self) -> Dict[str, Any]:
        with self._lock:
            if self.state != "paused":
                raise RuntimeError("Recording is not paused.")
            if self._pause_started > 0:
                self._paused_accum += max(0.0, time.monotonic() - self._pause_started)
            self._pause_started = 0.0
            self._send_stdin_cmd(self._sys_proc, "RESUME\n")
            self._send_stdin_cmd(self._mic_proc, "RESUME\n")
            if self._session_cfg.get("recordScreen") and self._tmp_dir:
                next_idx = len(self._video_segments) + 1
                self._ffmpeg_proc = self._spawn_video_segment(self._tmp_dir, self._session_cfg, next_idx)
            self.state = "recording"
            return self.get_status()

    def toggle_pause(self) -> Dict[str, Any]:
        if self.state == "recording":
            return self.pause_recording()
        if self.state == "paused":
            return self.resume_recording()
        raise RuntimeError("No active recording to pause or resume.")

    def _cancel_auto_stop(self) -> None:
        if self._auto_stop_timer is not None:
            try:
                self._auto_stop_timer.cancel()
            except Exception:
                pass
            self._auto_stop_timer = None

    def _auto_stop_fire(self) -> None:
        try:
            if self.state in ("recording", "paused"):
                self.stop_recording()
        except Exception:
            pass

    def _cleanup_failed_start(self) -> None:
        self._cancel_auto_stop()
        self.overlay.stop()
        self._stop_proc(self._ffmpeg_proc, "q\n")
        self._stop_proc(self._sys_proc, "STOP\n")
        self._stop_proc(self._mic_proc, "STOP\n")
        self._ffmpeg_proc = None
        self._sys_proc = None
        self._mic_proc = None
        if self._tmp_dir and self._tmp_dir.exists():
            shutil.rmtree(self._tmp_dir, ignore_errors=True)
        self._tmp_dir = None

    def stop_recording(self) -> Dict[str, Any]:
        with self._lock:
            if self.state not in ("recording", "paused"):
                raise RuntimeError("No active recording to stop.")
            if self.state == "recording":
                self._pause_started = time.monotonic()
            self.state = "finalizing"
            self._cancel_auto_stop()
            self.overlay.stop()

            ff_proc = self._ffmpeg_proc
            sys_proc = self._sys_proc
            mic_proc = self._mic_proc
            self._ffmpeg_proc = None
            self._sys_proc = None
            self._mic_proc = None
            tmp_dir = self._tmp_dir
            cfg = dict(self._session_cfg)
            segments = list(self._video_segments)

        self._stop_proc(ff_proc, "q\n")
        self._stop_proc(sys_proc, "STOP\n")
        self._stop_proc(mic_proc, "STOP\n")

        final_file: Optional[Path] = None
        err_msg: Optional[str] = None
        try:
            if tmp_dir and tmp_dir.exists():
                final_file = mux_recording_outputs(tmp_dir, cfg, segments)
        except Exception as exc:
            err_msg = str(exc)
        finally:
            if tmp_dir and tmp_dir.exists():
                shutil.rmtree(tmp_dir, ignore_errors=True)

        with self._lock:
            self._tmp_dir = None
            self._video_segments = []
            self.state = "idle"
            self.error = err_msg
            if final_file and final_file.exists():
                self.last_recording = self._file_meta(final_file)
            self._start_idle_meters()
            return self.get_status()

    def _file_meta(self, p: Path) -> Dict[str, Any]:
        st = p.stat()
        ext = p.suffix.lower().lstrip(".")
        kind = "audio" if ext in ("wav", "mp3", "m4a", "opus", "ogg") else "video"
        return {
            "name": p.name,
            "path": str(p),
            "size": st.st_size,
            "modified": st.st_mtime,
            "ext": ext,
            "kind": kind,
        }

    def list_recordings(self) -> List[Dict[str, Any]]:
        save_dir = Path(self.settings["saveDir"])
        if not save_dir.exists():
            return []
        items = [
            self._file_meta(p)
            for p in save_dir.iterdir()
            if p.is_file() and p.suffix.lower() in MEDIA_EXTENSIONS
        ]
        items.sort(key=lambda x: x["modified"], reverse=True)
        return items

    def resolve_recording_path(self, filename: str) -> Path:
        save_dir = Path(self.settings["saveDir"]).resolve()
        candidate = (save_dir / Path(filename).name).resolve()
        if candidate.parent != save_dir or not candidate.exists():
            raise FileNotFoundError("Recording not found.")
        return candidate

    def delete_recording(self, filename: str) -> None:
        self.resolve_recording_path(filename).unlink()

    def enhance_recording(self, filename: str, strength: Optional[str] = None) -> Dict[str, Any]:
        src = self.resolve_recording_path(filename)
        out = enhance_media_file(
            src=src,
            out_dir=src.parent,
            strength=strength or str(self.settings.get("enhanceStrength", "medium")),
            codec=self._resolve_encoder_id(),
            quality=str(self.settings.get("quality", "balanced")),
            audio_bitrate=str(self.settings.get("audioBitrate", "96k")),
        )
        return self._file_meta(out)

    def enhance_uploaded_file(self, src_path: Path, strength: Optional[str] = None) -> Dict[str, Any]:
        save_dir = Path(self.settings["saveDir"])
        save_dir.mkdir(parents=True, exist_ok=True)
        out = enhance_media_file(
            src=src_path,
            out_dir=save_dir,
            strength=strength or str(self.settings.get("enhanceStrength", "medium")),
            codec=self._resolve_encoder_id(),
            quality=str(self.settings.get("quality", "balanced")),
            audio_bitrate=str(self.settings.get("audioBitrate", "96k")),
        )
        return self._file_meta(out)

    # Delegate Live Clarity calls
    def connect_live_clarity(self, mode: str = "loopback", in_device_id: str = "", out_device_id: str = "", strength: str = "medium") -> Dict[str, Any]:
        return self.live_clarity.connect(mode, in_device_id, out_device_id, strength)

    def set_live_bypass(self, bypass: bool) -> Dict[str, Any]:
        return self.live_clarity.set_bypass(bypass)

    def disconnect_live_clarity(self) -> Dict[str, Any]:
        return self.live_clarity.disconnect()

    def shutdown(self) -> None:
        self._cancel_auto_stop()
        self.overlay.stop()
        self.live_clarity.disconnect()
        if self.state in ("recording", "paused"):
            try:
                self.stop_recording()
            except Exception:
                pass
        self._stop_idle_meters()
