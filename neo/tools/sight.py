"""Tools for seeing: objects in a picture, comparing pictures, controls on a window, documents, charts, video, watching the screen, the camera.

Looking at the screen or the camera is "medium" (you say yes first). Looking at a file you named is "low".
"""

from dataclasses import dataclass
from pathlib import Path
from typing import Callable

from neo.response import Response
from neo.sight import compare as compare_lib
from neo.sight import eyes, ui_elements, understand
from neo.sight.camera import Camera, CameraError
from neo.sight.detect import DetectError, ObjectDetector, summarise
from neo.sight.watch import ScreenWatcher, WatchError
from neo.tools import Tool, ToolError

PICTURES = {".png", ".jpg", ".jpeg", ".bmp", ".gif", ".webp", ".tif", ".tiff"}
VIDEOS = {".mp4", ".mkv", ".mov", ".avi", ".webm"}
MAX_PICTURE_BYTES = 12 * 1024 * 1024


@dataclass
class SightEnv:
    detector: ObjectDetector
    ocr_image: Callable[[Path], str]
    read_document: Callable[[Path], str]
    describe_image: Callable[[Path, str], str] | None = None      # (path, prompt) -> text, from the local vision model
    watcher: ScreenWatcher | None = None
    camera: Camera | None = None
    active_window: Callable[[], object | None] | None = None
    see_bytes: Callable[[bytes, str], str] | None = None          # (picture bytes, question) -> local vision model's answer
    think: Callable[[str, str], str] | None = None                # (system, user) -> local text model; has no tools
    always_allowed: bool = False                                  # camera_always_allowed: the owner chose not to be asked each time


def _picture(path: str) -> Path:
    p = Path(path)
    if p.suffix.lower() not in PICTURES:
        raise ToolError(f"{p.name} is not a picture I can look at")
    if not p.is_file():
        raise ToolError(f"I can't find {p.name}")
    return p


def build_sight_tools(env: SightEnv) -> list[Tool]:
    def detect_objects(path: str) -> Response:
        try:
            found = env.detector.detect_file(_picture(path))
        except DetectError as exc:
            raise ToolError(str(exc)) from exc
        summary = summarise(found)
        lines = [f"{d.label} ({d.confidence * 100:.0f}%)" for d in found[:25]]
        return Response(summary + ("\n" + "\n".join(lines) if lines else ""), f"In {Path(path).name} I see: {summary}.")

    def compare_images(src: str, dst: str) -> Response:
        try:
            difference = compare_lib.compare_files(_picture(src), _picture(dst))
        except ValueError as exc:
            raise ToolError(str(exc)) from exc
        return Response.of(difference.sentence())

    def ui_elements_tool(query: str = "") -> Response:
        window = env.active_window() if env.active_window else None
        if window is None:
            raise ToolError("I can't tell which window is in front")
        try:
            elements = ui_elements.elements_of_window(window.hwnd)
        except Exception as exc:
            raise ToolError(f"that window does not describe its controls to me ({str(exc)[:60]})") from exc
        if query.strip():
            found = ui_elements.find_element(elements, query)
            if not found:
                return Response.of(f"I don't see a control called '{query}' in {window.title[:40]}.")
            e = found[0]
            return Response(f"{e.name} ({e.kind}) is at {e.centre}", f"The {e.name} {e.kind.lower()} is there, near the {'left' if e.centre[0] < 700 else 'right'} of the screen.")
        return Response("\n".join(f"{e.kind}: {e.name}" for e in elements[:40]), ui_elements.describe(elements))

    def understand_document(path: str) -> Response:
        p = Path(path)
        if not p.is_file():
            raise ToolError(f"I can't find {p.name}")
        try:
            text = env.ocr_image(p) if p.suffix.lower() in PICTURES else env.read_document(p)
        except Exception as exc:
            raise ToolError(f"I couldn't read {p.name}: {str(exc)[:80]}") from exc
        from neo.tools.builtin import refuse_if_secret
        refuse_if_secret(p, str(text))
        facts = understand.understand_text(str(text))
        return Response(facts.sentence() + f"\n({facts.words} words)", facts.sentence())

    def read_chart(path: str) -> Response:
        reading = understand.read_chart(_picture(path), env.ocr_image, env.describe_image)
        return Response.of(reading.sentence())

    def watch_screen(seconds: int = 60) -> Response:
        if env.watcher is None:
            raise ToolError("watching the screen is not set up")
        result = env.watcher.wait_for_change(int(seconds))
        return Response.of(result.detail if result.happened else f"Nothing changed on the screen in {int(result.seconds)} seconds." if result.detail != "stopped" else "Stopped watching.")

    def watch_for_text(text: str, seconds: int = 60) -> Response:
        if env.watcher is None:
            raise ToolError("watching the screen is not set up")
        try:
            result = env.watcher.wait_for_text(text, int(seconds))
        except WatchError as exc:
            raise ToolError(str(exc)) from exc
        return Response.of(result.detail if result.happened else f"'{text}' did not appear in {int(result.seconds)} seconds." if result.detail != "stopped" else "Stopped watching.")

    def summarise_video(path: str) -> Response:
        p = Path(path)
        if p.suffix.lower() not in VIDEOS or not p.is_file():
            raise ToolError(f"{p.name} is not a video I can open")
        try:
            summary = understand.summarise_video(p, env.detector, 8, None)
        except (DetectError, ValueError) as exc:
            raise ToolError(str(exc)) from exc
        return Response.of(summary.sentence())

    def camera_look() -> Response:
        if env.camera is None:
            raise ToolError("the camera is not set up")
        try:
            frame = env.camera.snapshot("a look")
        except CameraError as exc:
            raise ToolError(str(exc)) from exc
        try:
            found = env.detector.detect(frame)
        except DetectError as exc:
            raise ToolError(str(exc)) from exc
        return Response.of(f"The camera shows: {summarise(found)}. I did not keep the picture.")

    def _objects(detect: Callable[[], list]) -> str:
        """Object-detector grounding for the vision model, only when the detector is already on disk (never a surprise download)."""
        try:
            return summarise(detect()) if env.detector.model_path.exists() else ""
        except Exception:
            return ""

    def _purposeful_look(data: bytes, lens_name: str, objects: str, source: str) -> Response:
        if env.see_bytes is None:
            raise ToolError("seeing needs the local vision model, which is not running")
        try:
            lens = eyes.lens_for(lens_name)
        except ValueError as exc:
            raise ToolError(str(exc)) from exc
        try:
            sight = eyes.look(data, lens, env.see_bytes, env.think, env.ocr_image if lens.reads_text else None, objects)
        except Exception as exc:
            raise ToolError(f"I couldn't make sense of the picture ({str(exc)[:80]})") from exc
        if not sight.observation:
            raise ToolError("the vision model could not describe the picture")
        return Response(sight.display(source), sight.speech())

    def camera_assist(lens: str = "general") -> Response:
        if env.camera is None:
            raise ToolError("the camera is not set up")
        try:
            eyes.lens_for(lens)
            frame = env.camera.snapshot(f"a look ({lens})")
            data = eyes.encode_jpeg(frame)
        except (CameraError, ValueError) as exc:
            raise ToolError(str(exc)) from exc
        objects = _objects(lambda: env.detector.detect(frame))
        del frame
        return _purposeful_look(data, lens, objects, "camera")

    def image_assist(path: str, lens: str = "general") -> Response:
        picture = _picture(path)
        if picture.suffix.lower() not in {".png", ".jpg", ".jpeg"}:
            raise ToolError("for ideas from a picture, use a PNG or JPEG file")
        if picture.stat().st_size > MAX_PICTURE_BYTES:
            raise ToolError(f"{picture.name} is too large to look at")
        return _purposeful_look(picture.read_bytes(), lens, _objects(lambda: env.detector.detect_file(picture)), picture.name)

    def _camera_question(args: dict) -> str:
        purpose = {"cook": "to see your ingredients", "fix": "to look at what needs fixing", "read": "to read what you hold up",
                   "learn": "to explain what you show me", "organise": "to look at the space", "receipt": "to read the receipt",
                   "plant": "to look at the plant", "setup": "to look at your desk setup"}.get(str(args.get("lens", "")).lower(), "to see what you show me")
        return f"Turn on the camera for one picture {purpose}? I will not keep it."

    camera_risk = "low" if env.always_allowed else "medium"
    return [
        Tool("detect_objects", "List the objects visible in a picture file.", {"path": "picture file"}, "low", detect_objects, path_kind="file"),
        Tool("compare_images", "Compare two picture files and say what changed.", {"src": "first picture", "dst": "second picture"}, "low", compare_images),
        Tool("ui_elements", "List the buttons and boxes in the window in front, or find one.", {"query": "optional: the control to find"}, "low", ui_elements_tool),
        Tool("understand_document", "Say what kind of document a file is and its key facts.", {"path": "document or picture file"}, "low", understand_document, path_kind="file"),
        Tool("read_chart", "Read a chart picture: its words and a description.", {"path": "chart picture"}, "low", read_chart, path_kind="file"),
        Tool("watch_screen", "Watch the screen and say when it changes.", {"seconds": "how long, at most ten minutes"}, "medium", watch_screen,
             ask=lambda a: f"Watch your screen for up to {a.get('seconds', 60)} seconds, and tell you when it changes?"),
        Tool("watch_for_text", "Watch the screen and say when some text appears.", {"text": "the text", "seconds": "how long"}, "medium", watch_for_text,
             ask=lambda a: f"Watch your screen for '{a['text']}' for up to {a.get('seconds', 60)} seconds?"),
        Tool("summarise_video", "Say what is in a video file.", {"path": "video file"}, "low", summarise_video, path_kind="file"),
        Tool("camera_look", "Take one picture with the camera and say what objects are in it.", {}, camera_risk, camera_look,
             ask=lambda a: "Turn on the camera for one picture? I will not keep it."),
        Tool("camera_assist", "Take one camera picture and suggest what to do, with a purpose: general, cook, fix, read, learn, organise, "
             "receipt, plant or setup.", {"lens": "purpose"}, camera_risk, camera_assist, ask=_camera_question),
        Tool("image_assist", "Look at a picture file with a purpose and suggest what to do.", {"path": "picture file", "lens": "purpose"},
             "low", image_assist, path_kind="file"),
    ]
