"""Tools for the computer itself: processes, windows, files, settings, diagnostics, approved PowerShell, installers, automation.

Risk levels: reading is "low". Anything that moves, copies, renames or deletes files, restores the clipboard or approves a PowerShell
template is "medium" (you say yes). Ending a program, starting an installer, changing the machine through PowerShell and driving
the keyboard or mouse are "high" (you must say "I confirm", and with voice authentication on, in your voice).
"""

from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable

from neo import outcome
from neo.response import Response, list_names_for_speech
from neo.tools import Tool, ToolError
from neo.winos import installers as installer_lib
from neo.winos import processes, settings_ctl, windows
from neo.winos.automation import Action, AutomationError, KillKey, UiAutomation
from neo.winos.diagnose import Diagnoser
from neo.winos.fileops import FileOpError, FileOps, OrganisePlan
from neo.winos.templates import PowerShell, TemplateError


@dataclass
class ComputerEnv:
    fileops: FileOps
    powershell: PowerShell
    diagnoser: Diagnoser
    downloads: Path | None
    clipboard: settings_ctl.ClipboardHistory | None = None
    automation: UiAutomation | None = None
    registry: object | None = None                 # CancelRegistry: stand down stops automation
    kill_key: bool = True
    plans: dict = field(default_factory=dict)      # the organise plan last shown, per folder


def _mb(value: float) -> str:
    return f"{value / 1024:.1f} GB" if value >= 1024 else f"{value:.0f} MB"


def parse_script(script: str) -> list[Action]:
    """"type: hello; key: ctrl+s; click: 10,20; wait: 1" -> actions. Anything else is refused."""
    actions = []
    for part in [p.strip() for p in script.split(";") if p.strip()]:
        kind, _, value = part.partition(":")
        kind, value = kind.strip().lower(), value.strip()
        if kind == "click":
            try:
                x, y = (int(n) for n in value.replace(" ", "").split(","))
            except ValueError as exc:
                raise ToolError("a click needs two numbers, like click: 40,60") from exc
            actions.append(Action("click", x=x, y=y))
        elif kind in ("type", "key", "wait"):
            if kind != "wait" and not value:
                raise ToolError(f"'{kind}' needs something after the colon")
            actions.append(Action(kind, value))
        else:
            raise ToolError(f"I don't know the step '{kind}'. I can do: type, key, click, wait")
    return actions


def build_computer_tools(env: ComputerEnv) -> list[Tool]:
    ops, ps = env.fileops, env.powershell

    # ---- processes ----------------------------------------------------------------------------------------------------
    def list_processes(sort: str = "memory", limit: int = 8) -> Response:
        rows = processes.group_by_name(processes.list_processes("cpu" if sort == "cpu" else "memory", 60, 0.4))
        rows = sorted(rows, key=lambda r: -(r[2] if sort == "cpu" else r[3]))[: max(1, min(int(limit), 15))]
        lines = [f"{name}: {_mb(mem)} memory, {cpu:.0f}% processor" + (f" ({count} processes)" if count > 1 else "") for name, count, cpu, mem in rows]
        spoken = ", ".join(f"{n.removesuffix('.exe')} {_mb(m)}" for n, _, _, m in rows[:3])
        return Response("\n".join(lines), f"The busiest are {spoken}.")

    def process_info(name: str) -> Response:
        infos = processes.inspect(name)
        if not infos:
            raise ToolError(f"I can't find anything running called {name}")
        lines = [f"{i.name} (process {i.pid}): {_mb(i.memory_mb)}, {i.threads} threads, user {i.user or 'unknown'}\n   {i.path or 'path not visible'}" for i in infos[:6]]
        return Response("\n".join(lines), f"{infos[0].name} has {len(infos)} process{'es' if len(infos) > 1 else ''} using {_mb(sum(i.memory_mb for i in infos))}.")

    def make_folder(name: str, folder: str) -> str:
        made = wrap(ops.make_folder, folder, name)
        return f"Created the folder {made.name} in {made.parent.name}."

    def end_process(name: str, force: bool = False) -> str:
        try:
            ended = processes.end_process(name, bool(force))
        except processes.ProcessError as exc:
            raise ToolError(str(exc)) from exc
        return f"Ended {', '.join(sorted(set(ended)))}."

    # ---- windows --------------------------------------------------------------------------------------------------------
    def active_window() -> Response:
        window = windows.active_window()
        if window is None:
            return Response.of("I can't tell which window is in front.")
        return Response(f"{window.title}\n({window.process})", f"You are in {windows.friendly_app_name(window)}: {window.title[:60]}.")

    def list_windows() -> Response:
        found = windows.list_windows()
        if not found:
            return Response.of("I don't see any open windows.")
        names = [windows.friendly_app_name(w) for w in found]
        return Response("\n".join(f"{'> ' if w.active else '  '}{w.title[:70]} ({w.process})" for w in found),
                        f"You have {len(found)} windows open: " + list_names_for_speech(sorted(set(names))))

    def _pick(query: str) -> windows.Window:
        if not query.strip():
            window = windows.active_window()
            if window is None:
                raise ToolError("I can't tell which window you mean")
            return window
        found = windows.find_window(query)
        if not found:
            raise ToolError(f"I can't find a window for '{query}'")
        return found[0]

    def switch_window(query: str) -> str:
        window = _pick(query)
        windows.switch_to(window)
        return f"Switched to {windows.friendly_app_name(window)}."

    def window_action(action: str, query: str = "") -> str:
        window = _pick(query)
        action = action.lower().strip()
        try:
            if action in ("minimise", "minimize"):
                windows.minimise(window)
            elif action in ("maximise", "maximize"):
                windows.maximise(window)
            elif action == "restore":
                windows.restore(window)
            elif action.startswith("snap"):
                windows.snap(window, action.removeprefix("snap").strip(" _-") or "left")
            else:
                raise ToolError(f"I can minimise, maximise, restore or snap a window, not '{action}'")
        except windows.WindowError as exc:
            raise ToolError(str(exc)) from exc
        return f"Done: {action} {windows.friendly_app_name(window)}."

    # ---- settings ---------------------------------------------------------------------------------------------------------
    def brightness(level: int | None = None, delta: int = 0) -> str:
        try:
            current = settings_ctl.get_brightness()
            if level is None and not delta:
                return f"Brightness is {current} percent." if current is not None else "This screen doesn't report its brightness."
            if level is None:
                if current is None:
                    raise settings_ctl.SettingsError("this screen does not let me change its brightness (external monitors usually don't)")
                level = current + int(delta)
            return f"Brightness set to {settings_ctl.set_brightness(int(level))} percent."
        except settings_ctl.SettingsError as exc:
            raise ToolError(str(exc)) from exc

    def network_status() -> Response:
        status = settings_ctl.network_status()
        return Response(status.sentence() + ("\nConnected through: " + ", ".join(status.adapters) if status.adapters else ""), status.sentence())

    def clipboard_history(count: int = 5) -> Response:
        if env.clipboard is None:
            raise ToolError("clipboard history is off. Turn it on with clipboard_history in data/settings.json")
        items = env.clipboard.recent(max(1, min(int(count), 10)))
        if not items:
            return Response.of("I haven't seen anything new on your clipboard yet.")
        return Response("\n".join(f"{i}. {t[:120]}" for i, t in enumerate(items, 1)), f"You copied {len(items)} things. The last was: {items[0][:80]}.")

    def clipboard_restore(number: int) -> str:
        if env.clipboard is None:
            raise ToolError("clipboard history is off")
        items = env.clipboard.recent(10)
        if not 1 <= int(number) <= len(items):
            raise ToolError(f"there is no clipboard item {number}")
        settings_ctl.write_clipboard_text(items[int(number) - 1])
        return f"Copied item {number} back to your clipboard."

    # ---- files -----------------------------------------------------------------------------------------------------------------
    def wrap(call, *args):
        try:
            return call(*args)
        except FileOpError as exc:
            raise ToolError(str(exc)) from exc

    def file_copy(src: str, dst: str) -> str:
        return f"Copied {Path(src).name} to {wrap(ops.copy, src, dst).parent.name}."

    def file_move(src: str, dst: str) -> str:
        return f"Moved {Path(src).name} to {wrap(ops.move, src, dst).parent.name}."

    def file_rename(path: str, new_name: str) -> str:
        return f"Renamed {Path(path).name} to {wrap(ops.rename, path, new_name).name}."

    def file_trash(path: str) -> str:
        count = wrap(ops.trash, path)
        return f"Moved {Path(path).name} to the Recycle Bin ({count} item{'s' if count != 1 else ''}). You can restore it from there."

    def organise_preview(folder: str) -> Response:
        plan = wrap(ops.plan_organise, folder)
        env.plans[str(Path(folder).resolve())] = plan
        lines = [f"{Path(m.source).name}  ->  {Path(m.target).parent.name}/" for m in plan.moves[:40]]
        extra = "" if len(plan.moves) <= 40 else f"\n... and {len(plan.moves) - 40} more"
        tail = "\nSay: do it, to apply this plan." if plan.moves else ""
        # the title carries the resolved folder, so "do it" can name exactly this folder
        return Response(plan.summary() + "\n" + "\n".join(lines) + extra + tail, plan.summary() + (" Say do it to go ahead." if plan.moves else ""),
                        title=plan.folder if plan.moves else "")

    def organise_apply(folder: str) -> str:
        plan: OrganisePlan | None = env.plans.get(str(Path(folder).resolve()))
        if plan is None or not plan.moves:
            raise ToolError("show me the plan first: say, organise that folder, and then do it")
        done = wrap(ops.apply, plan)
        env.plans.pop(str(Path(folder).resolve()), None)
        return f"Organised {done} files. Say: undo that organising, if you change your mind."

    def organise_undo() -> str:
        return f"Put back {wrap(ops.undo_last)} files."

    def search_files(query: str, folder: str = "") -> Response:
        hits = ops.search_text(query, folder or None)
        if not hits:
            return Response.of("I couldn't find any file about that.")
        lines = [f"{path.name}  ({path.parent.name})" + (f"\n    ...{snippet}..." if snippet else "") for path, snippet in hits]
        return Response("\n".join(lines), f"I found {len(hits)} files. The best match is {hits[0][0].name}.")

    # ---- PowerShell templates ------------------------------------------------------------------------------------------------
    def ps_list() -> Response:
        rows = [f"{name}: {desc}" + ("  [changes the machine]" if changes else "") + ("" if ps.is_approved(name) or changes else "  [not approved yet]")
                for name, desc, changes in ps.catalogue()]
        return Response("\n".join(rows), f"I have {len(rows)} approved PowerShell checks. The list is on your screen.")

    def _run_template(name: str, **params) -> Response:
        try:
            out = ps.run(name, **params)
        except TemplateError as exc:
            raise ToolError(str(exc)) from exc
        return Response(out, out.splitlines()[0][:160] if out else "Done.")

    def _template(name: str):
        try:
            return ps.get(name)
        except TemplateError as exc:
            raise ToolError(str(exc)) from exc

    def ps_run(name: str, param: str = "") -> Response:
        template = _template(name)
        if template.changes or not ps.is_approved(name):
            raise ToolError(f"{name} needs your approval first")
        return _run_template(name, **_params_for(name, param))

    def ps_first_run(name: str, param: str = "") -> Response:
        """The first use of a template: you said yes to this exact script, so it is remembered as approved."""
        if _template(name).changes:
            raise ToolError(f"{name} changes the machine, so it always needs your 'I confirm'")
        params = _params_for(name, param)
        ps.approve(name)
        return _run_template(name, **params)

    def ps_change(name: str, param: str = "") -> Response:
        if not _template(name).changes:
            raise ToolError(f"{name} does not change anything, so it runs without 'I confirm'")
        return _run_template(name, **_params_for(name, param))

    def _params_for(name: str, param: str) -> dict:
        wanted = list(ps.get(name).params)
        if not wanted:
            return {}
        if len(wanted) == 1:
            return {wanted[0]: param or ("-3" if wanted[0] == "days" else "")}
        raise ToolError(f"{name} needs more than one value, which I can't take by voice")

    # ---- installers -----------------------------------------------------------------------------------------------------------
    def _downloads() -> Path:
        if env.downloads is None:
            raise ToolError("Downloads is not one of my allowed folders, so I can't look for installers")
        return env.downloads

    def installers_list() -> Response:
        found =[installer_lib.check_signature(i, ps if ps.is_approved("file_signature") else None)
                 for i in installer_lib.find_installers(_downloads())]
        if not found:
            return Response.of("There are no installers in your Downloads folder.")
        lines = [f"{n}. {i.describe()}" for n, i in enumerate(found, 1)]
        return Response("\n".join(lines) + "\nI will not run any of them unless you say so and then say I confirm.",
                        f"I found {len(found)} installers in Downloads. The newest is {found[0].path.name}.")

    def installer_run(path: str) -> str:
        try:
            installer_lib.start_installer(Path(path), _downloads())
        except installer_lib.InstallerError as exc:
            raise ToolError(str(exc)) from exc
        return f"Started the installer {Path(path).name}. Follow its steps on screen."

    # ---- diagnostics ------------------------------------------------------------------------------------------------------------
    def diagnose(area: str = "all") -> Response:
        d = env.diagnoser
        picks = {"disk": [d.disk], "memory": [d.memory_and_cpu], "slow": [d.memory_and_cpu, d.disk], "network": [d.network_check],
                 "battery": [d.battery], "crashes": [d.crashes], "all": [d.disk, d.memory_and_cpu, d.battery, d.network_check, d.crashes]}
        findings = [f() for f in picks.get(area.lower(), picks["all"])]
        plan = d.recovery_plan(findings)
        lines = [f"[{f.level.upper()}] {f.text}" for f in findings] + (["", "What I suggest:"] + plan if plan else [])
        return Response("\n".join(lines), d.summary(findings) + (" I have a recovery plan on your screen." if plan else ""))

    # ---- automation ----------------------------------------------------------------------------------------------------------------
    def ui_plan(app: str, script: str) -> Response:
        if env.automation is None:
            raise ToolError("keyboard and mouse control is not set up")
        try:
            return Response(env.automation.plan(app, parse_script(script)), "That is what I would do. Nothing was done.")
        except AutomationError as exc:
            raise ToolError(str(exc)) from exc

    def ui_do(app: str, script: str) -> str:
        if env.automation is None:
            raise ToolError("keyboard and mouse control is not set up")
        from neo.core.tasks import JobControl

        control = JobControl()
        if env.registry is not None:
            env.registry.register("ui-automation", control)
        key = KillKey(env.registry.stand_down if env.registry else control.cancel, env.automation.driver) if env.kill_key else None
        if key:
            key.start()
        try:
            done = env.automation.run(app, parse_script(script), control)
        except AutomationError as exc:
            raise ToolError(str(exc)) from exc
        finally:
            if key:
                key.stop()
            if env.registry is not None:
                env.registry.unregister("ui-automation")
        return f"Done: {done} steps in {app}."

    def names(path_key: str) -> Callable[[dict], str]:
        return lambda a: Path(str(a[path_key])).name

    # ---- outcome checks (neo/outcome.py): taken just before the tool runs, read back right after --------------------------------
    def _unknown(reason: str):
        return lambda: outcome.Evidence(None, reason)

    def check_window(args: dict):
        if not outcome.ENABLED:
            return _unknown("machine checks are off")
        try:
            window = _pick(str(args.get("query", "")))
        except ToolError:
            return _unknown("no window to check")
        return outcome.window_moved(window.hwnd, str(args.get("action", "")), windows.friendly_app_name(window))

    def check_placed(args: dict, keep_source: bool):
        try:
            src = ops._resolve(str(args["src"]))
            dst = ops._resolve(str(args["dst"]), must_exist=False)
        except (FileOpError, KeyError):
            return _unknown("the paths could not be resolved")
        return outcome.path_placed(src, dst if dst.is_dir() else dst.parent, keep_source)

    def check_renamed(args: dict):
        try:
            return outcome.path_renamed(ops._resolve(str(args["path"])), str(args.get("new_name", "")))
        except (FileOpError, KeyError):
            return _unknown("the path could not be resolved")

    def check_typed(args: dict):
        try:
            steps = parse_script(str(args.get("script", "")))
        except ToolError:
            return _unknown("the steps could not be read")
        last = steps[-1] if steps else None
        return outcome.text_typed(last.value if last is not None and last.kind == "type" else "")

    return [
        Tool("list_processes", "Say which programs use the most memory or processor.", {"sort": "memory or cpu", "limit": "how many"}, "low", list_processes),
        Tool("process_info", "Say details about a running program.", {"name": "program name"}, "low", process_info),
        Tool("end_process", "End a running program (asks it to close; kills only if told to force).", {"name": "program name", "force": "true to kill"},
             "high", end_process, ask=lambda a: f"End {a['name']}? Unsaved work in it may be lost."),
        Tool("active_window", "Say which window is in front.", {}, "low", active_window),
        Tool("list_windows", "List the open windows.", {}, "low", list_windows),
        Tool("switch_window", "Bring a window to the front.", {"query": "part of its title or program name"}, "low", switch_window),
        Tool("window_action", "Minimise, maximise, restore or snap a window.", {"action": "minimise, maximise, restore, snap left, snap right", "query": "window, or empty for the one in front"},
             "low", window_action, verify=check_window),
        Tool("brightness", "Say or set the screen brightness.", {"level": "percent, or empty to read it", "delta": "change by this many percent"}, "low", brightness),
        Tool("network_status", "Say whether the internet works.", {}, "low", network_status),
        Tool("clipboard_history", "List what was copied recently.", {"count": "how many"}, "low", clipboard_history),
        Tool("clipboard_restore", "Copy an earlier clipboard item back.", {"number": "item number"}, "medium", clipboard_restore,
             ask=lambda a: f"Replace your clipboard with item {a['number']}?"),
        Tool("file_copy", "Copy a file or folder into another folder.", {"src": "what to copy", "dst": "the destination folder"}, "medium", file_copy,
             ask=lambda a: f"Copy {names('src')(a)} into {names('dst')(a)}?", verify=lambda a: check_placed(a, keep_source=True)),
        Tool("make_folder", "Create a new, empty folder inside an allowed folder (never replaces one).", {"name": "the new folder's name",
                                                                                                         "folder": "where, e.g. desktop"},
             "low", make_folder),
        Tool("file_move", "Move a file or folder into another folder.", {"src": "what to move", "dst": "the destination folder"}, "medium", file_move,
             ask=lambda a: f"Move {names('src')(a)} into {names('dst')(a)}?", verify=lambda a: check_placed(a, keep_source=False)),
        Tool("file_rename", "Rename a file or folder.", {"path": "what to rename", "new_name": "the new name"}, "medium", file_rename, path_kind="any",
             ask=lambda a: f"Rename {names('path')(a)} to {a['new_name']}?", verify=check_renamed),
        Tool("file_trash", "Send a file or folder to the Recycle Bin.", {"path": "what to delete"}, "medium", file_trash, path_kind="any",
             ask=lambda a: f"Send {names('path')(a)} to the Recycle Bin?", verify=lambda a: outcome.path_gone(a["path"])),
        Tool("organise_preview", "Show how a folder would be organised, without doing it.", {"folder": "the folder"}, "low", organise_preview),
        Tool("organise_apply", "Organise a folder exactly as the last preview showed.", {"folder": "the folder"}, "medium", organise_apply,
             ask=lambda a: f"Move the files in {names('folder')(a)} as in the plan I showed?"),
        Tool("organise_undo", "Undo the last organising.", {}, "medium", organise_undo, ask=lambda a: "Put the organised files back where they were?"),
        Tool("search_files", "Search inside files and file names for words.", {"query": "words", "folder": "optional folder"}, "low", search_files),
        Tool("ps_list", "List the PowerShell checks I am allowed to run.", {}, "low", ps_list),
        Tool("ps_run", "Run an approved PowerShell check.", {"name": "template name", "param": "its value, if it takes one"}, "low", ps_run),
        Tool("ps_first_run", "Run a PowerShell check for the first time, and remember it as approved.", {"name": "template name", "param": "value"},
             "medium", ps_first_run, ask=lambda a: f"Approve and run the PowerShell check '{a['name']}'? It only reads information."),
        Tool("ps_change", "Run a PowerShell check that changes the machine.", {"name": "template name", "param": "value"}, "high", ps_change,
             ask=lambda a: f"Run '{a['name']}', which changes your computer?"),
        Tool("installers_list", "List installers in Downloads and who signed them.", {}, "low", installers_list),
        Tool("installer_run", "Start an installer from Downloads.", {"path": "the installer"}, "high", installer_run, path_kind="file",
             ask=lambda a: f"Start the installer {names('path')(a)}? Only do this if you downloaded it on purpose."),
        Tool("diagnose", "Check the computer's health and suggest fixes.", {"area": "all, disk, memory, slow, network, battery or crashes"}, "low", diagnose),
        Tool("ui_plan", "Show what keyboard and mouse steps would be done in an approved app.", {"app": "approved app", "script": "type: ...; key: ...; click: x,y"}, "low", ui_plan),
        Tool("ui_do", "Do keyboard and mouse steps inside an approved app.", {"app": "approved app", "script": "type: ...; key: ...; click: x,y"}, "high", ui_do,
             ask=lambda a: f"Control {a['app']} with: {a['script'][:100]}?", verify=check_typed),
    ]
