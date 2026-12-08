"""A browser NEO can drive (Playwright / Chromium), kept on one thread, under the rules in neo/web/__init__.py.

Playwright's synchronous API must be used from the thread that started it, so a small worker thread owns the browser and every
action is sent to it as a job. That also makes it easy to close from "stand down" or from another thread.
"""

import queue
import re
import threading
import time
import urllib.parse
from concurrent.futures import Future
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable

from neo import ledger
from neo.web.extract import availability, find_prices, read_html
from neo.web.policy import USER_AGENT, PageFacts, RateLimiter, RobotsCache, WebError, check_url, domain_of, needs_human

NAV_TIMEOUT_MS = 20_000
MAX_DOWNLOAD_BYTES = 100 * 1024 * 1024
SENSITIVE_FIELD = re.compile(r"pass(?:word|wd)?|pwd|cvv|cvc|card|ssn|aadhaar|aadhar|pan\b|otp|pin\b|secret|token|iban|account.?number|routing|credit", re.I)
RISKY_DOWNLOADS = {".exe", ".msi", ".bat", ".cmd", ".ps1", ".vbs", ".js", ".jar", ".scr", ".lnk", ".dll", ".com", ".apk", ".msix"}


@dataclass
class PageSnapshot:
    url: str
    title: str
    text: str
    links: list[tuple[str, str]] = field(default_factory=list)
    handoff: str | None = None            # why a person must take over ("a sign-in page"), or None

    def summary_line(self) -> str:
        return f"{self.title or self.url} ({domain_of(self.url)})"


@dataclass
class FormPreview:
    url: str
    fields: list[tuple[str, str]]          # (label, value) exactly as they will be submitted
    skipped: list[str]                     # fields NEO would not fill (passwords, card numbers...) and left for you
    submit_label: str
    token: str = ""


class _Job:
    def __init__(self, fn):
        self.fn, self.future = fn, Future()


class BrowserSession:
    def __init__(self, data_dir: Path, *, allow_local: bool = False, headless: bool = True, rate: RateLimiter | None = None,
                 robots: RobotsCache | None = None, audit=None, registry=None, launcher: Callable | None = None, respect_robots: bool = True):
        self.data_dir = Path(data_dir)
        self.allow_local, self.headless, self.audit, self.registry = allow_local, headless, audit, registry
        self.rate = rate or RateLimiter()
        self.robots = robots or RobotsCache(allow_local=allow_local)
        self.respect_robots = respect_robots
        self.launcher = launcher
        self.pending_handoff: str | None = None
        self._jobs: queue.Queue = queue.Queue()
        self._thread: threading.Thread | None = None
        self._lock = threading.Lock()
        self._pages: list = []
        self._current = 0
        self._forms: dict[str, tuple] = {}
        self._closing = False
        self._start_error: BaseException | None = None

    # ------------------------------------------------------------------ the worker thread
    def _ensure(self) -> None:
        with self._lock:
            if self._thread is not None and self._thread.is_alive():
                return
            self._closing = False
            self._thread = threading.Thread(target=self._work, name="browser", daemon=True)
            self._thread.start()
            if self.registry is not None:
                self.registry.add_hook("browser", self.close)

    def _work(self) -> None:
        playwright = browser = context = None
        try:
            if self.launcher is not None:
                browser, context = self.launcher(self.headless)
            else:
                from playwright.sync_api import sync_playwright

                playwright = sync_playwright().start()
                browser = playwright.chromium.launch(headless=self.headless)
                context = browser.new_context(user_agent=USER_AGENT, accept_downloads=True)
            self._pages = [context.new_page()]
            self._current = 0
            self._context = context
            if not self.allow_local and hasattr(context, "route"):
                context.route("**/*", self._guard_request)
            while True:
                job = self._jobs.get()
                if job is None:
                    break
                try:
                    job.future.set_result(job.fn())
                except BaseException as exc:                       # the caller gets the error, the worker keeps going
                    job.future.set_exception(exc)
        except BaseException as exc:
            self._start_error = exc
            while True:                                            # the browser would not start: fail every waiting job
                try:
                    job = self._jobs.get_nowait()
                except queue.Empty:
                    break
                if job is not None:
                    job.future.set_exception(WebError(f"I could not start the browser ({str(exc)[:100]})"))
        finally:
            for closer in (context, browser):
                try:
                    closer and closer.close()
                except Exception:
                    pass
            try:
                playwright and playwright.stop()
            except Exception:
                pass
            self._pages = []

    def _call(self, fn, timeout: float = 60.0):
        self._ensure()
        job = _Job(fn)
        self._jobs.put(job)
        deadline = time.monotonic() + timeout
        while True:
            try:
                return job.future.result(0.2)
            except TimeoutError:
                if self._thread is None or not self._thread.is_alive():
                    if job.future.done():
                        return job.future.result()
                    raise WebError(f"I could not start the browser ({str(self._start_error)[:100] or 'it stopped'})") from None
                if time.monotonic() > deadline:
                    raise WebError("the page took too long") from None

    @property
    def running(self) -> bool:
        return self._thread is not None and self._thread.is_alive()

    def close(self) -> None:
        """Shut the browser down (also what "stand down" does)."""
        self._closing = True
        if self._thread is not None and self._thread.is_alive():
            self._jobs.put(None)
            self._thread.join(8)
        if self.registry is not None:
            self.registry.remove_hook("browser")
        self._thread = None

    # ------------------------------------------------------------------ pages
    @property
    def page(self):
        return self._pages[self._current]

    def _log(self, event: str, **data) -> None:
        if self.audit:
            self.audit.record(event, **data)

    def _snapshot(self) -> PageSnapshot:
        page = self.page
        html = page.content()
        info = read_html(html)
        facts = PageFacts(page.url, info["title"] or page.title(), info["text"],
                          page.locator("input[type=password]").count() > 0,
                          tuple(f.get_attribute("src") or "" for f in page.locator("iframe").all()[:12]),
                          tuple(f"{i.get_attribute('name') or ''} {i.get_attribute('id') or ''} {i.get_attribute('autocomplete') or ''}"
                                for i in page.locator("input").all()[:30]))
        reason = needs_human(facts)
        links = [(t, urllib.parse.urljoin(page.url, h)) for t, h in info["links"] if t][:60]
        if reason:
            self.pending_handoff = reason
            self._log("browser_handoff", url=page.url, reason=reason)
        return PageSnapshot(page.url, facts.title, info["text"], links, reason)

    def _gate(self, url: str) -> str:
        url = check_url(url, self.allow_local)
        if self.respect_robots and not self.robots.allowed(url):
            raise WebError(f"{domain_of(url)} asks robots not to visit that page, so I won't")
        self.rate.wait(domain_of(url))
        return url

    def _host_allowed(self, url: str) -> bool:
        """Every request the browser makes (pages, redirects, images, scripts) must stay off this computer and the home network.
        Answers are cached per host for the session, so one rebinding answer cannot flip a host that was already refused."""
        host = (urllib.parse.urlsplit(url).hostname or "").lower()
        cache = self.__dict__.setdefault("_host_verdicts", {})
        if host not in cache:
            try:
                check_url(url, self.allow_local)
                cache[host] = True
            except WebError:
                cache[host] = False
        return cache[host]

    def _guard_request(self, route, request) -> None:
        url = request.url
        if url.lower().startswith(("http://", "https://", "ws://", "wss://")) and not self._host_allowed(
                re.sub(r"^ws", "http", url, flags=re.I)):
            self._log("browser_blocked", url=url[:200])
            route.abort("blockedbyclient")
            return
        route.continue_()

    def _refuse_if_waiting(self) -> None:
        if self.pending_handoff:
            raise WebError(f"I'm waiting for you to deal with {self.pending_handoff}. Say 'I'm done' when you have")

    def open(self, url: str) -> PageSnapshot:
        self._refuse_if_waiting()
        target = self._gate(url)
        self._log("browser_open", url=target)
        ledger.handed_over(target, "neo_browser")       # the browser process makes the connection; the privacy ledger notes it here

        def go():
            self.page.goto(target, wait_until="domcontentloaded", timeout=NAV_TIMEOUT_MS)
            return self._snapshot()

        try:
            return self._call(go, 45)
        except WebError:
            raise
        except Exception as exc:
            raise WebError(f"I couldn't open that page ({str(exc).splitlines()[0][:100]})") from exc

    def read(self) -> PageSnapshot:
        return self._call(self._snapshot)

    def follow(self, link_text: str) -> PageSnapshot:
        """Open a link on the current page by (part of) its text."""
        snapshot = self.read()
        wanted = link_text.lower().strip()
        matches = [(t, h) for t, h in snapshot.links if wanted and wanted in t.lower()]
        if not matches:
            raise WebError(f"I can't see a link called '{link_text}' on this page")
        return self.open(min(matches, key=lambda m: len(m[0]))[1])

    # ------------------------------------------------------------------ tabs
    def tabs(self) -> list[tuple[int, str, str]]:
        return self._call(lambda: [(i, p.title() or "(loading)", p.url) for i, p in enumerate(self._pages, 1)])

    def new_tab(self, url: str | None = None) -> PageSnapshot | None:
        def make():
            self._pages.append(self._context.new_page())
            self._current = len(self._pages) - 1

        self._call(make)
        return self.open(url) if url else None

    def switch_tab(self, number: int) -> str:
        def go():
            if not 1 <= number <= len(self._pages):
                raise WebError(f"there is no tab {number}")
            self._current = number - 1
            self._pages[self._current].bring_to_front()
            return self._pages[self._current].title()

        return self._call(go)

    def close_tab(self, number: int | None = None) -> int:
        def close():
            index = (number - 1) if number else self._current
            if not 0 <= index < len(self._pages):
                raise WebError(f"there is no tab {number}")
            if len(self._pages) == 1:
                raise WebError("that is my only tab. Say 'close the browser' to close it all")
            self._pages.pop(index).close()
            self._current = min(self._current, len(self._pages) - 1)
            return len(self._pages)

        return self._call(close)

    # ------------------------------------------------------------------ hand-offs
    def resume(self) -> str:
        """You said you are done. If the page still needs you, NEO says so and keeps waiting."""
        if not self.pending_handoff:
            return "I wasn't waiting for anything."
        self.pending_handoff = None
        snapshot = self.read()
        if snapshot.handoff:
            return f"That page still looks like {snapshot.handoff}. Tell me when you've finished."
        self._log("browser_resumed", url=snapshot.url)
        return f"Thanks. I'm on {snapshot.summary_line()} now."

    # ------------------------------------------------------------------ forms
    def prepare_form(self, values: dict[str, str]) -> FormPreview:
        """Fill the form on this page with `values` (label -> text) and describe it, WITHOUT submitting. Passwords, card numbers
        and similar fields are never filled: they are listed as left for you."""
        self._refuse_if_waiting()

        def fill():
            page = self.page
            snapshot = self._snapshot()
            if snapshot.handoff:
                raise WebError(f"this page needs you first: {snapshot.handoff}")
            filled, skipped = [], []
            for label, value in values.items():
                if SENSITIVE_FIELD.search(label):
                    skipped.append(label)
                    continue
                target = None
                for locator in (page.get_by_label(label, exact=False), page.get_by_placeholder(label, exact=False),
                                page.locator(f"[name='{label}'], #{re.sub(r'[^A-Za-z0-9_-]', '', label)}")):
                    if locator.count():
                        target = locator.first
                        break
                if target is None:
                    skipped.append(label)
                    continue
                kind = (target.get_attribute("type") or "text").lower()
                if kind in ("password", "hidden", "file") or SENSITIVE_FIELD.search((target.get_attribute("name") or "") + (target.get_attribute("autocomplete") or "")):
                    skipped.append(label)
                    continue
                target.fill(str(value))
                filled.append((label, str(value)))
            button = page.locator("button[type=submit], input[type=submit]").first
            label = (button.inner_text() if button.count() and button.evaluate("e => e.tagName") == "BUTTON" else (button.get_attribute("value") if button.count() else "")) or "Submit"
            token = f"form-{int(time.time() * 1000)}"
            self._forms[token] = (page, button)
            return FormPreview(page.url, filled, skipped, label.strip(), token)

        preview = self._call(fill)
        self._log("browser_form_prepared", url=preview.url, fields=[l for l, _ in preview.fields], skipped=preview.skipped)
        return preview

    def submit_form(self, token: str) -> PageSnapshot:
        """Press submit for a form that was prepared and approved. The tool calling this is the one that asks you first."""
        if token not in self._forms:
            raise WebError("that form is no longer open, so I did not submit anything")
        page, button = self._forms.pop(token)

        def go():
            button.click(timeout=10_000)
            page.wait_for_load_state("domcontentloaded", timeout=NAV_TIMEOUT_MS)
            return self._snapshot()

        self._log("browser_form_submitted", url=page.url)
        return self._call(go, 45)

    # ------------------------------------------------------------------ downloads
    def download(self, link_text: str, folder: Path | None = None) -> Path:
        """Download a file linked from the current page into NEO's downloads folder. It is saved and left alone: never opened or run."""
        self._refuse_if_waiting()
        folder = Path(folder or self.data_dir / "downloads")
        folder.mkdir(parents=True, exist_ok=True)

        def fetch():
            page = self.page
            link = page.get_by_role("link", name=re.compile(re.escape(link_text), re.I))
            if not link.count():
                raise WebError(f"I can't see a link called '{link_text}'")
            with page.expect_download(timeout=30_000) as info:
                link.first.click()
            download = info.value
            name = re.sub(r'[\\/:*?"<>|]', "_", download.suggested_filename)[:120] or "download"
            target = folder / name
            n = 2
            while target.exists():
                target = folder / f"{Path(name).stem} ({n}){Path(name).suffix}"
                n += 1
            download.save_as(str(target))
            return target

        path = self._call(fetch, 60)
        if path.stat().st_size > MAX_DOWNLOAD_BYTES:
            path.unlink()
            raise WebError("that file is bigger than the 100 MB I allow")
        self._log("browser_download", file=path.name, risky=path.suffix.lower() in RISKY_DOWNLOADS)
        return path

    @staticmethod
    def is_risky_download(path: Path) -> bool:
        return path.suffix.lower() in RISKY_DOWNLOADS
