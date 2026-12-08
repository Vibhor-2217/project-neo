"""Central settings for NEO.

Everything NEO is allowed to touch is defined here, in one place, so you can
review the security boundary at a glance.
"""

import json
import os
from dataclasses import dataclass, field
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent
HOME = Path.home()

# Test runs and the voice harness must never write into your real data/ or audit log (D10, approved 28 Nov). They set these
# environment variables to a throw-away folder; when neither is set, NEO uses data/ and the logs/audit/ folder. They are
# environment variables, not settings.json entries, so nothing NEO says or saves can move them. With only NEO_DATA_DIR set, the
# audit log goes inside that folder too, so a test run cannot reach the real log by forgetting the second variable.
DATA_DIR_ENV, AUDIT_LOG_ENV = "NEO_DATA_DIR", "NEO_AUDIT_LOG"


def default_data_dir() -> Path:
    value = os.environ.get(DATA_DIR_ENV, "").strip()
    return Path(value).expanduser() if value else PROJECT_ROOT / "data"


ENCRYPT_ENV = "NEO_ENCRYPT_MEMORY"


def default_encrypt_memory() -> bool:
    """Memory is encrypted at rest unless NEO_ENCRYPT_MEMORY says off (the test suite does, so it never touches the real key)."""
    return os.environ.get(ENCRYPT_ENV, "1").strip().lower() not in ("0", "off", "false", "no")


def default_audit_log() -> Path:
    value = os.environ.get(AUDIT_LOG_ENV, "").strip()
    if value:
        return Path(value).expanduser()
    data = os.environ.get(DATA_DIR_ENV, "").strip()
    # No variable: the real log, a folder of day files (logs/audit/YYYY/MM/YYYY-MM-DD.jsonl; the old logs/audit.jsonl is still read).
    return Path(data).expanduser() / "logs" / "audit.jsonl" if data else PROJECT_ROOT / "logs" / "audit"


def path_overrides() -> dict[str, str]:
    """Which of the two environment variables are set right now (for the audit log at start-up)."""
    return {name: os.environ[name] for name in (DATA_DIR_ENV, AUDIT_LOG_ENV) if os.environ.get(name, "").strip()}

# Folders where NEO may CHANGE files (copy, move, rename, delete, organise), and only when you ask and say yes.
DEFAULT_ALLOWED_ROOTS = [HOME / "Desktop", HOME / "Documents", HOME / "Downloads"]


def _fixed_drives() -> list[Path]:
    """Every fixed (internal) drive: C:\\, D:\\ ... Removable, network and CD drives are left out."""
    if os.name != "nt":
        return [Path("/")]
    import ctypes
    import string
    drives = []
    mask = ctypes.windll.kernel32.GetLogicalDrives()
    for index, letter in enumerate(string.ascii_uppercase):
        if mask & (1 << index) and ctypes.windll.kernel32.GetDriveTypeW(f"{letter}:\\") == 3:     # DRIVE_FIXED
            drives.append(Path(f"{letter}:\\"))
    return drives or [Path(HOME.anchor)]


# Where NEO may READ (list, read, open to view, search): the whole laptop (owner's decision, 28 Nov 2026), except SECRET_PATHS.
DEFAULT_READ_ROOTS = _fixed_drives()
_LOCAL = Path(os.environ.get("LOCALAPPDATA", HOME / "AppData" / "Local"))
_ROAMING = Path(os.environ.get("APPDATA", HOME / "AppData" / "Roaming"))
_WINDOWS = Path(os.environ.get("SystemRoot", r"C:\Windows"))
# Never read, even though the rest of the laptop is readable: keys, saved passwords and cookies, Windows credentials and registry.
SECRET_PATHS = [
    HOME / ".ssh", HOME / ".gnupg", HOME / ".aws", HOME / ".azure", HOME / ".kube", HOME / ".docker", HOME / ".git-credentials",
    _LOCAL / "Google" / "Chrome" / "User Data", _LOCAL / "Microsoft" / "Edge" / "User Data", _LOCAL / "BraveSoftware",
    _ROAMING / "Opera Software", _ROAMING / "Mozilla" / "Firefox" / "Profiles", _LOCAL / "Vivaldi" / "User Data",
    _ROAMING / "Microsoft" / "Credentials", _LOCAL / "Microsoft" / "Credentials", _ROAMING / "Microsoft" / "Protect",
    _LOCAL / "Microsoft" / "Vault", _ROAMING / "Microsoft" / "Vault", _WINDOWS / "System32" / "config",
    HOME / "NTUSER.DAT", Path(HOME.anchor) / "pagefile.sys", Path(HOME.anchor) / "hiberfil.sys", Path(HOME.anchor) / "swapfile.sys",
]
# File kinds that hold keys or password databases, wherever they are.
SECRET_SUFFIXES = frozenset({".kdbx", ".kdb", ".pfx", ".p12", ".pem", ".key", ".ppk", ".jks", ".keystore", ".ovpn"})
SECRET_NAMES = frozenset({"id_rsa", "id_ed25519", "id_ecdsa", "id_dsa", ".env", ".netrc", ".npmrc", ".pypirc", "credentials"})

# Friendly names the user can say -> real folders.
PATH_ALIASES = {
    "home": HOME,
    "desktop": HOME / "Desktop",
    "documents": HOME / "Documents",
    "downloads": HOME / "Downloads",
    "my desktop": HOME / "Desktop",
    "my documents": HOME / "Documents",
    "my downloads": HOME / "Downloads",
    # places NEO may read (owner's decision, 28 Nov 2026): "list the c drive", "what's in program files"
    "my user folder": HOME, "user folder": HOME, "pictures": HOME / "Pictures", "my pictures": HOME / "Pictures",
    "music": HOME / "Music", "my music": HOME / "Music", "videos": HOME / "Videos", "my videos": HOME / "Videos",
    "program files": Path(os.environ.get("ProgramFiles", r"C:\Program Files")),
    "program files x86": Path(os.environ.get("ProgramFiles(x86)", r"C:\Program Files (x86)")),
    "windows folder": _WINDOWS, "the windows folder": _WINDOWS, "windows": _WINDOWS,
    **{alias: drive for drive in DEFAULT_READ_ROOTS for alias in (f"{drive.drive[0].lower()} drive", f"{drive.drive.lower()}",
                                                                   f"local disk {drive.drive[0].lower()}", f"drive {drive.drive[0].lower()}")},
}

# Apps NEO may launch. Only these names are allowed; anything else is refused.
DEFAULT_APPS = {
    "notepad": "notepad.exe",
    "calc": "calc.exe",
    "calculator": "calc.exe",
    "paint": "mspaint.exe",
    "explorer": "explorer.exe",
}

# Websites NEO may open by name ("open youtube"). Edit this list to add your own.
DEFAULT_SITES = {
    "youtube": "https://www.youtube.com",
    "gmail": "https://mail.google.com",
    "google": "https://www.google.com",
    "github": "https://github.com",
    "linkedin": "https://www.linkedin.com",
    "naukri": "https://www.naukri.com",
    "indeed": "https://www.indeed.com",
    "glassdoor": "https://www.glassdoor.com",
    "stackoverflow": "https://stackoverflow.com",
    "chatgpt": "https://chatgpt.com",
    "claude": "https://claude.ai",
    "maps": "https://maps.google.com",
    "whatsapp": "https://web.whatsapp.com",
    "drive": "https://drive.google.com",
    "calendar": "https://calendar.google.com",
    "netflix": "https://www.netflix.com",
    "spotify": "https://open.spotify.com",
}

# File types NEO may open with their default app. Programs and scripts (.exe, .bat,
# .ps1, .lnk...) and macro-capable legacy Office files are deliberately NOT here.
OPENABLE_EXTENSIONS = frozenset({
    ".pdf", ".docx", ".xlsx", ".pptx", ".txt", ".md", ".csv", ".json", ".log", ".rtf",
    ".png", ".jpg", ".jpeg", ".gif", ".bmp", ".webp", ".mp3", ".wav", ".flac", ".m4a", ".mp4", ".mkv", ".mov",
})
# File types NEO can read as plain text.
READABLE_EXTENSIONS = frozenset({".txt", ".md", ".csv", ".json", ".jsonl", ".log", ".py", ".ini", ".cfg", ".yaml", ".yml", ".rtf", "",
                                 ".docx", ".pdf"})

HIDDEN_NAMES = frozenset({"desktop.ini", "thumbs.db"})

# Web services NEO may ask (read-only). EMPTY until you add one, and no voice command can change it. Each entry:
# a name you will say -> {"base": "https://api.example.com", "secret": "name of the key in the Windows Credential Manager (optional)",
#                         "header": "Authorization", "prefix": "Bearer "}
API_ENDPOINTS: dict[str, dict] = {}

# Programs NEO may drive with the keyboard and mouse. EMPTY until you add one, and no voice command can change it. Each entry:
# a name you will say -> (the program's file name, and optionally text that must be in its window title).
# Example:  "notepad": ("notepad.exe", ""),
UI_AUTOMATION_APPS: dict[str, tuple[str, str]] = {}

# The security boundary. data/settings.json holds personal preferences (voice, microphone, how to address
# you), so it may NOT change what NEO is allowed to touch, or where the record of what it did is kept.
# Those can only be changed by editing this file.
SECURITY_FIELDS = frozenset({
    "allowed_roots", "path_aliases", "apps", "sites", "openable_extensions", "readable_extensions",
    "hidden_names", "audit_log", "data_dir", "ui_apps", "apis", "read_roots", "secret_paths",
})


@dataclass
class Settings:
    allowed_roots: list[Path] = field(default_factory=lambda: list(DEFAULT_ALLOWED_ROOTS))   # where files may be CHANGED
    read_roots: list[Path] = field(default_factory=lambda: list(DEFAULT_READ_ROOTS))         # where files may be READ
    secret_paths: list[Path] = field(default_factory=lambda: list(SECRET_PATHS))             # never read
    path_aliases: dict[str, Path] = field(default_factory=lambda: dict(PATH_ALIASES))
    apps: dict[str, str] = field(default_factory=lambda: dict(DEFAULT_APPS))
    sites: dict[str, str] = field(default_factory=lambda: dict(DEFAULT_SITES))
    openable_extensions: frozenset = OPENABLE_EXTENSIONS
    readable_extensions: frozenset = READABLE_EXTENSIONS
    hidden_names: frozenset = HIDDEN_NAMES
    ui_apps: dict = field(default_factory=lambda: dict(UI_AUTOMATION_APPS))   # apps NEO may drive with keys and mouse (see above)
    apis: dict = field(default_factory=lambda: dict(API_ENDPOINTS))           # web services NEO may ask (see above)
    browser_visible: bool = False                 # show the browser window while NEO uses it (sign-ins always need this)
    web_watch_minutes: int = 0                    # check watched pages every this many minutes while NEO runs (0 = only when asked)
    data_dir: Path = field(default_factory=default_data_dir)        # notes and timers live here (data/, or NEO_DATA_DIR)
    audit_log: Path = field(default_factory=default_audit_log)      # logs/audit/ (one file per day), or NEO_AUDIT_LOG
    owner_name: str | None = None                 # if set, NEO says "I was built by <name>"
    address_as: str | None = None                 # how NEO addresses you by default: "sir", "boss", a name
    ha_url: str = ""                              # your Home Assistant address, e.g. http://homeassistant.local:8123 (read-only; token 'ha_token' in the Credential Manager)
    mqtt_host: str = ""                           # an MQTT broker to listen to (read-only)
    mqtt_port: int = 1883
    robot_enabled: bool = False                   # robot motion stays off until you set this; the only backend here is a simulator
    hud_approvals: bool = False                 # True: yes/no questions appear as buttons on the dashboard while it is open (see TESTING.md, phase 11)
    encrypt_memory: bool = field(default_factory=lambda: default_encrypt_memory())   # on by default (29 Nov); NEO_ENCRYPT_MEMORY=0 or "encrypt_memory": false turns it off
    integrity_paths: list = field(default_factory=list)   # extra files or folders to watch for tampering (NEO's own code and settings are always watched)
    backup_paths: list = field(default_factory=list)      # folders where your backups land, so NEO can say how fresh they are
    ics_path: str = ""                          # a calendar file you export from Google/Outlook (read-only)
    mail_host: str = ""                           # e.g. imap.gmail.com: reading only; the app password lives in the Credential Manager
    mail_user: str = ""
    google_calendar: bool = False                 # read-only Google Calendar once you have signed in (see TESTING.md)
    owner_email_name: str = ""                    # the name drafts are signed with (falls back to owner_name)
    resume_path: str | None = None              # your resume, if the automatic search picks the wrong file

    # Limits
    max_read_bytes: int = 200_000
    max_list_entries: int = 200
    max_display_items: int = 40                   # numbered items shown on screen
    max_display_chars: int = 3000                 # characters of a file shown on screen

    # Brain (local LLM through Ollama)
    # 127.0.0.1, not "localhost": on Windows "localhost" tries IPv6 first and every request
    # waited about 2 seconds for it to fail. The model itself answers in under a second.
    ollama_url: str = "http://127.0.0.1:11434"
    ollama_model: str = "llama3.2:3b"
    ollama_timeout_s: float = 60.0
    llm_keep_alive: str = "30m"                   # keep the model loaded: a cold start costs ~12 s
    llm_num_ctx: int = 2048                       # smaller = fits fully on a 4 GB GPU = faster
    llm_num_predict: int = 90                     # cap on reply length
    vision_model: str = "moondream"               # the local model that looks at the screen and pictures

    # Speech to text
    # large-v3-turbo (multilingual, so stt_languages ("en", "hi") also works) since 30 Nov. On the accented-English benchmark
    # (tools/stt_bench: Indian, British, American, African and other L2 speakers, real and synthetic) it got more short commands
    # exactly right than distil-large-v3 and heard "Hey NEO" far more often, at the same median latency and ~1.2 GB of GPU memory
    # (int8_float16). Its confidence numbers run ~0.1 lower than distil's; correct commands still stayed above stt_min_confidence.
    # "distil-large-v3" (English only) is the fallback if GPU memory is short.
    whisper_model: str = "large-v3-turbo"         # tiny | base | small | medium | distil-large-v3 | large-v3-turbo
    whisper_device: str = "cuda"                  # "cuda" for your GPU, "cpu" if it fails
    whisper_compute_type: str = "int8_float16"    # fits next to the chat model in 4 GB of GPU memory
    stt_language: str | None = "en"               # None = auto-detect the language
    stt_task: str = "transcribe"                  # "translate" = understand any language, output English
    stt_min_confidence: float = 0.45              # below this, NEO says "I didn't catch that" instead of guessing
    stt_noise_confidence: float = 0.30            # below this it is room noise, not speech: NEO stays silent

    # Microphone and turn-taking
    mic_threshold: float | None = None            # None = measure the room at startup
    mic_device: int | str | None = None           # None = Windows default; or a name like "Microphone Array, MME"
    mic_pause_ms: int = 900                       # quiet time before NEO checks if you are finished
    mic_silence_ms: int = 2000                    # quiet time after which NEO always stops listening
    mic_max_seconds: float = 20.0

    # Assistant behaviour
    wake_words: tuple = ("neo", "nio", "neil", "nayo", "niyo", "leo")
    conversation_window_s: float = 20.0           # after NEO answers, you can reply without the wake word
    voice_confirm: bool = True                    # say "yes" to confirm, as well as typing y
    earcons: bool = True                          # short beeps: listening / done / problem
    camera_enabled: bool = False                  # the camera is OFF unless you turn it on here; each use also needs your yes
    camera_always_allowed: bool = False           # owner's choice: no yes/no before each picture (enrolling a face still asks)
    camera_watch_on_start: bool = False           # start continuous watching when NEO starts (the camera light stays on)
    camera_watch_interval_s: float = 2.0          # one look every this many seconds while watching
    sighting_retention_days: float = 7.0          # where things were seen is forgotten after this
    presence_retention_hours: float = 24.0        # when enrolled people were seen is forgotten after this
    camera_preview_seconds: float = 120.0         # the last picture stays on the dashboard (memory only) this long
    clipboard_history: bool = False              # remember the last things you copied (in memory only; never saved to disk)
    barge_in: bool = True                        # talk over NEO to interrupt it (works best with a headset)
    tts_rate: int = 6                             # voice speed on the Windows scale: -10 (slow) to 10 (fast); 6 is Kokoro x1.24
    # NEO's knowledge module (neo/knowledge): fresh facts from trusted sites (Wikipedia, major news, Yahoo Finance) for questions about
    # the world, and a background refresh every 3 hours while online. Only the words of a question leave the laptop; see neo/knowledge/safe_web.py
    internet_knowledge: bool = True
    # When a chat question needs current facts ("who won the match today") and nothing fresh enough is stored, look it up once
    # through the same trusted sources before answering. Off by default: it adds a network wait to that answer (CS329A lesson 7).
    chat_live_lookup: bool = False
    tts_voice_hint: str | None = None             # part of a voice name, e.g. "Zira" or "Hazel"
    tts_output_hint: str | None = None            # part of a SAPI output name, e.g. "Speakers" (reaches only what SAPI lists)
    tts_output_device: str | None = None          # an exact output, e.g. "1 - BenQ EW2790U (AMD High Defi, MME". Saved by the audio check
    audio_checked: bool = False                   # True once `python -m neo.audio_check` has found a speaker you can hear
    show_timings: bool = True                     # print where each second went
    tts_engine: str = "kokoro"                    # "kokoro" (natural voice, V1.2, CPU), "sapi" (David, Zira, Hazel) or "onecore"
                                                  # (also Heera and Ravi, Indian English). Kokoro falls back to sapi if it fails.
    kokoro_voice: str = "bm_george"               # e.g. bm_george, bm_lewis, bm_daniel (British men), am_michael, af_heart, bf_emma
    wake_model: bool = True                       # also wake on the sound of "Hey NEO" (V1.2, models/openwakeword/hey_neo.npz)
    speaking_style: str | None = None             # force "normal", "night", "brief" or "calm"; None = chosen by time and mood
    stt_languages: tuple = ("en",)                # add "hi" to understand Hindi and Hinglish too (then stt_language must be None)
    noise_suppression: str = "off"                # "off", "auto" or "on". Measured: it raises the signal-to-noise ratio by 8 to 10 dB
                                                  # but did not make Whisper more accurate, so it is off for recognition
    voice_profiles: bool = False                  # recognise who is speaking (needs `python -m neo.voice_enroll` first)
    voice_auth: bool = False                      # the highest-risk actions also need the owner's voice and passphrase
    learn_pronunciation: bool = True              # remember your corrections ("no, I said ..."); one is applied only after you say yes when NEO asks (D6)
    # Real calls answered on the laptop (neo/live_call.py, "Hey NEO, take this call")
    phone_name: str = ""                          # part of the phone's Bluetooth name, if more than one phone is paired ("" = the connected one)
    call_room_tone_db: float | None = -58.0       # a barely audible background on the line between NEO's sentences, so the network does
                                                  # not fill the silence with hissing comfort noise; None sends digital silence
    call_max_seconds: float = 240.0               # NEO wraps up a call politely after this long

    @classmethod
    def load(cls, path: Path | None = None) -> "Settings":
        """Settings with your personal choices applied.

        `data/settings.json` holds what `python -m neo.audio_check` saved (which speaker and
        voice work, which microphone) and anything you add by hand, such as
        {"owner_name": "Asha", "whisper_model": "medium"}. Unknown names are ignored.
        """
        settings = cls()
        path = Path(path) if path else settings.data_dir / "settings.json"
        try:
            overrides = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return settings
        if not isinstance(overrides, dict):
            return settings
        for name, value in overrides.items():
            if name in cls.__dataclass_fields__ and name not in SECURITY_FIELDS:
                if isinstance(getattr(settings, name), Path):
                    value = Path(value)
                setattr(settings, name, tuple(value) if isinstance(value, list) else value)
        return settings

    def save_overrides(self, **changes) -> Path:
        """Remember personal choices in data/settings.json (merged with what is already there)."""
        path = self.data_dir / "settings.json"
        try:
            current = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            current = {}
        current.update(changes)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(current, indent=2), encoding="utf-8")
        return path
