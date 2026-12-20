import re
import sqlite3
from collections import defaultdict
from contextlib import closing
from dataclasses import dataclass
from pathlib import Path

DATABASE = Path(__file__).resolve().parents[1] / "data" / "maxitet.sqlite3"
WORD = re.compile(r"[a-zа-я0-9]+")
COLLEGE = re.compile(
    r"\b(?:maxitet|макс[ие]тет\w*|(?:наш\w*|ваш\w*|этом|этого)\s+колледж\w*|учебн\w+ част\w*)\b"
)
CONTINUATION = re.compile(
    r"^(?:(?:а|и|тогда|еще)\s+)*(?:"
    r"сколько\s+(?:(?:это|ее|его|времени|дней)\s+)?(?:ждать|готов\w*|дела\w*|занима\w*|сто\w*|дн\w*)(?:\s+это)?|"
    r"(?:как|куда|кому|когда|где)\s+(?:(?:именно|можно|ее|его)\s+)*(?:"
    r"написать|позвонить|подать|отправить|записаться|попасть|забрать|получить)"
    r"(?:\s+(?:им|туда|его|ее|за ней|за ним|за этим|на это|на нее))?|"
    r"(?:какой|где)\s+(?:у\s+них\s+)?(?:номер|телефон|адрес|контакт\w*)|"
    r"(?:какая|где)\s+(?:почта|ссылка)|"
    r"(?:сколько(?:\s+дней)?|когда|где\s+именно|как\s+долго|контакт\w*|какие\s+сроки|какие\s+документы)"
    r")"
)
CAMPUS_TERMS = ("адрес*", "город*", "кампус*", "корпус*", "филиал*")
MAX_FACTS = 6


def normalize(text: str) -> str:
    return text.casefold().replace("ё", "е")


def matches(term: str, words: set[str]) -> bool:
    if term.endswith("*"):
        return any(word.startswith(term[:-1]) for word in words)
    return term in words


def matches_phrase(phrase: tuple[str, ...], words: set[str]) -> bool:
    return all(matches(term, words) for term in phrase)


@dataclass(frozen=True)
class Source:
    title: str
    url: str

    def as_json(self) -> dict[str, str]:
        return {"title": self.title, "url": self.url}


@dataclass(frozen=True)
class Article:
    id: str
    title: str
    text: str
    phrases: tuple[tuple[str, ...], ...]
    sources: tuple[Source, ...]
    campus: str | None

    def score(self, words: set[str], focus: set[str]) -> int:
        hits = [
            5 * len(phrase) + 2 * sum(matches(term, focus) for term in phrase)
            for phrase in self.phrases
            if matches_phrase(phrase, words)
        ]
        return max(hits) + min(3, len(hits) - 1) if hits else 0


class KnowledgeBase:
    def __init__(self, path: Path = DATABASE):
        with closing(sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True)) as db:
            sources = defaultdict(list)
            for row in db.execute("""
                SELECT article_id, title, url
                FROM article_sources JOIN sources ON source_id = sources.id
                ORDER BY article_id, position
            """):
                sources[row[0]].append(Source(*row[1:]))

            self.articles = tuple(
                Article(
                    id,
                    title,
                    text,
                    tuple(tuple(phrase.split()) for phrase in keywords.split("|")),
                    tuple(sources[id]),
                    campus,
                )
                for id, title, text, keywords, campus in db.execute(
                    "SELECT id, title, text, keywords, campus FROM articles ORDER BY id"
                )
            )
            self.cities = tuple(
                (id, tuple(tuple(phrase.split()) for phrase in aliases.split("|")))
                for id, aliases in db.execute("SELECT id, aliases FROM cities ORDER BY id")
            )

        self.student_contact = next(
            article for article in self.articles if article.id == "study-contact"
        )

    def named_cities(self, words: set[str]) -> set[str]:
        return {
            city
            for city, aliases in self.cities
            if any(matches_phrase(alias, words) for alias in aliases)
        }

    def rank(
        self, words: set[str], cities: set[str], focus: set[str] | None = None
    ) -> list[tuple[int, Article]]:
        candidates = []
        focus = focus or set()
        campus_question = bool(cities and any(matches(term, words) for term in CAMPUS_TERMS))
        for article in self.articles:
            if article.campus and article.campus not in cities:
                continue
            score = article.score(words, focus)
            if article.campus and campus_question:
                score = max(score, 12)
            if score:
                candidates.append((score, article))
        return sorted(candidates, key=lambda item: (-item[0], item[1].id))

    def search(self, question: str, history: list[dict[str, str]]) -> tuple[Article, ...] | None:
        question = normalize(question)
        words = set(WORD.findall(question))
        cities = self.named_cities(words)
        direct = self.rank(words, cities)
        short = len(words) <= 9
        city_followup = bool(cities and short and words & {"в", "для", "по"} and not direct)
        if short and (CONTINUATION.fullmatch(question.strip().rstrip("?!.")) or city_followup):
            for message in reversed(history):
                if message["role"] != "user":
                    continue
                previous = set(WORD.findall(normalize(message["content"])))
                previous_cities = self.named_cities(previous)
                if not self.rank(previous, previous_cities):
                    continue
                # Уточнение другого города само задаёт географию запроса.
                direct = self.rank(words | previous, cities or previous_cities, focus=words)
                break

        if not direct:
            return () if COLLEGE.search(question) else None
        return tuple(article for _, article in direct[:MAX_FACTS])
