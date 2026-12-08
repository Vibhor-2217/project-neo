"""Tools for NEO's 29 Nov round 2: seeing what is on each screen, acting on the page in front, opening installed apps, live
stock prices and knowledge, and reading code. Each is an ordinary tool, so the safety checks, the audit log and the dry run apply."""

from __future__ import annotations

import re
from pathlib import Path

from neo.response import Response
from neo.tools import Tool, ToolError


def build_live_tools(roots, start_apps=None, knowledge=None, complete=None, list_windows=None) -> list[Tool]:
    from neo import code_review
    from neo.sight import page_actions, screen_facts
    from neo.sight.page_text import PageError

    def windows():
        if list_windows is not None:
            return list_windows()
        from neo.winos.windows import list_windows as real
        return real()

    def _ui_windows():
        """For acting on controls: the accessibility list (untitled dialogs included), unless tests supply windows."""
        return list_windows() if list_windows is not None else None

    def screen_overview() -> Response:
        try:
            shown, spoken = screen_facts.overview(screen_facts.on_screens(windows()))
        except Exception as exc:
            raise ToolError(f"I couldn't read the windows ({str(exc)[:60]})") from exc
        return Response(shown + "\n(Say: describe screen 1 in detail, for a closer look with the vision model.)", spoken)

    def now_playing() -> Response:
        playing = screen_facts.now_playing(windows())
        if playing is None:
            return Response.of("I don't see a video or song playing in any window.")
        return Response.of(f"Playing: {playing}.")

    def scroll_page(direction: str = "down", times: int = 1, page: str = "") -> Response:
        try:
            said = page_actions.scroll(str(direction).lower(), int(times), prefer_browser=bool(page), location=str(page), windows=windows())
        except Exception as exc:
            raise ToolError(str(exc)[:160]) from exc
        return Response.of(said)

    def play_on_page(which: str = "first") -> Response:
        from neo.tools.system import _youtube_first
        try:
            said = page_actions.play_nth_video(which or "first", youtube_first=_youtube_first, windows=windows())
        except PageError as exc:
            raise ToolError(str(exc)) from exc
        except Exception as exc:                     # UI Automation can fail on an unusual page
            raise ToolError(f"I couldn't reach the videos on that page ({str(exc)[:60]})") from exc
        return Response.of(said)

    def open_installed_app(name: str) -> Response:
        if start_apps is None:
            raise ToolError("I can't see the Start menu apps here")
        app = start_apps.find(name)
        if app is None:
            raise ToolError(f"I couldn't find an app called {name} in your Start menu")
        try:
            start_apps.launch(app)
        except (OSError, ValueError) as exc:
            raise ToolError(f"I couldn't open {app.name}") from exc
        return Response.of(f"Opening {app.name}.")

    def stock_quote(name: str) -> Response:
        if knowledge is None or not knowledge.enabled:
            raise ToolError("live prices need the knowledge module, which is switched off (internet_knowledge)")
        from neo.knowledge import sources
        from neo.knowledge.safe_web import FetchError, UnsafeSource
        try:
            quote = sources.stock_quote(knowledge.fetcher, name)
        except LookupError as exc:
            raise ToolError(str(exc)) from exc
        except (FetchError, UnsafeSource, KeyError, ValueError) as exc:
            raise ToolError("I couldn't reach the price service. Is the internet on?") from exc
        return Response.of(quote.sentence() + " Source: Yahoo Finance.", limit=300)

    def learn_about(topic: str) -> Response:
        if knowledge is None or not knowledge.enabled:
            raise ToolError("learning from the internet is switched off (internet_knowledge)")
        added = knowledge.learn(topic, with_news=True, budget_s=10)
        found = knowledge.store.search(topic, limit=3)
        if not found:
            raise ToolError(f"I couldn't find anything trustworthy about {topic} right now")
        lines = [f"- {f.text[:300]} ({f.source})" for f in found]
        return Response(f"What I learned about {topic} ({added} new facts):\n" + "\n".join(lines),
                        f"I read up on {topic} and learned {added} new things.")

    def news_detail(number: int = 1, about: str = "") -> Response:
        if knowledge is None or not knowledge.enabled:
            raise ToolError("reading news stories needs the knowledge module, which is switched off (internet_knowledge)")
        from neo.knowledge.safe_web import FetchError, UnsafeSource
        try:
            shown, spoken = knowledge.story(int(number or 1), str(about or ""), complete)
        except LookupError as exc:
            raise ToolError(str(exc)) from exc
        except (FetchError, UnsafeSource, ValueError) as exc:
            raise ToolError("I couldn't reach the news right now. Is the internet on?") from exc
        return Response(shown, spoken[:600])

    def improvement_ideas() -> Response:
        if knowledge is None or not knowledge.enabled:
            raise ToolError("following new techniques needs the knowledge module, which is switched off (internet_knowledge)")
        ideas = knowledge.improvement_ideas()
        if not ideas:
            knowledge.watch_techniques()
            ideas = knowledge.improvement_ideas()
        if not ideas:
            raise ToolError("I couldn't reach the research sites right now")
        lines = [f"- {part}\n  {text[:260]}\n  {url}" for part, text, url in ideas]
        spoken = (f"I found {len(ideas)} new techniques that could improve me. For example, for {ideas[0][0].split(' (')[0]}: "
                  f"{ideas[0][1].split('. ')[0].removeprefix('New research: ')}. The full list is on your screen. I won't change my own "
                  "code: you decide what to adopt.")
        return Response("New techniques that could improve NEO (newest research per part; nothing is changed without you):\n"
                        + "\n".join(lines), spoken)

    def _press(target: str, then: str = "", confirmed: bool = False) -> Response:
        from neo.sight import ui_act
        try:
            items = ui_act.controls(_ui_windows())
        except Exception as exc:
            raise ToolError(f"I couldn't read the screen's controls ({str(exc)[:60]})") from exc
        control = ui_act.best_match(items, target)
        if control is None:
            control = _deep_find(target)          # long web pages (a calendar, a feed): the first pass stops after 400 controls
        if control is None:
            near = ", ".join(dict.fromkeys(c.name for c in items if c.kind != "Text"))[:200]
            raise ToolError(f"I can't see '{target}' on the screen" + (f". I can see: {near}" if near else ""))
        if ui_act.RISKY.search(control.name) and not confirmed:
            raise ToolError(f"that button is '{control.name}'. Say: press {control.name}, and I'll ask you first")
        try:
            how = ui_act.press(control)
        except Exception as exc:
            raise ToolError(f"I found '{control.name}' but couldn't press it ({str(exc)[:60]})") from exc
        said = f"{how.capitalize()} {control.name}"
        if then == "confirm":                               # "open it with Notepad": the dialog's own button finishes it
            import time as _time
            _time.sleep(0.3)
            for label in ui_act.CONFIRM_BUTTONS:
                button = next((c for c in ui_act.controls(_ui_windows()) if c.kind == "Button" and c.name.lower() == label
                               and c.window == control.window), None)
                if button is not None:
                    ui_act.press(button)
                    said += f", then {button.name}"
                    break
        return Response.of(said + ".")

    def _deep_find(target: str):
        """Ask UI Automation itself for controls named like `target` in the top windows (no item limit), then pick the best."""
        from neo.sight import browser_control, ui_act
        if list_windows is None and not browser_control._windows():        # nothing on screen (or a test without a desktop)
            return None
        want = re.sub(r"\b(?:the|button|option|link|entry|item|tab)\b", " ", str(target), flags=re.I)
        want = " ".join(want.split())
        if not want:
            return None
        found = []
        for window in ui_act._candidate_windows(3, _ui_windows()):
            try:
                for wrapper in browser_control.find_named(window.hwnd, want):
                    info = wrapper.element_info
                    found.append(ui_act.Control(" ".join((info.name or "").split()), info.control_type, window.title, wrapper))
            except Exception:
                continue
        return ui_act.best_match(found, target)

    def screen_click(target: str, then: str = "") -> Response:
        return _press(target, then)

    def screen_click_confirmed(target: str, then: str = "") -> Response:
        return _press(target, then, confirmed=True)

    def screen_options() -> Response:
        from neo.sight import ui_act
        try:
            shown, spoken = ui_act.summary(ui_act.controls(_ui_windows(), limit_windows=1))
        except Exception as exc:
            raise ToolError(f"I couldn't read the screen's controls ({str(exc)[:60]})") from exc
        return Response(shown, spoken)

    def page_read() -> Response:
        from neo.core.secret_sniff import find_secrets
        from neo.sight.page_text import PageError, browser_page_text
        try:
            title, text = browser_page_text(windows())
        except PageError as exc:
            raise ToolError(str(exc)) from exc
        except Exception as exc:
            raise ToolError(f"I couldn't read the page ({str(exc)[:60]})") from exc
        if find_secrets(f"{title}\n{text}"):
            raise ToolError("that page looks like it shows passwords or keys, so I won't read it")
        return Response.reading(f"{title}\n\n{text[:6000]}", f"{title}. {text[:4000]}")

    def knowledge_status() -> Response:
        if knowledge is None:
            return Response.of("The knowledge module isn't running.")
        return Response.of(knowledge.status(), limit=300)

    def refresh_knowledge() -> Response:
        if knowledge is None or not knowledge.enabled:
            raise ToolError("learning from the internet is switched off (internet_knowledge)")
        added = knowledge.refresh()
        return Response.of(f"Updated. I learned {added} new things from trusted news and reference sites.")

    def _code_path(path: str) -> Path:
        if str(path or "").strip() and str(path).strip().lower() not in ("this", "this file", "this code", "here"):
            candidate = Path(str(path))
            if candidate.is_file():
                return candidate
            raise ToolError(f"I couldn't find {path}")
        found = code_review.find_editor_file(windows(), [Path(r) for r in roots])
        if found is None:
            raise ToolError("I can't tell which file you mean. Open it in VS Code, or say its name, like: review orchestrator.py")
        return found

    def review_code(path: str = "") -> Response:
        target = _code_path(path)
        try:
            shown, spoken = code_review.review(target, complete)
        except code_review.CodeError as exc:
            raise ToolError(str(exc)) from exc
        return Response(shown, spoken)

    def explain_code(path: str = "") -> Response:
        if complete is None:
            raise ToolError("explaining code needs the language model, which is not running")
        target = _code_path(path)
        try:
            shown, spoken = code_review.explain(target, complete)
        except code_review.CodeError as exc:
            raise ToolError(str(exc)) from exc
        return Response(shown, spoken[:300])

    def _browser(call) -> Response:
        try:
            return Response.of(call())
        except PageError as exc:
            raise ToolError(str(exc)) from exc
        except Exception as exc:
            raise ToolError(f"I couldn't do that in the browser ({str(exc)[:80]})") from exc

    def youtube_control(action: str = "next") -> Response:
        from neo.sight import browser_control
        return _browser(lambda: browser_control.youtube_control(action, _ui_windows()))

    def youtube_search_here(query: str, play: bool = False) -> Response:
        from neo.sight import browser_control
        return _browser(lambda: browser_control.youtube_search_here(query, bool(play), _ui_windows()))

    def browser_close_tab(which: str = "") -> Response:
        from neo.sight import browser_control
        return _browser(lambda: browser_control.close_tab(which, _ui_windows()))

    def browser_reopen_tab() -> Response:
        from neo.sight import browser_control
        return _browser(lambda: browser_control.reopen_tab(_ui_windows()))

    def page_type(field: str, text: str) -> Response:
        from neo.sight import browser_control
        return _browser(lambda: browser_control.type_into(field, text, _ui_windows()))

    return [
        Tool("youtube_control", "On the YouTube tab already open: next or previous video, pause, play, mute, full screen, captions, skip.",
             {"action": "next, previous, pause, play, mute, fullscreen, captions, forward or back"}, "low", youtube_control),
        Tool("youtube_search_here", "Search YouTube in the tab already open (its own search box), and optionally play the first result.",
             {"query": "what to search", "play": "true to play the first result"}, "low", youtube_search_here),
        Tool("browser_close_tab", "Close the current tab, or a tab by its title, in your own browser.", {"which": "empty for this tab, or words from the title"},
             "low", browser_close_tab),
        Tool("browser_reopen_tab", "Reopen the tab that was just closed in your own browser.", {}, "low", browser_reopen_tab),
        Tool("page_type", "Type text into a named text box on the web page in front (never a password box; does not submit).",
             {"field": "the box's name, e.g. Search", "text": "what to type"}, "low", page_type),
        Tool("screen_overview", "Say what is on each monitor (from window titles).", {}, "low", screen_overview),
        Tool("now_playing", "Say which video or song is playing.", {}, "low", now_playing),
        Tool("scroll_page", "Scroll the page or window in front.", {"direction": "down, up, top or bottom", "times": "pages",
                                                                       "page": "1 for the browser, youtube, or screen N"}, "low", scroll_page),
        Tool("play_on_page", "Play the first (or nth) video on the YouTube page in front.", {"which": "first, second, third or last"},
             "low", play_on_page),
        Tool("open_installed_app", "Open an app installed on this laptop, by its Start menu name.", {"name": "the app"}, "low",
             open_installed_app),
        Tool("stock_quote", "Live price of a stock, index or coin (Yahoo Finance).", {"name": "company, ticker or coin"}, "low", stock_quote),
        Tool("learn_about", "Read up on a topic from trusted sources and remember it.", {"topic": "what to learn"}, "low", learn_about),
        Tool("news_detail", "Tell more about a headline just read out (by number) or a news story.", {"number": "1 for the first",
                                                                                                   "about": "or words from the story"},
             "low", news_detail),
        Tool("improvement_ideas", "New research and techniques that could improve NEO (reported, never applied by itself).", {}, "low",
             improvement_ideas),
        Tool("screen_click", "Select or press a button, option or link on the screen (any window or web page) by its name.",
             {"target": "its name, as shown", "then": "confirm to also press the dialog's Just once / OK"}, "low", screen_click),
        Tool("screen_click_confirmed", "Press a button that deletes, pays, sends or signs out, after the owner's yes.",
             {"target": "its name", "then": ""}, "medium", screen_click_confirmed,
             ask=lambda a: f"Press '{a.get('target', '')}' on the screen? It may change or send something."),
        Tool("screen_options", "Say what the window or dialog in front offers: its text, options and buttons.", {}, "low", screen_options),
        Tool("page_read", "Read the text of the web page open in your browser.", {}, "low", page_read),
        Tool("knowledge_status", "Say what NEO has learned and when it last updated.", {}, "low", knowledge_status),
        Tool("refresh_knowledge", "Update NEO's knowledge from trusted news and reference sites now.", {}, "low", refresh_knowledge),
        Tool("review_code", "Review a code file (or the one open in VS Code) for bugs and problems.", {"path": "file, or empty for VS Code's"},
             "low", review_code, path_kind="file"),
        Tool("explain_code", "Explain what a code file (or the one open in VS Code) does.", {"path": "file, or empty for VS Code's"},
             "low", explain_code, path_kind="file"),
    ]
