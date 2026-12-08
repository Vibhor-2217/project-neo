"""Wire the camera, its privacy boundary and registered sight tools without opening a device."""

from pathlib import Path

from neo.core.vault import FileCipher
from neo.documents import read_document
from neo.ocr import ocr_image, ocr_screen
from neo.sight.camera import Camera
from neo.sight.camera_watch import CameraWatch, Preview, redact
from neo.sight.detect import ObjectDetector
from neo.sight.faces import FaceEngine
from neo.sight.visual_memory import PeopleRegistry, Sightings
from neo.sight.watch import ScreenWatcher, capture_screen_array
from neo.tools.camera_tools import CameraEnv, build_camera_tools
from neo.tools.sight import SightEnv, build_sight_tools
from neo.vision import ask_vision_bytes, ask_vision_model
from neo.winos.windows import active_window


def register_sight(tools, settings, secrets, audit, registry, indicators, llm) -> CameraEnv:
    detector = ObjectDetector(settings.data_dir / "models")
    cipher = FileCipher.from_secrets(secrets, encrypt_on_write=True)
    faces = FaceEngine(Path(__file__).resolve().parents[2] / "models" / "faces")
    people = PeopleRegistry(settings.data_dir / "faces.enc", cipher)
    sightings = Sightings(settings.data_dir / "sightings.enc", cipher, object_days=settings.sighting_retention_days,
                          people_hours=settings.presence_retention_hours)
    preview = Preview(settings.camera_preview_seconds)

    def indicate(on):
        indicators.update(camera=on)

    watch = CameraWatch(detector if detector.model_path.exists() else None, faces, people, sightings,
                        indicator=indicate, audit=audit, interval=settings.camera_watch_interval_s)
    registry.add_hook("camera-watch", watch.stop)

    def show_taken(frame, purpose):
        preview.clear()
        shown, _, hidden = redact(frame, faces, people)
        preview.put(shown, str(purpose), f"{hidden} face{'s' if hidden != 1 else ''} blurred." if hidden else "")

    camera = Camera(settings.camera_enabled, indicator=indicate, audit=audit,
                    live=watch.snapshot_frame, on_frame=show_taken)
    see = (lambda data, prompt: ask_vision_bytes(data, prompt, settings.ollama_url, settings.vision_model)) if llm else None
    sight = SightEnv(detector, ocr_image, lambda p: str(read_document(p, settings.max_read_bytes)),
                     (lambda p, prompt: ask_vision_model(Path(p), prompt, settings.ollama_url, settings.vision_model)) if llm else None,
                     ScreenWatcher(capture_screen_array, ocr_screen, registry=registry), camera, active_window, see,
                     (lambda system, user: llm.complete(system, user, max_tokens=240)) if llm else None,
                     settings.camera_always_allowed)
    env = CameraEnv(camera, watch, people, sightings, preview, faces, see, always_allowed=settings.camera_always_allowed)
    for tool in (*build_sight_tools(sight), *build_camera_tools(env)):
        tools.register(tool)
    return env
