"""The one way a project's content reaches the AI service.

A ``Gateway`` belongs to one project. Before each request it asks the project's ``Book`` whether a
person has allowed AI for it (consent can be withdrawn while a run goes on), and whether the
project is marked as holding a client's real data: such a project is never sent on a key its owner
declares free tier (``ai/settings.py``), since under the free tier's terms Google may use what is
sent and people may read it. Both are asked before anything else, so nothing leaves the process.
An answer already given to the same question is taken from the book and sends nothing; every
request sent, failed ones included, is logged there without its content.

Never sent: rates, amounts and pricing sheets. The readers do not take them, and the two checks
here catch them where they sit inside something that is sent (``looks_priced``,
``without_prices``).
"""

from __future__ import annotations

import hashlib
import json
import re
import threading
from datetime import UTC, datetime
from typing import Any, Protocol

from buildmetric.ai.client import AIError, Client, Question, Reply, Usage

_RATE = re.compile(r"\bRATES?\b", re.IGNORECASE)
_AMOUNT = re.compile(r"\bAMOUNT\b|\bAMT\b", re.IGNORECASE)
_MONEY = re.compile(
    r"(?:\bRs\.?|\bINR\b|₹|\bRupees\b)\s*\d[\d,]*(?:\.\d+)?(?:\s*/-)?"
    r"|\d[\d,]*(?:\.\d+)?\s*/-",
    re.IGNORECASE,
)


class NotAllowed(AIError):
    """No person has allowed AI for this project (or they withdrew it)."""


#: Why a project marked as holding client data is not sent on a free-tier key, and what to do.
CLIENT_DATA_ON_FREE_TIER = (
    "This project is marked as holding a client's real data, and the AI key is declared free "
    "tier: under the free tier's terms Google may use what is sent to improve its products and "
    "people may read it, so nothing was sent. If the key's Google Cloud project has billing on "
    "(the paid tier), an owner declares it in Settings (BuildMetric cannot see Google's billing, "
    "so it takes the owner's word); if the project holds no client data, an owner unmarks it on "
    "its Prepare tab"
)


class ClientDataOnFreeTier(NotAllowed):
    """A project marked as holding client data, asked on a key declared free tier."""

    def __init__(self) -> None:
        super().__init__(CLIENT_DATA_ON_FREE_TIER)


class Book(Protocol):
    """What the app keeps of a project's AI use, in the project itself."""

    def allowed(self) -> bool: ...

    def client_data(self) -> bool:
        """Whether the project is marked as holding a client's real data."""
        ...

    def answer(self, key: str) -> dict[str, Any] | None: ...

    def keep(self, key: str, record: dict[str, Any]) -> None: ...

    def log(self, entry: dict[str, Any]) -> None: ...


def looks_priced(text: str) -> bool:
    """A page with both a rate and an amount column: a priced sheet, never sent."""
    return bool(_RATE.search(text) and _AMOUNT.search(text))


def without_prices(text: str) -> str:
    """The text with sums of money blanked: "@ Rs. 450/-" says "@ (price)"."""
    return _MONEY.sub("(price)", text)


def blocked(client_data: bool, tier: str) -> bool:
    """A project holding client data is not sent on any key but one declared paid."""
    return client_data and tier != "paid"


class Gateway:
    """``tier``: the key's plan as its owner declares it; anything but ``paid`` is free."""

    def __init__(
        self,
        client: Client,
        book: Book,
        *,
        stop: threading.Event | None = None,
        tier: str = "free",
    ) -> None:
        self._client, self._book, self._stop = client, book, stop
        self.name = client.name
        self.tier = tier

    def ask(self, question: Question) -> Reply:
        if not self._book.allowed():
            raise NotAllowed(
                "AI is not allowed for this project: an owner allows it on its Prepare tab"
            )
        if blocked(self._book.client_data(), self.tier):
            raise ClientDataOnFreeTier()
        # The whole question, pictures included: the same one is never paid for twice.
        body = json.dumps(question.body(self.name), sort_keys=True).encode("utf-8")
        key = hashlib.sha256(body).hexdigest()[:40]
        kept = self._book.answer(key)
        if kept is not None and "answer" in kept:
            return Reply(kept["answer"], Usage(cached=True))

        def log(status: int, seconds: float, usage: Usage | None) -> None:
            entry: dict[str, Any] = {
                "at": datetime.now(UTC).isoformat(timespec="seconds"),
                "task": question.task,
                "model": self.name,
                "status": status,
                "seconds": seconds,
            }
            if usage is not None:
                entry.update(prompt_tokens=usage.prompt_tokens, output_tokens=usage.output_tokens)
            self._book.log(entry)

        reply = self._client.ask(question, stop=self._stop, log=log)
        self._book.keep(
            key,
            {
                "task": question.task,
                "model": self.name,
                "at": datetime.now(UTC).isoformat(timespec="seconds"),
                "answer": reply.answer,
            },
        )
        return reply

    def generate_json(
        self, prompt: str, schema: dict[str, Any], *, task: str = "ai"
    ) -> tuple[Any, Usage]:
        """A question of text alone (BOQ descriptions, room names, layer names)."""
        reply = self.ask(Question(task=task, parts=(prompt,), schema=schema))
        return reply.answer, reply.usage
