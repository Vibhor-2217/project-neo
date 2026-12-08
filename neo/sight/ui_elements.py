"""Finding buttons, boxes and menus in the window in front, through Windows' own accessibility interface (UI Automation).

This reads what the program says about itself (names and kinds of controls and where they are): it is exact, instant, and needs no
picture. Reading is all it does here; clicking is a separate, approved action (see neo.winos.automation).
"""

from dataclasses import dataclass


@dataclass
class UiElement:
    name: str
    kind: str                       # Button, Edit, MenuItem, Hyperlink, CheckBox, TabItem...
    rect: tuple[int, int, int, int]  # left, top, right, bottom on screen
    enabled: bool = True

    @property
    def centre(self) -> tuple[int, int]:
        return (self.rect[0] + self.rect[2]) // 2, (self.rect[1] + self.rect[3]) // 2


INTERESTING = {"Button", "Edit", "MenuItem", "Hyperlink", "CheckBox", "RadioButton", "TabItem", "ComboBox", "ListItem", "Hyperlink", "Slider", "Text"}


def elements_of_window(hwnd: int, limit: int = 80, kinds=INTERESTING) -> list[UiElement]:
    """The controls inside a window (by its handle), up to `limit`, skipping unnamed and invisible ones."""
    from pywinauto import Desktop

    window = Desktop(backend="uia").window(handle=hwnd)
    found: list[UiElement] = []
    for control in window.descendants():
        try:
            info = control.element_info
            kind = info.control_type
            name = (info.name or "").strip()
            if kind not in kinds or not name or not info.visible:
                continue
            r = info.rectangle
            if r.width() <= 0 or r.height() <= 0:
                continue
            found.append(UiElement(name, kind, (r.left, r.top, r.right, r.bottom), bool(info.enabled)))
        except Exception:
            continue
        if len(found) >= limit:
            break
    return found


def find_element(elements: list[UiElement], query: str) -> list[UiElement]:
    """Controls whose name contains every word of `query`, shortest names first (the closest match)."""
    words = [w for w in query.lower().split() if w not in ("the", "a", "button", "box", "field", "link", "menu", "tab")]
    if not words:
        return []
    return sorted((e for e in elements if all(w in e.name.lower() for w in words)), key=lambda e: len(e.name))


def describe(elements: list[UiElement], limit: int = 12) -> str:
    if not elements:
        return "I can't see any controls in that window."
    counts: dict[str, int] = {}
    for e in elements:
        counts[e.kind] = counts.get(e.kind, 0) + 1
    kinds = ", ".join(f"{n} {k.lower()}{'s' if n > 1 else ''}" for k, n in sorted(counts.items(), key=lambda kv: -kv[1])[:4])
    names = ", ".join([e.name[:30] for e in elements if e.kind in ("Button", "MenuItem", "TabItem", "Hyperlink")][:limit])
    return f"I see {kinds}. Buttons and links include: {names or 'none with names'}."
