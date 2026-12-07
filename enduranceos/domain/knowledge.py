"""Knowledge library: parse reviewed Markdown articles and search them (no AI needed)."""

import math
import re
from collections import Counter
from collections.abc import Sequence
from dataclasses import dataclass, field

WORD = re.compile(r"[a-z0-9]+")
STOP = frozenset(
    [
        "a",
        "an",
        "and",
        "are",
        "as",
        "at",
        "be",
        "by",
        "can",
        "do",
        "does",
        "for",
        "from",
        "has",
        "have",
        "how",
        "i",
        "in",
        "is",
        "it",
        "my",
        "of",
        "on",
        "or",
        "should",
        "so",
        "that",
        "the",
        "this",
        "to",
        "what",
        "when",
        "which",
        "why",
        "will",
        "with",
        "you",
        "your",
        "me",
        "am",
    ]
)


@dataclass(frozen=True, slots=True)
class Article:
    slug: str  # e.g. "nutrition/hydration"
    title: str
    topic: str
    level: str
    summary: str
    body: str  # Markdown
    references: tuple[str, ...] = field(default_factory=tuple)
    review: str = "draft"


def parse_article(slug: str, text: str) -> Article:
    meta: dict[str, str] = {}
    refs: list[str] = []
    body = text
    if text.startswith("---"):
        _, front, body = text.split("---", 2)
        in_refs = False
        for line in front.strip().splitlines():
            if line.startswith("references:"):
                in_refs = True
            elif in_refs and line.strip().startswith("- "):
                refs.append(line.strip()[2:])
            elif ":" in line:
                in_refs = False
                key, value = line.split(":", 1)
                meta[key.strip()] = value.strip()
    return Article(
        slug=slug,
        title=meta.get("title", slug),
        topic=meta.get("topic", slug.split("/")[0]),
        level=meta.get("level", "all"),
        summary=meta.get("summary", ""),
        body=body.strip(),
        references=tuple(refs),
        review=meta.get("review", "draft"),
    )


def _tokens(text: str) -> list[str]:
    return [w for w in WORD.findall(text.lower()) if w not in STOP and len(w) > 1]


@dataclass(frozen=True, slots=True)
class Hit:
    article: Article
    score: float
    snippet: str


def search(articles: Sequence[Article], query: str, limit: int = 3) -> list[Hit]:
    """Keyword search weighted towards titles and summaries (simple TF-IDF)."""
    q = _tokens(query)
    if not q or not articles:
        return []
    docs = {
        a.slug: Counter(_tokens(f"{a.title} {a.title} {a.summary} {a.summary} {a.body}"))
        for a in articles
    }
    n = len(articles)
    df = Counter(t for c in docs.values() for t in set(c))
    hits: list[Hit] = []
    for a in articles:
        counts = docs[a.slug]
        score = sum(
            (1 + math.log(counts[t])) * math.log(1 + n / (1 + df[t])) for t in q if counts[t]
        )
        if score > 0:
            hits.append(Hit(a, score, _snippet(a.body, q)))
    hits.sort(key=lambda h: (-h.score, h.article.slug))
    return hits[:limit]


def _snippet(body: str, terms: Sequence[str], width: int = 240) -> str:
    for line in body.splitlines():
        low = line.lower()
        if any(t in low for t in terms) and not line.startswith("#"):
            return line.strip("- ").strip()[:width]
    return body[:width]
