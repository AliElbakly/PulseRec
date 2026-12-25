import shutil
import subprocess
import time
from pathlib import Path
from typing import Optional

from encoders import encoder_args, find_ffmpeg

BASE_DIR = Path(__file__).resolve().parent
DEEPFILTER_BIN = BASE_DIR / "native" / "deep-filter.exe"


def video_enhance_filter(strength: str) -> str:
    if strength == "light":
        return "hqdn3d=1.2:1.2:4:4,unsharp=5:5:0.45:5:5:0.0"
    if strength == "strong":
        return "hqdn3d=3.0:3.0:8:8,unsharp=5:5:1.05:5:5:0.0"
    return "hqdn3d=1.8:1.8:6:6,unsharp=5:5:0.75:5:5:0.0"


def audio_enhance_filter(strength: str) -> str:
    if strength == "light":
        return "highpass=f=75,afftdn=nf=-28:nr=8"
    if strength == "strong":
        return "highpass=f=100,afftdn=nf=-22:nr=18,equalizer=f=3200:t=q:w=1.4:g=3.0,acompressor=threshold=-22dB:ratio=3.5:attack=5:release=50"
    return "highpass=f=85,afftdn=nf=-25:nr=12,equalizer=f=3000:t=q:w=1.5:g=2.2,acompressor=threshold=-20dB:ratio=2.5:attack=5:release=50"


def run_deepfilter_wav(wav_in: Path, wav_out: Path, strength: str = "medium") -> bool:
    """Run Rikorose/DeepFilterNet3 neural speech enhancement (100% offline, any CPU)."""
    if not DEEPFILTER_BIN.exists():
        return False
    out_dir = wav_out.parent / f".df_{int(time.time() * 1000)}"
    out_dir.mkdir(parents=True, exist_ok=True)
    try:
        cmd = [str(DEEPFILTER_BIN), "--output-dir", str(out_dir)]
        if strength == "strong":
            cmd.append("--pf")
        elif strength == "light":
            cmd += ["--atten-lim-db", "18"]
        cmd.append(str(wav_in))
        proc = subprocess.run(
            cmd,
            capture_output=True,
            text=True,
            timeout=180,
            creationflags=subprocess.CREATE_NO_WINDOW,
        )
        produced = out_dir / wav_in.name
        if proc.returncode == 0 and produced.exists() and produced.stat().st_size > 44:
            shutil.move(str(produced), str(wav_out))
            return True
    except Exception:
        pass
    finally:
        shutil.rmtree(out_dir, ignore_errors=True)
    return False


def enhance_media_file(
    src: Path,
    out_dir: Path,
    strength: str = "medium",
    codec: str = "libx264",
    quality: str = "balanced",
    audio_bitrate: str = "96k",
) -> Path:
    """Enhance any video or audio file with DeepFilterNet3 AI + video clarity sharpening."""
    if strength not in ("light", "medium", "strong"):
        strength = "medium"

    ext = src.suffix.lower()
    is_audio_only = ext in (".wav", ".mp3", ".m4a", ".opus", ".ogg")
    target_ext = ext if ext in (".mp4", ".mkv", ".wav", ".mp3", ".m4a", ".opus") else (".m4a" if is_audio_only else ".mp4")

    base_stem = src.stem
    out_path = out_dir / (
        f"{base_stem}_enhanced{target_ext}"
        if not base_stem.endswith("_enhanced")
        else f"{base_stem}_{int(time.time())}{target_ext}"
    )

    ff = find_ffmpeg()
    work_dir = out_dir / f".enh_tmp_{int(time.time() * 1000)}"
    work_dir.mkdir(parents=True, exist_ok=True)

    try:
        cleaned_wav: Optional[Path] = None
        has_audio = is_audio_only
        if not is_audio_only:
            try:
                pr = subprocess.run(
                    ["ffprobe", "-v", "error", "-select_streams", "a", "-show_entries", "stream=index", "-of", "csv=p=0", str(src)],
                    capture_output=True,
                    text=True,
                    creationflags=subprocess.CREATE_NO_WINDOW,
                )
                has_audio = bool(pr.stdout.strip())
            except Exception:
                has_audio = False

        if has_audio and DEEPFILTER_BIN.exists():
            raw_wav = work_dir / "raw_48k.wav"
            df_wav = work_dir / "clean_48k.wav"
            ext_proc = subprocess.run(
                [ff, "-y", "-hide_banner", "-loglevel", "error", "-i", str(src), "-vn", "-ar", "48000", "-ac", "2", "-c:a", "pcm_s16le", str(raw_wav)],
                capture_output=True,
                text=True,
                creationflags=subprocess.CREATE_NO_WINDOW,
            )
            if ext_proc.returncode == 0 and raw_wav.exists():
                if run_deepfilter_wav(raw_wav, df_wav, strength):
                    cleaned_wav = df_wav

        if is_audio_only:
            if cleaned_wav is not None:
                cmd = [ff, "-y", "-hide_banner", "-loglevel", "error", "-i", str(cleaned_wav), "-af", "speechnorm=e=6.25:r=0.0001:l=1"]
            else:
                cmd = [ff, "-y", "-hide_banner", "-loglevel", "error", "-i", str(src), "-af", audio_enhance_filter(strength)]
            if target_ext == ".opus":
                cmd += ["-c:a", "libopus", "-b:a", audio_bitrate, "-vbr", "on"]
            elif target_ext == ".mp3":
                cmd += ["-c:a", "libmp3lame", "-b:a", audio_bitrate]
            elif target_ext == ".m4a":
                cmd += ["-c:a", "aac", "-b:a", audio_bitrate, "-movflags", "+faststart"]
            else:
                cmd += ["-c:a", "pcm_s16le"]
            cmd.append(str(out_path))
        else:
            v_filter = video_enhance_filter(strength)
            if cleaned_wav is not None:
                cmd = [
                    ff, "-y", "-hide_banner", "-loglevel", "error",
                    "-i", str(src),
                    "-i", str(cleaned_wav),
                    "-map", "0:v:0",
                    "-map", "1:a:0",
                    "-vf", v_filter,
                    *encoder_args(codec, quality),
                    "-af", "speechnorm=e=6.25:r=0.0001:l=1",
                    "-c:a", "aac", "-b:a", audio_bitrate,
                    "-shortest",
                ]
            else:
                cmd = [
                    ff, "-y", "-hide_banner", "-loglevel", "error",
                    "-i", str(src),
                    "-vf", v_filter,
                    *encoder_args(codec, quality),
                ]
                if has_audio:
                    cmd += ["-af", audio_enhance_filter(strength), "-c:a", "aac", "-b:a", audio_bitrate]
            if target_ext == ".mp4":
                cmd += ["-movflags", "+faststart"]
            cmd.append(str(out_path))

        proc = subprocess.run(cmd, capture_output=True, text=True, creationflags=subprocess.CREATE_NO_WINDOW)
        if proc.returncode != 0:
            raise RuntimeError(f"Enhancement failed: {proc.stderr.strip()}")
        return out_path
    finally:
        shutil.rmtree(work_dir, ignore_errors=True)
