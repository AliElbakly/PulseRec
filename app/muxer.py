import shutil
import subprocess
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, List, Optional

from encoders import find_ffmpeg
from enhancer import DEEPFILTER_BIN, audio_enhance_filter, run_deepfilter_wav


def combine_video_segments(tmp_dir: Path, segments: List[Path], ff: str) -> Optional[Path]:
    valid = [p for p in segments if p.exists() and p.stat().st_size > 1024]
    if not valid:
        return None
    if len(valid) == 1:
        return valid[0]
    concat_list = tmp_dir / "concat.txt"
    concat_list.write_text("\n".join(f"file '{p.as_posix()}'" for p in valid), encoding="utf-8")
    merged = tmp_dir / "screen_merged.mkv"
    cmd = [
        ff, "-y", "-hide_banner", "-loglevel", "error",
        "-f", "concat", "-safe", "0", "-i", str(concat_list),
        "-c:v", "copy", str(merged),
    ]
    proc = subprocess.run(cmd, capture_output=True, text=True, creationflags=subprocess.CREATE_NO_WINDOW)
    if proc.returncode != 0:
        raise RuntimeError(f"Segment concat failed: {proc.stderr.strip()}")
    return merged


def mux_recording_outputs(tmp_dir: Path, cfg: Dict[str, Any], segments: List[Path]) -> Path:
    save_dir = Path(cfg["saveDir"])
    ts = cfg.get("timestamp", datetime.now().strftime("%Y-%m-%d_%H-%M-%S"))
    ff = find_ffmpeg()

    video_file = combine_video_segments(tmp_dir, segments, ff)
    sys_file = tmp_dir / "system.wav"
    mic_file = tmp_dir / "mic.wav"

    has_video = video_file is not None
    has_sys = sys_file.exists() and sys_file.stat().st_size > 44
    has_mic = mic_file.exists() and mic_file.stat().st_size > 44
    if not (has_video or has_sys or has_mic):
        raise RuntimeError("No media data was captured.")

    sys_gain = max(0.0, min(2.0, float(cfg.get("systemGain", 100)) / 100.0))
    mic_gain = max(0.0, min(2.0, float(cfg.get("micGain", 100)) / 100.0))
    audio_bitrate = str(cfg.get("audioBitrate", "96k"))
    if audio_bitrate not in ("48k", "64k", "96k", "128k", "192k"):
        audio_bitrate = "96k"

    do_enhance = bool(cfg.get("realtimeEnhance"))
    enh_strength = str(cfg.get("enhanceStrength", "medium"))

    used_deepfilter = False
    if do_enhance and DEEPFILTER_BIN.exists():
        if has_sys:
            df_sys = tmp_dir / "system_df.wav"
            if run_deepfilter_wav(sys_file, df_sys, enh_strength):
                sys_file = df_sys
                used_deepfilter = True
        if has_mic:
            df_mic = tmp_dir / "mic_df.wav"
            if run_deepfilter_wav(mic_file, df_mic, enh_strength):
                mic_file = df_mic
                used_deepfilter = True

    if do_enhance and used_deepfilter:
        a_enh = ",speechnorm=e=6.25:r=0.0001:l=1"
    elif do_enhance:
        a_enh = f",{audio_enhance_filter(enh_strength)}"
    else:
        a_enh = ""

    if not has_video:
        audio_fmt = cfg.get("audioFormat", "m4a").lower()
        if audio_fmt not in ("m4a", "opus", "mp3", "wav"):
            audio_fmt = "m4a"
        out_path = save_dir / f"Audio_{ts}.{audio_fmt}"

        if not do_enhance and has_sys and not has_mic and audio_fmt == "wav" and abs(sys_gain - 1.0) < 0.01:
            shutil.move(str(sys_file), str(out_path))
            return out_path
        if not do_enhance and has_mic and not has_sys and audio_fmt == "wav" and abs(mic_gain - 1.0) < 0.01:
            shutil.move(str(mic_file), str(out_path))
            return out_path

        cmd = [ff, "-y", "-hide_banner", "-loglevel", "error"]
        if has_sys and has_mic:
            cmd += [
                "-i", str(sys_file), "-i", str(mic_file),
                "-filter_complex",
                f"[0:a]volume={sys_gain:.2f}[a0];[1:a]volume={mic_gain:.2f}[a1];[a0][a1]amix=inputs=2:duration=longest:dropout_transition=0:normalize=0{a_enh}[aout]",
                "-map", "[aout]",
            ]
        elif has_sys:
            cmd += ["-i", str(sys_file), "-af", f"volume={sys_gain:.2f}{a_enh}"]
        else:
            cmd += ["-i", str(mic_file), "-af", f"volume={mic_gain:.2f}{a_enh}"]

        if audio_fmt == "opus":
            cmd += ["-c:a", "libopus", "-b:a", audio_bitrate, "-vbr", "on", "-application", "voip" if (has_mic and not has_sys) else "audio"]
        elif audio_fmt == "mp3":
            cmd += ["-c:a", "libmp3lame", "-b:a", audio_bitrate]
        elif audio_fmt == "m4a":
            cmd += ["-c:a", "aac", "-b:a", audio_bitrate, "-movflags", "+faststart"]
        else:
            cmd += ["-c:a", "pcm_s16le"]
        cmd.append(str(out_path))
        proc = subprocess.run(cmd, capture_output=True, text=True, creationflags=subprocess.CREATE_NO_WINDOW)
        if proc.returncode != 0:
            raise RuntimeError(f"Audio finalize failed: {proc.stderr.strip()}")
        return out_path

    vid_fmt = cfg.get("videoFormat", "mp4").lower()
    if vid_fmt not in ("mp4", "mkv"):
        vid_fmt = "mp4"
    out_path = save_dir / f"Recording_{ts}.{vid_fmt}"

    cmd = [ff, "-y", "-hide_banner", "-loglevel", "error", "-i", str(video_file)]
    if has_sys and has_mic:
        cmd += [
            "-i", str(sys_file), "-i", str(mic_file),
            "-filter_complex",
            f"[1:a]volume={sys_gain:.2f}[a1];[2:a]volume={mic_gain:.2f}[a2];[a1][a2]amix=inputs=2:duration=longest:dropout_transition=0:normalize=0{a_enh}[aout]",
            "-map", "0:v:0", "-map", "[aout]", "-c:v", "copy", "-c:a", "aac", "-b:a", audio_bitrate, "-shortest",
        ]
    elif has_sys:
        cmd += [
            "-i", str(sys_file),
            "-filter_complex", f"[1:a]volume={sys_gain:.2f}{a_enh}[aout]",
            "-map", "0:v:0", "-map", "[aout]", "-c:v", "copy", "-c:a", "aac", "-b:a", audio_bitrate, "-shortest",
        ]
    elif has_mic:
        cmd += [
            "-i", str(mic_file),
            "-filter_complex", f"[1:a]volume={mic_gain:.2f}{a_enh}[aout]",
            "-map", "0:v:0", "-map", "[aout]", "-c:v", "copy", "-c:a", "aac", "-b:a", audio_bitrate, "-shortest",
        ]
    else:
        cmd += ["-map", "0:v:0", "-c:v", "copy"]

    if vid_fmt == "mp4":
        cmd += ["-movflags", "+faststart"]
    cmd.append(str(out_path))
    proc = subprocess.run(cmd, capture_output=True, text=True, creationflags=subprocess.CREATE_NO_WINDOW)
    if proc.returncode != 0:
        raise RuntimeError(f"Video mux failed: {proc.stderr.strip()}")
    return out_path
