"""Comparing two pictures, and noticing when a picture changes. Plain numpy: no model."""

from dataclasses import dataclass

import numpy as np

GRID = 4


@dataclass
class Difference:
    similarity: float                 # 1.0 identical, 0.0 completely different
    changed_regions: list[str]        # where it changed: "top left", "centre"...
    changed_fraction: float           # share of the picture that changed

    def sentence(self) -> str:
        if self.similarity >= 0.995:
            return "The two pictures are the same."
        where = ", ".join(self.changed_regions[:4]) if self.changed_regions else "slightly everywhere"
        return f"They are {self.similarity * 100:.0f}% alike. About {self.changed_fraction * 100:.0f}% changed, mostly in the {where}."


def _gray(image: np.ndarray, size: int = 128) -> np.ndarray:
    import cv2

    small = cv2.resize(image, (size, size), interpolation=cv2.INTER_AREA)
    return cv2.cvtColor(small, cv2.COLOR_BGR2GRAY).astype(np.float32) / 255.0 if small.ndim == 3 else small.astype(np.float32) / 255.0


_NAMES = {(0, 0): "top left", (0, 3): "top right", (3, 0): "bottom left", (3, 3): "bottom right"}


def _region_name(row: int, col: int) -> str:
    if (row, col) in _NAMES:
        return _NAMES[(row, col)]
    vertical = "top" if row < GRID // 2 - 1 else "bottom" if row > GRID // 2 else "middle"
    horizontal = "left" if col < GRID // 2 - 1 else "right" if col > GRID // 2 else "centre"
    return f"{vertical} {horizontal}".replace("middle centre", "centre")


def compare(a: np.ndarray, b: np.ndarray, threshold: float = 0.08) -> Difference:
    """How alike two BGR pictures are, and which parts of the picture changed."""
    ga, gb = _gray(a), _gray(b)
    diff = np.abs(ga - gb)
    changed = diff > threshold
    fraction = float(changed.mean())
    similarity = float(1.0 - min(1.0, diff.mean() * 2.0))
    cell = ga.shape[0] // GRID
    regions = []
    for row in range(GRID):
        for col in range(GRID):
            block = changed[row * cell:(row + 1) * cell, col * cell:(col + 1) * cell]
            if block.mean() > 0.25:
                regions.append(_region_name(row, col))
    return Difference(similarity, list(dict.fromkeys(regions)), fraction)


def compare_files(path_a, path_b) -> Difference:
    import cv2

    a, b = cv2.imread(str(path_a)), cv2.imread(str(path_b))
    if a is None or b is None:
        raise ValueError("I can't read one of those as a picture")
    return compare(a, b)
