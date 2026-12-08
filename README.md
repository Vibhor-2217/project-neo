# NEO

A local voice and desktop assistant for Windows. Speech recognition, the chat model and your data stay on your computer. Some
features (weather, web search, mail, calendar) use the network when you ask for them.

NEO asks before it changes things, and records what it does in `logs/audit.jsonl`.

## Requirements

- Windows 10 or 11
- Python 3.11 or newer (developed on 3.13)
- [Ollama](https://ollama.com) for the local chat model
- A microphone and speakers for voice mode
- An NVIDIA GPU is recommended for speech recognition (CPU works, more slowly)

## Setup

Run these in PowerShell.

### 1. Get the code

```powershell
git clone https://github.com/Vibhor-2217/project-neo.git
```

```powershell
cd project-neo
```

### 2. Install the Python packages

```powershell
python -m venv .venv
```

```powershell
.\.venv\Scripts\Activate.ps1
```

```powershell
pip install -r requirements.txt
```

Optional, for browser automation:

```powershell
python -m playwright install chromium
```

### 3. Get the chat models

```powershell
ollama pull llama3.2:3b
```

Optional, so NEO can describe the screen and pictures:

```powershell
ollama pull moondream
```

### 4. Add the voice model files (not included in this repository)

| Folder | Files | Where from |
|---|---|---|
| `models/kokoro/` | `kokoro-v1.0.int8.onnx`, `voices-v1.0.bin` | [kokoro-onnx releases](https://github.com/thewh1teagle/kokoro-onnx/releases) |
| `models/openwakeword/` | `melspectrogram.onnx`, `embedding_model.onnx` | [openWakeWord releases](https://github.com/dscripka/openWakeWord/releases) |
| `models/faces/` (only for the camera features) | `face_detection_yunet_2023mar.onnx`, `face_recognition_sface_2021dec.onnx` | [OpenCV Zoo](https://github.com/opencv/opencv_zoo) |

Without the Kokoro files NEO uses a Windows voice. The speech recognition model downloads by itself on first use.

Then build the "Hey NEO" detector:

```powershell
python -m neo.voice.wake_train
```

### 5. Check and personalise

```powershell
python -m neo.doctor
```

```powershell
python -m neo.onboard
```

## Run

Typed commands:

```powershell
python -m neo.cli
```

Voice. Find your microphone and speakers once:

```powershell
python -m neo.audio_check
```

Then say "Hey NEO, ...":

```powershell
python -m neo.voice_cli --hud
```

`--hud` also serves a dashboard on this computer only (port 8765). Use `--ptt` for push-to-talk.

System tray (voice and dashboard):

```powershell
python -m neo.tray
```

## Settings

Preferences live in `data/settings.json`, created on your computer and never committed. For example, without an NVIDIA GPU:

```json
{
  "whisper_device": "cpu",
  "whisper_compute_type": "int8",
  "whisper_model": "small"
}
```

All settings and what NEO is allowed to touch are defined in `neo/config.py`. By default it may read most of the computer (secret
locations are excluded) and may change files only in Desktop, Documents and Downloads. Review these before you use it.

## Email and calendar (optional, read-only)

```powershell
python -m neo.setup_accounts
```

App passwords and calendar links are stored in the Windows Credential Manager, not in files.

## Phone app (optional, experimental)

`android/` holds a small offline Android app (Android 12 or newer, arm64). Building it needs a JDK and the Android SDK (platform 35,
build-tools 36.0.0).

```powershell
cd android
```

```powershell
.\prepare-model.ps1
```

```powershell
.\gradlew.bat :app:assembleDebug
```

To let the phone use the laptop's NEO on a trusted private Wi-Fi network, run this on the laptop from the project folder and follow
what it prints. Do not forward the port to the internet.

```powershell
python -m neo.mobile_chat
```

`neo-pocket.html` is a single offline page for drafting a task on a phone.

## License

The code in this repository is released under the [MIT License](LICENSE).

Packages and model files you install separately keep their own licenses. In particular, the natural voice (`kokoro-onnx`) depends on
`phonemizer`, which is GPL-3.0, so a packaged app that bundles it must follow the GPL's terms. Check the license of each model file
before you redistribute it.
