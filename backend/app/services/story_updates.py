"""Telling an update of a story from a repeat.

A new article that matches a story the reader has already seen either adds
something substantially new (an update: the story comes back) or repeats what
the story already said (it stays hidden under the story). One short AI call
compares the new article with short summaries of the story; whatever answer
is not clearly "new" counts as a repeat.
"""

import json
import re
from dataclasses import dataclass

from app.models.article import Article

# Each text the AI sees is cut to this many characters, to keep the call short
MAX_SUMMARY_LENGTH = 400

UPDATE_SYSTEM_PROMPT = """You compare news articles about one story.
A reader has already seen the story. Decide whether a new article about it reports something substantially new, or only repeats what the story already said.

"new": a new turn or new facts that change the story: a decision, a result, a new event, new figures, a reaction that moves the story on.
"repeat": the same facts, from another source, in other words or in another language, or with only minor extra details.

The articles may be in different languages; compare the facts, not the wording.
When in doubt, answer "repeat".

Respond in JSON format:
{"verdict": "new"} or {"verdict": "repeat"}"""

UPDATE_VERDICTS = {"new", "update"}


@dataclass(frozen=True)
class ArticleText:
    """What the AI sees of one article: its title and a short summary."""

    title: str
    summary: str

    @classmethod
    def of(cls, article: Article) -> "ArticleText":
        title = " ".join((article.llm_title or article.title or "").split())
        summary = " ".join((article.llm_summary or article.summary or "").split())
        if len(summary) > MAX_SUMMARY_LENGTH:
            summary = summary[:MAX_SUMMARY_LENGTH].rstrip() + "..."
        return cls(title, summary)

    def line(self) -> str:
        return f"{self.title}: {self.summary}" if self.summary else self.title


def update_prompt(new: ArticleText, earlier: list[ArticleText]) -> str:
    """The user prompt: what the reader saw of the story, then the new article."""
    seen = "\n".join(f"- {text.line()}" for text in earlier)
    return (
        f"The story the reader has already seen:\n{seen}\n\n"
        f"The new article:\n{new.line()}\n\n"
        "Does the new article report something substantially new?"
    )


def is_update(content: str | None) -> bool:
    """Whether the AI's answer says "new". Anything else, also an answer that
    cannot be read, counts as a repeat."""
    text = re.sub(r"^\s*```(?:json)?\s*|\s*```\s*$", "", content or "")
    try:
        answer = json.loads(text)
    except ValueError:
        return False
    if not isinstance(answer, dict):
        return False
    verdict = answer.get("verdict")
    return isinstance(verdict, str) and verdict.strip().lower() in UPDATE_VERDICTS
