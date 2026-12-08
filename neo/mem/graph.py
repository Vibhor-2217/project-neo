"""A small knowledge graph: people, projects, events and decisions, and how they connect.

Edges are drawn from what you tell NEO ("my manager is Priya", "Priya works on Apollo", "I decided to use Postgres")
and each edge remembers which memory it came from, so deleting or replacing a memory removes its links.
"""

import json
import re
import time
from dataclasses import asdict, dataclass
from pathlib import Path

from neo.core.atomic import keep_damaged, write_text_atomic
from neo.core.vault import VaultError

PERSON, PROJECT, EVENT, DECISION, THING, USER = "person", "project", "event", "decision", "thing", "user"
RELATIONS = {"manager", "boss", "friend", "mom", "mother", "dad", "father", "wife", "husband", "brother", "sister", "dentist",
             "doctor", "mentor", "teammate", "colleague", "roommate", "partner", "girlfriend", "boyfriend", "teacher", "professor",
             "recruiter", "client", "landlord", "neighbour", "neighbor", "cousin", "uncle", "aunt", "son", "daughter", "lead"}
_NAME = r"(?P<name>[A-Z][\w'-]+(?: [A-Z][\w'-]+){0,2})"


@dataclass
class Node:
    name: str
    type: str


@dataclass
class Edge:
    a: str
    rel: str
    b: str
    memory_id: str = ""
    at: float = 0.0


class KnowledgeGraph:
    def __init__(self, path: Path | None = None, clock=time.time, cipher=None):
        self.path = Path(path) if path else None
        self.cipher, self.locked = cipher, False
        self.clock = clock
        self.nodes: dict[str, Node] = {}
        self.edges: list[Edge] = []
        if self.path:
            self._load()

    @staticmethod
    def _key(name: str) -> str:
        return re.sub(r"\s+", " ", name.strip().lower())

    # ------------------------------------------------------------------ building
    def add_node(self, name: str, type_: str = THING) -> Node:
        key = self._key(name)
        node = self.nodes.get(key)
        if node is None:
            node = self.nodes[key] = Node(name.strip(), type_)
        elif node.type == THING and type_ != THING:
            node.type = type_                          # learned more about what it is
        return node

    def link(self, a: str, rel: str, b: str, memory_id: str = "", a_type: str = THING, b_type: str = THING) -> Edge:
        self.add_node(a, a_type)
        self.add_node(b, b_type)
        for edge in self.edges:
            if (self._key(edge.a), edge.rel, self._key(edge.b)) == (self._key(a), rel, self._key(b)):
                return edge
        edge = Edge(a.strip(), rel, b.strip(), memory_id, self.clock())
        self.edges.append(edge)
        self._save()
        return edge

    def unlink_memory(self, memory_id: str) -> int:
        """Remove every link that came from a memory (it was deleted or replaced)."""
        before = len(self.edges)
        self.edges = [e for e in self.edges if e.memory_id != memory_id]
        removed = before - len(self.edges)
        used = {self._key(e.a) for e in self.edges} | {self._key(e.b) for e in self.edges}
        self.nodes = {k: n for k, n in self.nodes.items() if k in used or n.type == USER}
        if removed:
            self._save()
        return removed

    def learn(self, text: str, memory_id: str = "", project: str = "") -> list[Edge]:
        """Draw edges from a sentence, if it says something about people, projects or decisions."""
        found: list[Edge] = []
        clean = re.sub(r"\s+", " ", text).strip().rstrip(".!")

        m = re.match(rf"^my (?P<rel>[a-z]+(?: [a-z]+)?) is {_NAME}$", clean, re.I)
        if m and m.group("rel").lower() in RELATIONS and m.group("name")[0].isupper():
            found.append(self.link("you", m.group("rel").lower(), m.group("name"), memory_id, USER, PERSON))
        m = re.match(rf"^{_NAME} (?:works|is working|is) (?:on|at|for|in) (?:the )?(?P<proj>[\w' -]{{2,40}})$", clean)
        if m:
            found.append(self.link(m.group("name"), "works_on", m.group("proj").strip(), memory_id, PERSON, PROJECT))
        m = re.match(r"^i(?:'m| am)? (?:working on|work on|started|started working on|am building|am doing) (?:the )?(?P<proj>[\w' -]{2,40})$", clean, re.I)
        if m:
            found.append(self.link("you", "works_on", m.group("proj").strip(), memory_id, USER, PROJECT))
        m = re.match(r"^(?:i|we) decided (?:to|on) (?P<what>.{3,80})$", clean, re.I)
        if m:
            found.append(self.link("you", "decided", m.group("what").strip(), memory_id, USER, DECISION))
            if project:
                found.append(self.link(m.group("what").strip(), "part_of", project, memory_id, DECISION, PROJECT))
        m = re.match(rf"^{_NAME} is (?:my|the) (?P<rel>[a-z]+(?: [a-z]+)?)$", clean)
        if m and m.group("rel").lower() in RELATIONS:
            found.append(self.link("you", m.group("rel").lower(), m.group("name"), memory_id, USER, PERSON))
        m = re.match(rf"^(?P<what>.{{3,60}}) (?:happened|took place|was) (?:on|in|at) (?P<when>.{{2,30}})$", clean)
        if m and project:
            found.append(self.link(m.group("what").strip(), "happened_in", project, memory_id, EVENT, PROJECT))
        return found

    # ------------------------------------------------------------------ asking
    def neighbors(self, name: str) -> list[tuple[str, str, str]]:
        """Everything directly linked to `name`: (relation, other, direction) where direction is "out" or "in"."""
        key = self._key(name)
        out = []
        for edge in self.edges:
            if self._key(edge.a) == key:
                out.append((edge.rel, edge.b, "out"))
            elif self._key(edge.b) == key:
                out.append((edge.rel, edge.a, "in"))
        return out

    def describe(self, name: str) -> list[str]:
        """Sentences about a person or project: "Priya is your manager", "Priya works on Apollo"."""
        key = self._key(name)
        node = self.nodes.get(key)
        if node is None:
            return []
        lines = []
        for rel, other, direction in self.neighbors(node.name):
            if direction == "in" and self._key(other) == "you":
                lines.append(f"{node.name} is your {rel.replace('_', ' ')}.")
            elif direction == "out" and rel == "works_on":
                lines.append(f"{node.name} works on {other}.")
            elif direction == "in" and rel == "works_on":
                lines.append(f"{other} works on {node.name}.")
            elif direction == "out":
                lines.append(f"{node.name} {rel.replace('_', ' ')} {other}.")
            else:
                lines.append(f"{other} {rel.replace('_', ' ')} {node.name}.")
        return lines

    def find(self, name: str) -> Node | None:
        return self.nodes.get(self._key(name))

    def people(self) -> list[str]:
        return sorted(n.name for n in self.nodes.values() if n.type == PERSON)

    def path_between(self, a: str, b: str, max_depth: int = 4) -> list[str] | None:
        """How two things are connected, as names along the shortest path, or None."""
        start, goal = self._key(a), self._key(b)
        if start not in self.nodes or goal not in self.nodes:
            return None
        frontier, seen = [[start]], {start}
        while frontier:
            path = frontier.pop(0)
            if path[-1] == goal:
                return [self.nodes[k].name for k in path]
            if len(path) > max_depth:
                continue
            for rel, other, _ in self.neighbors(self.nodes[path[-1]].name):
                k = self._key(other)
                if k not in seen:
                    seen.add(k)
                    frontier.append(path + [k])
        return None

    # ------------------------------------------------------------------ storage
    def _save(self) -> None:
        if not self.path or self.locked:
            return
        self.path.parent.mkdir(parents=True, exist_ok=True)
        data = {"nodes": [asdict(n) for n in self.nodes.values()], "edges": [asdict(e) for e in self.edges]}
        if self.cipher is not None:
            self.cipher.write_text(self.path, json.dumps(data))
            return
        write_text_atomic(self.path, json.dumps(data, indent=1))

    def _load(self) -> None:
        try:
            text = self.cipher.read_text(self.path) if self.cipher is not None else self.path.read_text(encoding="utf-8")
            if text.startswith("NEOENC1:"):
                raise VaultError("encrypted")
            data = json.loads(text)
        except VaultError:
            self.locked = True
            return
        except FileNotFoundError:
            return
        except (OSError, ValueError):
            keep_damaged(self.path)
            return
        for raw in data.get("nodes", []) if isinstance(data, dict) else []:
            try:
                node = Node(**raw)
                self.nodes[self._key(node.name)] = node
            except TypeError:
                continue
        for raw in data.get("edges", []) if isinstance(data, dict) else []:
            try:
                self.edges.append(Edge(**raw))
            except TypeError:
                continue
