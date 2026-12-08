"""Following the same object from one picture to the next (by how much the boxes overlap), and describing what moved."""

from dataclasses import dataclass, field

from neo.sight.detect import Detection, iou


@dataclass
class Track:
    id: int
    label: str
    box: tuple[float, float, float, float]
    first_seen: int
    last_seen: int
    path: list[tuple[float, float]] = field(default_factory=list)

    @property
    def frames(self) -> int:
        return self.last_seen - self.first_seen + 1


class Tracker:
    def __init__(self, min_overlap: float = 0.25, max_gap: int = 2):
        self.min_overlap, self.max_gap = min_overlap, max_gap
        self.tracks: list[Track] = []
        self._next = 1
        self.frame = -1

    def update(self, detections: list[Detection]) -> list[Track]:
        """Match this picture's objects to the ones seen before. Returns the tracks that are present now."""
        self.frame += 1
        free = [t for t in self.tracks if self.frame - t.last_seen <= self.max_gap + 1]
        present: list[Track] = []
        used: set[int] = set()
        for det in sorted(detections, key=lambda d: -d.confidence):
            best, best_overlap = None, self.min_overlap
            for track in free:
                if track.id in used or track.label != det.label:
                    continue
                overlap = iou(track.box, det.box)
                if overlap > best_overlap:
                    best, best_overlap = track, overlap
            if best is None:
                best = Track(self._next, det.label, det.box, self.frame, self.frame)
                self._next += 1
                self.tracks.append(best)
            used.add(best.id)
            best.box, best.last_seen = det.box, self.frame
            best.path.append(det.centre)
            present.append(best)
        return present

    def describe(self) -> list[str]:
        """One line per object that lasted more than a moment: "person 1 was in view for 5 frames and moved right"."""
        lines = []
        for t in self.tracks:
            if t.frames < 2 or len(t.path) < 2:
                continue
            dx, dy = t.path[-1][0] - t.path[0][0], t.path[-1][1] - t.path[0][1]
            if abs(dx) < 15 and abs(dy) < 15:
                move = "stayed in place"
            else:
                horizontal = ("right" if dx > 0 else "left") if abs(dx) >= abs(dy) else ("down" if dy > 0 else "up")
                move = f"moved {horizontal}"
            lines.append(f"{t.label} {t.id} was in view for {t.frames} frames and {move}")
        return lines
