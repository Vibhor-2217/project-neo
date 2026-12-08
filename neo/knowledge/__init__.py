"""NEO's knowledge module: fresh facts from trusted internet sources, stored on this laptop (see engine.py and safe_web.py)."""

from neo.knowledge.engine import KnowledgeBase, topic_of, wants_live

__all__ = ["KnowledgeBase", "topic_of", "wants_live"]
