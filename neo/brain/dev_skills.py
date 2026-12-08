"""Voice commands for code, Git, papers, LaTeX, data and statements. Specific phrases only, so ordinary talk is never taken for a command."""

import re

from neo.brain import Action, Decision, Reply
from neo.brain.text import clean_sentence
from neo.tools import Tool

I = re.IGNORECASE
CODE_EXT = r"(?:py|js|ts|tsx|jsx|java|cs|go|rs|cpp|c|h|rb|php|kt|sh|ps1)"
OUTLINE = re.compile(rf"^(?:outline|show (?:me )?the structure of|what(?:'s| is) in|summari[sz]e the code in) (?P<p>[\w .\-\\/:]+\.{CODE_EXT})$", I)
CODE_FIND = re.compile(r"^(?:search the code for|find the (?:function|class|variable|symbol|definition of)|where is) (?P<q>[A-Za-z_][\w.]{1,60})(?: defined| used)? in (?:the )?(?P<f>.{2,80}?)$", I)
_FOLDER_LEAD = re.compile(r"^(?:code|project|repo(?:sitory)?|folder) (?:in|called|named) ", I)
TODOS = re.compile(r"^(?:list|find|show) (?:me )?(?:the )?(?:todos?|fixmes?|todo notes) (?:in|from|of) (?:the )?(?P<f>.+?)(?: (?:project|folder|repo|code))?$", I)
TESTS_FOR = re.compile(rf"^(?:which|what|find the) tests (?:cover|test|are for|exist for) (?P<p>[\w .\-\\/:]+\.{CODE_EXT})$", I)
BANDIT = re.compile(r"^(?:scan|check|audit) (?P<p>.+?) for (?:security )?(?:issues|problems|vulnerabilities|bugs)$|^run bandit (?:on|over) (?P<p2>.+)$|^security scan (?:of|on) (?P<p3>.+)$", I)
RUN_TESTS = re.compile(r"^run (?:the )?tests (?:in|for|of) (?:the )?(?P<f>.+?)(?: (?:project|folder|repo))?$", I)
GIT_STATUS = re.compile(r"^(?:git status|what changed in|what(?:'s| is) changed in|show (?:me )?the git status)(?: (?:in|of|for) (?:the )?(?P<f>.+?)(?: (?:project|repo|repository|folder))?)?$", I)
GIT_LOG = re.compile(r"^(?:git log|show (?:me )?(?:the )?(?:recent |latest )?commits|show (?:me )?the git (?:log|history))(?: (?:in|of|for) (?:the )?(?P<f>.+?)(?: (?:project|repo|repository|folder))?)?$", I)
GIT_DIFF = re.compile(r"^(?:git diff|show (?:me )?the (?:git )?diff|what(?:'s| is) (?:the )?diff)(?: (?:in|of|for) (?:the )?(?P<f>.+?)(?: (?:project|repo|repository|folder))?)?$", I)
GIT_BRANCH = re.compile(r"^(?:create|make|start) (?:a )?(?:new )?(?:git )?branch (?:called |named )?(?P<n>[\w./-]{2,60})(?: (?:in|for) (?:the )?(?P<f>.+?)(?: (?:project|repo|repository|folder))?)?$", I)
GIT_COMMIT = re.compile(r"^commit (?:my |the )?(?P<all>changes |tracked changes )?(?:in (?:the )?(?P<f>.+?) )?(?:with (?:the )?message|saying|as) [\"']?(?P<m>.{3,200}?)[\"']?$", I)
PAPERS = re.compile(r"^(?:search (?:arxiv|archive) for|find (?:me )?(?:some )?(?:papers?|research papers?|preprints?) (?:on|about)|look up papers? (?:on|about)) (?P<q>.{3,150})$", I)
PAPERS_SEM = re.compile(r"^(?:search )?semantic scholar (?:for )?(?P<q>.{3,150})$|^find (?:me )?(?:some )?(?:published )?(?:papers?|articles?) (?:on|about) (?P<q2>.{3,150}) on semantic scholar$", I)
BIBTEX = re.compile(r"^(?:give me |make |write )?(?:the )?bibtex(?: for| of)?(?: (?:paper|number|entry) (?P<n>\d+)| (?P<all>all(?: of them)?|them|everything))?$", I)
LATEX = re.compile(r"^(?:write|draft|start|make|create) (?:me )?(?:a )?(?:latex|tex)(?: draft| document| skeleton| paper)?(?: (?:titled|called|named|about|on) (?P<t>.{2,100}))?$", I)
LATEX_COMPILE = re.compile(r"^(?:compile|build) (?:the )?(?:latex|tex)(?: draft| document)?$", I)
PROFILE = re.compile(r"^(?:profile|inspect|check) (?:the )?(?:data|dataset|table) (?:in|of|from) (?P<p>.+)$|^profile (?P<p2>[\w .\-\\/:]+\.(?:csv|tsv|xlsx|xls|json))$", I)
DESCRIBE = re.compile(r"^(?:describe|give me statistics (?:for|of|on)|summari[sz]e the numbers in) (?P<p>[\w .\-\\/:]+\.(?:csv|tsv|xlsx|xls|json))$", I)
QUERY = re.compile(r"^(?:run|ask|do) (?:this |a )?(?:sql )?(?:query|question)(?: on| against| in)? (?P<p>[\w .\-\\/:]+\.(?:csv|tsv|xlsx|xls|json|db|sqlite3?))[:,]? (?P<q>\w.{2,500})$", I)         # any text: the data tool itself refuses everything but SELECT
BASELINE = re.compile(r"^(?:train|fit|build) (?:a )?(?:quick )?(?:baseline )?model (?:on|from|using) (?P<p>[\w .\-\\/:]+\.(?:csv|tsv|xlsx|xls|json)) to predict (?P<t>[\w ]{1,40}?)(?: (?:for|in|within) (?P<m>\d+(?:\.\d+)?) (?:minutes?|mins?))?$", I)
FIN_SUMMARY = re.compile(r"^(?:summari[sz]e|analy[sz]e|review) (?:my )?(?:spending|statement|expenses|transactions) (?:in|from|of) (?P<p>.+)$", I)
FIN_CATEGORIES = re.compile(r"^(?:categori[sz]e|break down|where did (?:my )?(?:the )?money go in|spending by category (?:in|from|of)) (?:my )?(?:spending |statement |expenses )?(?:in |from |of )?(?P<p>[\w .\-\\/:]+\.(?:csv|tsv|xlsx|xls))$", I)
FIN_TREND = re.compile(r"^(?:show |what(?:'s| is) )?(?:my )?(?:monthly )?spending trend (?:in|from|of) (?P<p>.+)$", I)


class DevSkills:
    def match(self, text: str, tools: list[Tool] | None = None) -> Decision | None:
        s = clean_sentence(text)
        if not s:
            return None
        found = QUERY.match(re.sub(r"\s+", " ", text.strip()).rstrip(".!?"))        # the raw text: commas and brackets matter in SQL
        if found:
            return Action("data_query", {"path": found.group("p").strip(), "query": found.group("q").strip()})
        found = BASELINE.match(s)
        if found:
            return Action("ml_baseline", {"path": found.group("p").strip(), "target": found.group("t").strip(), "minutes": float(found.group("m") or 0.5)})
        found = OUTLINE.match(s)
        if found:
            return Action("code_outline", {"path": found.group("p").strip()})
        found = TESTS_FOR.match(s)
        if found:
            return Action("code_tests_find", {"path": found.group("p").strip()})
        found = CODE_FIND.match(s)
        if found:
            folder = _FOLDER_LEAD.sub("", found.group("f").strip())
            return Action("code_find", {"query": found.group("q"), "folder": folder})
        found = TODOS.match(s)
        if found:
            return Action("code_todos", {"folder": found.group("f").strip()})
        found = BANDIT.match(s)
        if found:
            return Action("bandit_scan", {"path": (found.group("p") or found.group("p2") or found.group("p3")).strip()})
        found = RUN_TESTS.match(s)
        if found:
            return Action("run_tests", {"folder": found.group("f").strip()})
        which = Reply("Which project folder? For example: git status of project neo.")
        found = GIT_COMMIT.match(s)
        if found:
            if not (found.group("f") or "").strip():
                return which
            return Action("git_commit", {"path": found.group("f").strip(), "message": found.group("m").strip(), "tracked_changes": bool(found.group("all"))})
        for pattern, name in ((GIT_STATUS, "git_status"), (GIT_LOG, "git_log"), (GIT_DIFF, "git_diff")):
            found = pattern.match(s)
            if found:
                return Action(name, {"path": found.group("f").strip()}) if (found.group("f") or "").strip() else which
        found = GIT_BRANCH.match(s)
        if found:
            if not (found.group("f") or "").strip():
                return which
            return Action("git_branch", {"path": found.group("f").strip(), "name": found.group("n")})
        found = PAPERS_SEM.match(s)
        if found:
            return Action("paper_search", {"query": (found.group("q") or found.group("q2")).strip(), "source": "semantic"})
        found = PAPERS.match(s)
        if found:
            return Action("paper_search", {"query": found.group("q").strip(), "source": "arxiv"})
        found = BIBTEX.match(s)
        if found:
            return Action("paper_bibtex", {"number": int(found.group("n") or 0)})
        if LATEX_COMPILE.match(s):
            return Action("latex_compile")
        found = LATEX.match(s)
        if found:
            return Action("latex_draft", {"title": (found.group("t") or "Untitled").strip()})
        found = DESCRIBE.match(s)
        if found:
            return Action("data_describe", {"path": found.group("p").strip()})
        found = PROFILE.match(s)
        if found:
            return Action("data_profile", {"path": (found.group("p") or found.group("p2")).strip()})
        found = FIN_CATEGORIES.match(s)
        if found:
            return Action("fin_categories", {"path": found.group("p").strip()})
        found = FIN_TREND.match(s)
        if found:
            return Action("fin_trend", {"path": found.group("p").strip()})
        found = FIN_SUMMARY.match(s)
        if found:
            return Action("fin_summary", {"path": found.group("p").strip()})
        return None

    def decide(self, text: str, tools: list[Tool], history=None) -> Decision:
        return self.match(text, tools) or Reply("I don't understand that yet.")
