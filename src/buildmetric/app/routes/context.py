"""What every area's routes are given: the store, who may do what, and the way to the AI helper.

One ``Context`` is made by ``create_app`` for one app. The only ``GeminiClient`` of the app is made
here (``Context.client``), and a project's content is sent only through ``Context.gateway``.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path

from fastapi import HTTPException, Request, UploadFile
from starlette.datastructures import State

from buildmetric.ai import AIError, Gateway, GeminiClient, load_settings
from buildmetric.ai.client import Client, pacer_for
from buildmetric.ai.gateway import CLIENT_DATA_ON_FREE_TIER, blocked
from buildmetric.ai.settings import AISettings
from buildmetric.app.auth import Accounts, Gate, Throttle, user_of
from buildmetric.app.jobs import Runs
from buildmetric.app.prepare import StoreBook
from buildmetric.app.store import Store


def by(request: Request) -> str | None:
    """Who asks, when sign-in is on: the login written beside what they do."""
    user = user_of(request)
    return None if user is None else user["login"]


@dataclass(frozen=True)
class Context:
    #: The app's state: ``state.ai_model`` is a fake in the tests, read at each request.
    state: State
    data_dir: Path
    store: Store
    accounts: Accounts
    gate: Gate
    throttle: Throttle
    upload_mb: int
    ai_on: bool
    on_hosted: bool
    banner: str | None
    source_url: str | None
    #: The AI helper's background runs, one worker for the app.
    runs: Runs = field(init=False)

    def __post_init__(self) -> None:
        object.__setattr__(self, "runs", Runs(self.store, self.client, tier=self.tier))

    def read_upload(self, file: UploadFile) -> bytes:
        upload_bytes = self.upload_mb * 1024 * 1024
        data = file.file.read(upload_bytes + 1)
        if len(data) > upload_bytes:
            raise HTTPException(413, f"File larger than {self.upload_mb} MB.")
        return data

    def give(self, request: Request, kind: str, rid: str) -> None:
        """The person who created a project or an estimate may open it."""
        login = by(request)
        if login is not None:
            self.accounts.grant(kind, rid, login, by=login)

    # -- the AI helper ---------------------------------------------------------------------

    def require_ai(self) -> None:
        if not self.ai_on:
            raise HTTPException(403, "The AI helper is turned off on this server.")

    def settings(self) -> AISettings:
        """The AI settings: the saved ones, or on hosted stores the environment's alone (a
        settings.json left in the container's folder is not read: it would be lost anyway)."""
        if self.on_hosted:
            return AISettings()
        return load_settings(self.data_dir)

    def tier(self) -> str:
        """The key's plan as its owner declares it: free unless they say paid."""
        return self.settings().effective_tier()

    def client(self) -> Client:
        """What asks the AI service: a fake in the tests, else Gemini with the saved key."""
        if self.state.ai_model is not None:
            return self.state.ai_model
        settings = self.settings()
        key = settings.effective_key()
        if not key:
            where = (
                "in the server's environment (GEMINI_API_KEY)" if self.on_hosted else "in Settings"
            )
            raise AIError(
                f"No AI key set. Add a Gemini API key {where} (free from Google AI Studio)"
            )
        tier = settings.effective_tier()
        return GeminiClient(key, settings.model, pacer=pacer_for(settings.pace()), tier=tier)

    def gateway(self, pid: str) -> Gateway:
        """The only way a project's content is sent: nothing without its consent, and nothing of
        a project marked as holding client data on a key declared free tier."""
        self.require_ai()
        book = StoreBook(self.store, pid)
        if not book.allowed():
            raise HTTPException(
                403, "AI is not allowed for this project: an owner allows it on its Prepare tab."
            )
        tier = self.tier()
        if blocked(book.client_data(), tier):
            raise HTTPException(403, f"{CLIENT_DATA_ON_FREE_TIER}.")
        try:
            return Gateway(self.client(), book, tier=tier)
        except AIError as exc:
            raise HTTPException(400, f"{exc}.") from exc
