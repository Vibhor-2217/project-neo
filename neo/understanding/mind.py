"""The understanding layer: what the user means, before anything is done about it.

`Mind.before_brain` runs first on every sentence. It answers feelings with compassion, follows up on offers and
clarifying questions NEO asked, and treats corrections as corrections. Everything else goes on to the instant skills and rules;
only when none of them applies does `Mind.fallback_reply` decide between a clarifying question, a conversation, or a
guarded tool call. The Orchestrator still owns safety, grounding and the audit log.
"""

import re

from neo.brain import Action, Reply
from neo.core.tasks import TaskStore
from neo.response import Response
from neo.understanding import intent as kinds
from neo.understanding.clarify import answer_to_clarification, clarifying_question
from neo.understanding.companion import Companion, Offer
from neo.understanding.dialog import DialogState, LastAction
from neo.understanding.fs import FsEvidence
from neo.understanding.intent import Intent, IntentClassifier
from neo.understanding.verify import Latency, Outcomes, Verifier
from neo.voice.wake import parse_confirmation

_STARTS_WITH_VERB = re.compile(r"^(?:" + "|".join(sorted(kinds.COMMAND_VERBS, key=len, reverse=True)) + r")\b", re.I)
# Words that make a "chat" sentence a request for one of the everyday tools ("crank the speakers up", "bring it down").
_ACTION_WORDS = re.compile(r"\b(?:crank|turn|bring|grab|take|shrink|make|put|set|skip|pause|play|mute|unmute|jot|ping|remind|show|"
                           r"snap|lower|raise|increase|decrease|move|minimi[sz]e|maximi[sz]e|capture|note)\b", re.I)


class Mind:
    def __init__(self, evidence: FsEvidence, companion: Companion | None = None, store: TaskStore | None = None):
        self.evidence = evidence
        self.companion = companion or Companion()
        self.state = DialogState()
        self.verifier = Verifier()
        self.latency = Latency()
        self.outcomes = Outcomes(store if store is not None else TaskStore())
        self.classifier = IntentClassifier(names_known=evidence.names_something)
        self.last: Intent | None = None

    def bind(self, orchestrator) -> None:
        """Let the classifier see what is on screen: "the first one" only means something while a list is shown."""
        self.classifier.has_listing = lambda: bool(orchestrator.last_listing)
        self.evidence.extra_names = lambda: [entry.name for entry in orchestrator.last_listing]

    # ------------------------------------------------------------------ first look at a sentence
    def before_brain(self, text: str, orch) -> Response | None:
        intent = self.classifier.classify(text)
        self.last = intent
        orch.audit.record("intent", kind=intent.kind, emotion=intent.emotion, confidence=round(intent.confidence, 2),
                          files=intent.points_at_files, signals=intent.signals)
        state = self.state

        memory = getattr(orch, "long_memory", None)
        if memory is not None and memory.store.pending_conflict is not None:     # "which is correct, Priya or Rohan?"
            said = memory.answer_conflict(text)
            if said is not None:
                state.note(intent)
                return Response.of(said, "happy")

        if state.has_offer:                                         # "Want me to set a break timer?" ... "yes"
            answer = parse_confirmation(text)
            offer = state.take_offer()
            if offer is not None and answer is True:
                state.note(intent)
                if offer.run is not None:
                    return Response.of(offer.run(), "happy")
                if offer.action is None:
                    return Response.of(offer.accepted, "sympathetic")
                return orch._run(offer.action, text, trusted=True)   # through the normal tools and safety checks
            if offer is not None and answer is False:
                state.note(intent)
                if offer.on_decline is not None:
                    offer.on_decline()
                return Response.of(offer.declined)
        if state.has_clarification:                                  # "Is it a file, a folder, an app or a website?" ... "a folder"
            pending = state.take_clarification()
            command = answer_to_clarification(text, pending) if pending else None
            if command:
                return orch.respond(command)

        state.note(intent)
        if intent.kind == kinds.EMOTION:
            if intent.emotion not in (kinds.FRUSTRATED, kinds.ABOUT_NEO) and self._is_instruction(text, orch):
                return None       # "I got an interview at Google": a job update to log, which the skills handle
            return self._care(intent)
        if intent.kind == kinds.CORRECTION:
            return self._correct(intent, text, orch)
        return None

    @staticmethod
    def _is_instruction(text: str, orch) -> bool:
        """Does an instant skill or rule recognise the sentence as a real command? Then it is not only a feeling."""
        found = orch.fallback.decide(text, orch.tools.all(), [])
        return not (isinstance(found, Reply) and found.text.startswith("I don't understand"))

    def _care(self, intent: Intent) -> Response:
        caring = self.companion.respond(intent, self.state.frustration_streak)
        self.state.offer(caring.offer)
        return Response.of(caring.text, caring.mood, limit=320)

    def _correct(self, intent: Intent, text: str, orch) -> Response:
        """"No, I meant X" runs X. A bare "no" after an action apologises and offers to undo it."""
        last = self.state.last_action
        said = intent.obj.strip()
        adapter = getattr(orch, "pronunciation", None)
        if said and last is not None and adapter is not None:
            adapter.learn(last.request, said)          # "no, I said take a note buy milk" teaches how you say it (pending)
            if _STARTS_WITH_VERB.match(said):
                response = orch.respond(said)
            elif last.verb:
                response = orch.respond(f"{last.verb} {said}")
            else:
                return Response.of("Okay. What would you like me to do?", "apologetic")
            return self._ask_about_correction(adapter, last.request, response, orch)
        if said and _STARTS_WITH_VERB.match(said):
            # "No, no, I said open the project NEO folder" with nothing done yet in this session: the user is repeating a command
            # that was not heard the first time. Run it (nothing is learned, because there is no earlier attempt to compare with).
            return orch.respond(said)
        if last is not None and last.ok and last.tool in ("open_folder", "open_file"):
            self.state.offer(Offer("", Action("close_folder", {"path": "last"}), "Okay. Tell me what you meant."))
            return Response.of("Sorry, wrong one? Do you want me to close it, or tell me which one you meant?", "apologetic")
        if last is not None:
            return Response.of("Sorry about that. What did you mean?", "apologetic")
        return Response.of("Okay.")

    def _ask_about_correction(self, adapter, heard: str, response: Response, orch) -> Response:
        """D6: the second time the same mishearing is corrected, ask once whether to apply it from now on. Nothing changes without a yes."""
        question = adapter.question_for(heard)
        if question is None:
            return response

        def accept() -> str:
            adapter.accept(heard)
            orch.audit.record("correction_accepted", heard=heard, meant=adapter.meaning(heard))
            return "Okay. From now on I'll hear it that way. Say list my corrections to see them, or forget a correction to undo it."

        def decline() -> None:
            adapter.decline(heard)
            orch.audit.record("correction_declined", heard=heard)

        self.state.offer(Offer(question, None, declined="Okay, I'll leave how I hear it as it is, and won't ask again.",
                               run=accept, on_decline=decline))
        return Response(response.display + "\n" + question, response.speech + " " + question, response.title, response.more, response.mood)

    # ------------------------------------------------------------------ nothing instant matched
    def fallback_reply(self, text: str, history: list[dict], orch, everyday: bool = True) -> tuple[str, str, Intent]:
        """What to do with a sentence no skill or rule recognised: ("chat" | "clarify" | "tools", text or "", intent).

        "tools" means: the sentence points at something on the computer, so the model may be shown the file tools (the
        orchestrator still checks every call against the user's words).
        """
        intent = self.last or self.classifier.classify(text)
        if everyday and self.outcomes.trusted("llm_tools") and (
                (intent.kind in (kinds.COMMAND, kinds.QUESTION) and self._fits_everyday_tool(text, orch))
                or (intent.kind == kinds.CHAT and self._fits_everyday_tool(text, orch, chat=True))):
            return "everyday", "", intent       # "crank the speakers up a bit": one of the low-risk tools the model may use
        if intent.kind == kinds.COMMAND and not intent.points_at_files:
            question, pending = clarifying_question(intent.verb, intent.obj, intent.kind)
            self.state.clarify(pending)
            return "clarify", question, intent
        if intent.points_at_files and intent.kind in (kinds.COMMAND, kinds.QUESTION) and self.outcomes.trusted("llm_tools"):
            return "tools", "", intent
        return "chat", "", intent

    @staticmethod
    def _fits_everyday_tool(text: str, orch, chat: bool = False) -> bool:
        """Do the best few tools for this sentence include one of the low-risk everyday tools the model may use? For a sentence
        the classifier took for chat, the best tool must be one of them and the sentence must contain an action word."""
        from neo.brain.hybrid import EVERYDAY_TOOLS
        from neo.tools.utcp import pick_tools
        try:
            picks = pick_tools(text, orch.tools.all(), limit=3)
        except Exception:
            return False
        if chat:
            return bool(picks) and picks[0].name in EVERYDAY_TOOLS and bool(_ACTION_WORDS.search(text))
        return any(tool.name in EVERYDAY_TOOLS for tool in picks)

    def note_action(self, tool: str, args: dict, request: str, ok: bool) -> None:
        verb = self.last.verb if self.last else ""
        self.state.last_action = LastAction(tool, dict(args), request, verb, ok)

