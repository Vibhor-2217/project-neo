"""Context-aware recognition: telling the speech recogniser which words to expect right now.

Whisper accepts a short list of "hot words". Words that are likely at this moment (the names in the list on screen, the people and
the project in memory, the apps) are recognised far more reliably than the same words said cold ("Priya" instead of "pre a").
The list is rebuilt for every sentence from what NEO knows is on screen and in memory, and kept short, because a long list hurts.
"""

BASE = ("NEO, open, close, list, read, find, scroll, tab, folder, file, desktop, documents, downloads, notepad, calculator, "
        "timer, reminder, note, volume, resume, stand down, explorer, YouTube, weather, Gurugram")
MAX_CHARS = 300


class ContextVocabulary:
    def __init__(self, apps=(), sites=(), listing=lambda: [], people=lambda: [], project=lambda: "", extra=lambda: []):
        self.apps, self.sites = list(apps), list(sites)
        self.listing, self.people, self.project, self.extra = listing, people, project, extra

    def hotwords(self) -> str:
        """The base command words, then names that matter right now, most specific first, cut to a safe length."""
        words: list[str] = []
        for name in list(self.listing())[:12]:                  # what is on the screen is the most likely thing to be named
            words.append(self._plain(name))
        words += list(self.people())[:8]
        project = self.project()
        if project:
            words.append(project)
        words += list(self.extra())[:8]
        words += self.apps[:6] + self.sites[:6]
        seen, ordered = {w.strip().lower() for w in BASE.split(",")}, []
        for word in words:
            word = word.strip()
            if len(word) > 1 and word.lower() not in seen:      # already in the base list: a repeat only wastes the budget
                seen.add(word.lower())
                ordered.append(word)
        text = BASE
        for word in ordered:
            if len(text) + len(word) + 2 > MAX_CHARS:
                break
            text += ", " + word
        return text

    @staticmethod
    def _plain(name: str) -> str:
        stem = name.rstrip("/\\")
        return stem.rsplit(".", 1)[0] if "." in stem[-6:] else stem
