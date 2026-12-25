# PulseRec — Offline Screen & Audio Recorder

A lightweight, **100% offline** Windows screen and audio recorder built with **Python + native C++ WASAPI + FFmpeg + DeepFilterNet3 / RNNoise AI**, launched from a single **`PulseRec.exe`** desktop application (zero CLI window).

## Key Features
- **Universal PC & GPU Support**: Auto-detects and caches the best encoder on any Windows PC (`h264_nvenc` / `hevc_nvenc`, `h264_amf` / `hevc_amf`, `h264_qsv` / `hevc_qsv`, or universal CPU `libx264` / `libx265`).
- **Full Display & App Window Capture**: Record an entire monitor at native DPI or capture a single application window.
- **Native WASAPI Loopback + Microphone**: Captures desktop audio without needing Stereo Mix, with live dB meters and per-source gain (`0%–200%`).
- **Small File Sizes with High Quality**: Defaults to compact **M4A (96 kbps)** / **Opus (48–64 kbps)** for audio and **HEVC / Balanced** for video, with a built-in Format & File Size Guide in Settings.
- **AI Noise Removal & Clarity Enhancement**:
  - **Recordings & Drag-and-Drop**: Powered by **Rikorose/DeepFilterNet3** (100% offline, runs on any CPU) + FFmpeg video denoising (`hqdn3d`) & sharpening (`unsharp`).
  - **Live Headset Clarity**: Real-time **RNNoise** neural speech enhancement routed directly to your headset without recording, with live **Enhanced / Original (Bypass)** toggle.
- **System Tray & Global Hotkeys**: Native Win32 system tray menu + `Ctrl+Shift+R` (Start/Stop) and `Ctrl+Shift+P` (Pause/Resume).
- **100% Offline & Local-First Security**: Binds strictly to `127.0.0.1`, enforces `Content-Security-Policy: default-src 'self'`, per-session `X-PulseRec-Token` CSRF protection + `Origin` validation, and path-traversal guards.

## Architecture
```text
├── PulseRec.exe           # Compiled GUI launcher (no console window)
├── build.ps1              # Compiles C++ engines & fetches DeepFilterNet3
├── requirements.txt       # Python dependency (aiohttp)
├── app/
│   ├── main.py            # Localhost HTTP API, CSRF/CSP middleware, hotkeys & tray
│   ├── recorder.py        # Recording lifecycle orchestrator
│   ├── devices.py         # Win32 monitors, windows & WASAPI audio enumeration
│   ├── encoders.py        # Parallel/cached GPU & CPU encoder probing
│   ├── muxer.py           # FFmpeg segment concatenation & A/V muxing
│   ├── enhancer.py        # DeepFilterNet3 AI & FFmpeg video/audio clarity
│   ├── live_clarity.py    # Real-time RNNoise headset controller
│   ├── tray.py            # Native Win32 system tray icon & menu
│   ├── native/            # C++ WASAPI capture, RNNoise live enhancer & GUI launcher
│   └── ui/                # Offline HTML/CSS/JS studio interface
└── tests/
    └── test_pulserec.py   # Automated security & smoke test suite
```

## Setup from Source (Windows)
1. Install Python 3.10+, FFmpeg, and MinGW-w64 (`g++` + `windres`).
2. Install Python dependency:
   ```powershell
   pip install -r requirements.txt
   ```
3. Build native binaries & download DeepFilterNet3:
   ```powershell
   .\build.ps1
   ```
4. Launch **`PulseRec.exe`** (or run `python app/main.py`).

## Run Tests
```powershell
python -m unittest discover -s tests -v
```
