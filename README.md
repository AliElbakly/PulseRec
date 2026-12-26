# PulseRec

A local Windows screen and audio recorder that runs completely offline. Built with Python, small C++ WASAPI helpers, and FFmpeg — no account, no cloud uploads, and no background telemetry.

![PulseRec Recorder](docs/screenshots/recorder.png)

## What it does

- **Screen & window recording** — Record a full monitor at native resolution or pick a single app window. Auto-detects hardware encoders (`NVENC`, `AMF`, `QSV`) and falls back to `x264`/`x265` on CPU.
- **System audio & microphone** — Uses a small C++ WASAPI loopback binary (`wasapi_capture.exe`) so you can record desktop sound directly from your speakers or headset without enabling Stereo Mix.
- **Smaller files by default** — Saves audio-only clips as `M4A` (96 kbps) or `Opus` (48–64 kbps) instead of giant uncompressed WAV files, and supports `H.265 / HEVC` for video.
- **Noise cleanup on recordings** — Drop any noisy video or audio file into the Recordings tab (or click **Enhance** on a clip) to run [DeepFilterNet3](https://github.com/Rikorose/DeepFilterNet) plus FFmpeg video denoising and sharpening.
- **Live headset clarity** — A separate tab powered by [RNNoise](https://github.com/werman/noise-suppression-for-voice) that cleans noisy audio in real time and sends it straight to your headset without recording, with an A/B toggle to compare against the original sound.
- **Tray icon & shortcuts** — Minimizes to the Windows system tray. `Ctrl + Shift + R` starts/stops recording, `Ctrl + Shift + P` pauses/resumes.

## Recordings & File Cleanup

Pick any folder on disk, play clips inside the app, jump straight to the file in Windows Explorer, or drag and drop an existing noisy file to clean it up.

![PulseRec Recordings](docs/screenshots/recordings.png)

## Live Headset Clarity

Clean noisy lectures, calls, or videos live in your headset without saving anything to disk.

![PulseRec Live Clarity](docs/screenshots/live-clarity.png)

## Folder layout

```text
├── PulseRec.exe           # GUI launcher (built by build.ps1, no console window)
├── build.ps1              # Compiles C++ binaries and fetches deep-filter.exe
├── requirements.txt       # Python dependency (aiohttp)
├── docs/screenshots/      # App screenshots
├── app/
│   ├── main.py            # Localhost server (127.0.0.1), CSRF/CSP checks, hotkeys, tray
│   ├── recorder.py        # Recording session manager
│   ├── devices.py         # Monitor, window, and WASAPI audio enumeration
│   ├── encoders.py        # Parallel GPU/CPU encoder detection
│   ├── muxer.py           # FFmpeg segment concat and A/V muxing
│   ├── enhancer.py        # DeepFilterNet3 + FFmpeg video/audio cleanup
│   ├── live_clarity.py    # Live RNNoise headset controller
│   ├── tray.py            # Native Win32 tray icon
│   ├── native/            # C++ source (WASAPI capture, live enhancer, GUI launcher)
│   └── ui/                # Local HTML/CSS/JS interface
└── tests/
    └── test_pulserec.py   # Security and smoke tests
```

## Running from source (Windows)

You need Python 3.10+, FFmpeg on `PATH`, and MinGW-w64 (`g++` + `windres`).

```powershell
pip install -r requirements.txt
.\build.ps1
```

Then double-click `PulseRec.exe` (or run `python app/main.py`).

## Tests

```powershell
python -m unittest discover -s tests -v
```
