"""How NEO speaks, chosen by the situation: quiet at night, brisk when you are busy, soft when you are upset.

A style is a speed change, a volume, and a pitch change on top of the voice's normal ones. The mood of the answer (happy, sorry,
sympathetic) still applies on top.
"""

from dataclasses import dataclass
from datetime import datetime


@dataclass(frozen=True)
class Style:
    name: str
    rate: int = 0          # added to the voice's speed (SAPI scale, -10 to 10)
    volume: int = 100      # 0 to 100
    pitch: int = 0


NORMAL = Style("normal")
NIGHT = Style("night", rate=-1, volume=70, pitch=-1)        # late: quieter and calmer, so it does not wake the house
BRIEF = Style("brief", rate=2, volume=100, pitch=0)         # working fast: quicker
CALM = Style("calm", rate=-2, volume=85, pitch=-1)          # you are stressed or upset: slower and softer
STYLES = {s.name: s for s in (NORMAL, NIGHT, BRIEF, CALM)}


def choose(now: datetime, mood: str = "", busy: bool = False, forced: str | None = None) -> Style:
    """The style for this moment. A style the user asked for always wins."""
    if forced and forced in STYLES:
        return STYLES[forced]
    if mood in ("sympathetic", "apologetic"):
        return CALM
    if now.hour >= 22 or now.hour < 6:
        return NIGHT
    return BRIEF if busy else NORMAL
