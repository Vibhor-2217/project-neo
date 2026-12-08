"""Voice tools for the full-time camera (neo/sight/camera_watch.py): watch, pause, "where did I leave my phone", "who is here",
remembering a person's face only with their agreement, forgetting, and a privacy report. See docs/CAMERA_PRIVACY_DESIGN.md.
"""

from __future__ import annotations

import re
import time
from dataclasses import dataclass
from typing import Callable

from neo.response import Response
from neo.sight.camera import Camera, CameraError
from neo.sight.camera_watch import CameraWatch, Preview
from neo.sight.detect import COCO
from neo.sight.visual_memory import PeopleRegistry, Sightings, StoreLocked
from neo.tools import Tool, ToolError

ALIASES = {"phone": "cell phone", "mobile": "cell phone", "mobile phone": "cell phone", "smartphone": "cell phone", "cellphone": "cell phone",
           "remote control": "remote", "tv remote": "remote", "mug": "cup", "coffee cup": "cup", "water bottle": "bottle",
           "bag": "backpack", "school bag": "backpack", "purse": "handbag", "computer": "laptop", "notebook": "book", "tv": "tv",
           "television": "tv", "specs": None, "glasses": None, "keys": None, "key": None, "wallet": None, "earphones": None, "charger": None}
ENROL_SAMPLES = 5


def object_label(thing: str) -> str | None:
    """The detector's label for what the owner named, or None when the detector does not know such things."""
    name = re.sub(r"^(?:my|the|a|an|our)\s+", "", " ".join(str(thing).lower().split()))
    for candidate in (name, name[:-1] if name.endswith("s") else name):
        if candidate in ALIASES:
            return ALIASES[candidate]
        if candidate in COCO:
            return candidate
    return None


def _ago(seconds: float) -> str:
    seconds = max(0, int(seconds))
    if seconds < 90:
        return "just now"
    if seconds < 5400:
        return f"{round(seconds / 60)} minutes ago"
    if seconds < 172800:
        return f"about {round(seconds / 3600)} hours ago"
    return f"{round(seconds / 86400)} days ago"


@dataclass
class CameraEnv:
    camera: Camera
    watch: CameraWatch
    people: PeopleRegistry
    sightings: Sightings
    preview: Preview
    faces: object = None
    see_bytes: Callable[[bytes, str], str] | None = None
    now: Callable[[], float] = time.time
    always_allowed: bool = False
    erase_journal: Callable[[], int] | None = None


def build_camera_tools(env: CameraEnv) -> list[Tool]:
    def _need_camera() -> None:
        if not env.camera.enabled:
            raise ToolError("the camera is turned off in my settings (camera_enabled)")

    def camera_watch(action: str = "status", minutes: int = 30) -> Response:
        act = str(action or "status").lower()
        if act == "status":
            return Response.of(env.watch.status())
        if act == "stop":
            stopped = env.watch.stop()
            return Response.of("Stopped watching. The camera is closed." if stopped else "I wasn't watching.")
        if act == "pause":
            if not env.watch.running:
                return Response.of("I wasn't watching.")
            env.watch.pause(max(1, int(minutes)) * 60)
            return Response.of(f"Paused. The camera is closed for {int(minutes)} minutes; say resume watching to start sooner.")
        if act == "resume":
            env.watch.resume()
            return Response.of("Watching again." if env.watch.running else "I wasn't watching. Say start watching.")
        if act in ("start", "on"):
            raise ToolError("say: start watching")       # starting goes through camera_watch_start, which asks unless always allowed
        return Response.of(env.watch.status())

    def camera_watch_start() -> Response:
        _need_camera()
        env.watch.start()
        return Response("Watching now. The camera light stays on while I watch. I keep no video: only where everyday things were last "
                        "seen (7 days) and when people who agreed were here (24 hours). Say stop watching, or pause the camera, any time.",
                        "Watching now. The camera light stays on. I keep no video. Say stop watching any time.")

    def where_is(thing: str) -> Response:
        label = object_label(thing)
        name = str(thing).strip()
        if label is None:
            frame = env.watch.latest_frame() if env.watch.running else None
            if frame is None or env.see_bytes is None:
                raise ToolError(f"I only remember everyday things my detector knows (phone, cup, bottle, book, laptop, bag, remote...). "
                                f"For {name}, start watching and ask again while it is in view, or say: look with the camera for {name}")
            from neo.sight.eyes import clean, encode_jpeg
            answer = clean(env.see_bytes(encode_jpeg(frame), f"Is there a {name} visible in this picture? Answer yes or no, then where."), 200)
            return Response.of(f"Looking now (I don't remember {name} from earlier): {answer}")
        try:
            seen = env.sightings.last(label)
        except StoreLocked as exc:
            raise ToolError(str(exc)) from exc
        if seen is None:
            tip = "" if env.watch.running else " I'm not watching at the moment; say start watching."
            return Response.of(f"I haven't seen your {label} in the last 7 days.{tip}")
        return Response.of(f"I last saw your {label} {_ago(env.now() - seen['at'])}, {seen['where']}.")

    def who_is_here() -> Response:
        if not env.watch.running:
            return Response.of("I'm not watching, so I can't tell. Say start watching.")
        names, stranger = env.watch.who_is_here()
        parts = [", ".join(names) if names else ""] + (["someone I don't know"] if stranger else [])
        parts = [p for p in parts if p]
        return Response.of(("I think I can see " + " and ".join(parts) + ".") if parts else "I can't see anyone right now.")

    def enrol_person(name: str) -> Response:
        _need_camera()
        if env.faces is None or not env.faces.available():
            raise ToolError("the face models are not installed (models/faces)")
        templates = []
        for attempt in range(ENROL_SAMPLES * 3):
            if len(templates) >= ENROL_SAMPLES:
                break
            try:
                frame = env.camera.snapshot("remember a face")
            except CameraError as exc:
                raise ToolError(str(exc)) from exc
            faces = env.faces.detect(frame)
            if len(faces) == 1:
                templates.append(env.faces.embed(frame, faces[0]))
            elif len(faces) > 1:
                raise ToolError("I can see more than one face. Only the person being remembered should be in view")
            del frame
            time.sleep(0.4)
        if len(templates) < 3:
            raise ToolError("I couldn't see one clear face. Face the camera in good light and try again")
        try:
            count = env.people.enrol(name, templates, "owner said 'I confirm' with the person present")
        except (ValueError, StoreLocked) as exc:
            raise ToolError(str(exc)) from exc
        return Response.of(f"I'll recognise {name.strip()} now ({count} samples, kept encrypted as numbers, not photos). "
                           f"Say forget {name.strip()} to delete them.")

    def forget_person(name: str) -> Response:
        try:
            gone = env.people.forget(name)
        except StoreLocked as exc:
            raise ToolError(str(exc)) from exc
        return Response.of(f"Deleted {name.strip()}'s face data." if gone else f"I don't have face data for {name.strip()}.")

    def list_people() -> Response:
        try:
            names = env.people.names()
        except StoreLocked as exc:
            raise ToolError(str(exc)) from exc
        return Response.of(("I recognise: " + ", ".join(names) + ".") if names else "I don't recognise anyone's face. Nobody is enrolled.")

    def camera_forget_all() -> Response:
        env.watch.clear_presence()
        env.sightings.erase()
        env.preview.clear()
        if env.erase_journal is not None:
            env.erase_journal()
        return Response.of("Erased everything the camera remembered about where things were and who was here. Enrolled faces are "
                           "kept; say forget and a name to delete one.")

    def camera_privacy_report() -> Response:
        try:
            counts, names = env.sightings.summary(), env.people.names()
        except StoreLocked as exc:
            counts, names = {"objects": "locked", "people": "locked"}, [str(exc)]
        lines = [
            f"Camera: {'enabled' if env.camera.enabled else 'off'}; asks before each picture: {'no (always allowed)' if env.always_allowed else 'yes'}.",
            env.watch.status(),
            f"Remembered things: {counts['objects']} (kept 7 days). People sightings: {counts['people']} (kept 24 hours).",
            f"Enrolled faces: {', '.join(names) if names else 'none'} (encrypted numbers, never photos).",
            "Never kept: video, photos, faces of anyone not enrolled. Everything runs on this laptop.",
            "Last picture on the dashboard: " + ("yes, for up to 2 minutes" if env.preview.get() else "none now"),
        ]
        return Response("\n".join(lines), " ".join(lines[:3]))

    def camera_show() -> Response:
        item = env.preview.get()
        if item is None:
            return Response.of("I haven't taken a picture in the last two minutes. Pictures show on the dashboard for two minutes.")
        return Response.of(f"The last picture ({item['source']}, {int(item['age_s'])} seconds ago) is on the dashboard under Camera."
                           + (f" {item['note']}" if item["note"] else ""))

    look_risk = "low" if env.always_allowed else "medium"
    return [
        Tool("camera_watch", "Stop, pause, resume or check continuous camera watching.",
             {"action": "stop, pause, resume or status", "minutes": "for pause"}, "low", camera_watch),
        Tool("camera_watch_start", "Start watching continuously with the camera.", {}, look_risk, camera_watch_start,
             ask=lambda a: "Start watching with the camera? The light stays on while I watch; I keep no video."),
        Tool("where_is", "Say where the camera last saw an everyday object (phone, cup, bottle, book, bag...).", {"thing": "the object"},
             "low", where_is),
        Tool("who_is_here", "Say who the camera can see (enrolled people by name, others as someone unknown).", {}, "low", who_is_here),
        Tool("enrol_person", "Remember a person's face so NEO can recognise them (they must agree and be in view).", {"name": "their name"},
             "high", enrol_person,
             ask=lambda a: f"Remember {a.get('name', 'this person')}'s face? They must be in front of the camera, alone, and agree."),
        Tool("forget_person", "Delete a person's face data.", {"name": "their name"}, "low", forget_person),
        Tool("list_people", "List the people whose faces NEO recognises.", {}, "low", list_people),
        Tool("camera_forget_all", "Erase what the camera remembered (object places and people sightings).", {}, "medium", camera_forget_all,
             ask=lambda a: "Erase everything the camera remembered about where things were and who was here?"),
        Tool("camera_privacy_report", "Say what the camera is doing and what it keeps.", {}, "low", camera_privacy_report),
        Tool("camera_show", "Say where to see the last picture NEO took.", {}, "low", camera_show),
    ]
