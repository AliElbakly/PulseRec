import shutil
import subprocess
from concurrent.futures import ThreadPoolExecutor
from typing import Any, Dict, List, Optional, Tuple

ENCODER_CANDIDATES: List[Tuple[str, str]] = [
    ("h264_nvenc", "NVIDIA NVENC H.264 (GPU)"),
    ("hevc_nvenc", "NVIDIA NVENC H.265 / HEVC (Smaller Files)"),
    ("h264_amf", "AMD AMF H.264 (GPU)"),
    ("hevc_amf", "AMD AMF H.265 / HEVC (Smaller Files)"),
    ("h264_qsv", "Intel QuickSync H.264 (GPU)"),
    ("hevc_qsv", "Intel QuickSync H.265 / HEVC (Smaller Files)"),
    ("libx264", "CPU x264 H.264 (Universal)"),
    ("libx265", "CPU x265 H.265 / HEVC (Smaller Files)"),
]

_CACHED_ENCODERS: Optional[List[Dict[str, Any]]] = None


def find_ffmpeg() -> str:
    return shutil.which("ffmpeg") or "ffmpeg"


def _probe_one(ff: str, codec: str, label: str) -> Optional[Dict[str, Any]]:
    cmd = [
        ff,
        "-hide_banner",
        "-loglevel",
        "error",
        "-f",
        "lavfi",
        "-i",
        "color=c=black:s=256x256:r=30:d=0.05",
        "-frames:v",
        "1",
        "-c:v",
        codec,
        "-pix_fmt",
        "yuv420p",
        "-f",
        "null",
        "-",
    ]
    try:
        res = subprocess.run(
            cmd,
            capture_output=True,
            text=True,
            timeout=5,
            creationflags=subprocess.CREATE_NO_WINDOW,
        )
        if res.returncode == 0:
            return {"id": codec, "label": label, "hardware": codec not in ("libx264", "libx265")}
    except Exception:
        pass
    return None


def probe_available_encoders(force_refresh: bool = False) -> List[Dict[str, Any]]:
    """Probe H.264 / H.265 encoders in parallel and cache for instant subsequent startups."""
    global _CACHED_ENCODERS
    if _CACHED_ENCODERS is not None and not force_refresh:
        return list(_CACHED_ENCODERS)

    ff = find_ffmpeg()
    with ThreadPoolExecutor(max_workers=len(ENCODER_CANDIDATES)) as pool:
        results = list(pool.map(lambda c: _probe_one(ff, c[0], c[1]), ENCODER_CANDIDATES))

    available = [r for r in results if r is not None]
    if not available:
        available.append({"id": "libx264", "label": "CPU x264 H.264 (Universal)", "hardware": False})
    _CACHED_ENCODERS = available
    return list(available)


def encoder_args(codec: str, quality: str) -> List[str]:
    if codec == "h264_nvenc":
        cq = "22" if quality == "high" else ("27" if quality == "balanced" else "32")
        return ["-c:v", "h264_nvenc", "-preset", "p5", "-rc", "vbr", "-cq", cq, "-pix_fmt", "yuv420p"]
    if codec == "hevc_nvenc":
        cq = "24" if quality == "high" else ("29" if quality == "balanced" else "34")
        return ["-c:v", "hevc_nvenc", "-preset", "p5", "-rc", "vbr", "-cq", cq, "-tag:v", "hvc1", "-pix_fmt", "yuv420p"]
    if codec == "h264_amf":
        qp = "22" if quality == "high" else ("27" if quality == "balanced" else "32")
        return ["-c:v", "h264_amf", "-quality", "balanced", "-rc", "cqp", "-qp_i", qp, "-qp_p", qp, "-pix_fmt", "yuv420p"]
    if codec == "hevc_amf":
        qp = "24" if quality == "high" else ("29" if quality == "balanced" else "34")
        return ["-c:v", "hevc_amf", "-quality", "balanced", "-rc", "cqp", "-qp_i", qp, "-qp_p", qp, "-tag:v", "hvc1", "-pix_fmt", "yuv420p"]
    if codec == "h264_qsv":
        gq = "23" if quality == "high" else ("27" if quality == "balanced" else "32")
        return ["-c:v", "h264_qsv", "-preset", "veryfast", "-global_quality", gq, "-pix_fmt", "yuv420p"]
    if codec == "hevc_qsv":
        gq = "25" if quality == "high" else ("29" if quality == "balanced" else "34")
        return ["-c:v", "hevc_qsv", "-preset", "veryfast", "-global_quality", gq, "-tag:v", "hvc1", "-pix_fmt", "yuv420p"]
    if codec == "libx265":
        crf = "24" if quality == "high" else ("28" if quality == "balanced" else "33")
        return ["-c:v", "libx265", "-preset", "veryfast", "-crf", crf, "-tag:v", "hvc1", "-pix_fmt", "yuv420p"]
    crf = "21" if quality == "high" else ("26" if quality == "balanced" else "31")
    return ["-c:v", "libx264", "-preset", "veryfast", "-crf", crf, "-pix_fmt", "yuv420p"]
