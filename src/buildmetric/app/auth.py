"""Sign-in, sessions and roles for the web app (M10e).

Off by default: ``buildmetric serve`` on this computer needs no sign-in, and then answers only
this computer. With sign-in required (``--auth``; always on an address other computers reach),
every ``/api`` route needs a signed-in user whose role allows what the route does, and a user
who is not an owner sees only the projects and estimates an owner gave them access to. An
estimate opens only for a user who may open the estimate and every one of its blocks.

Kept in the documents store under ``auth/``, never inside a project or an estimate:

- ``auth/users/<login>.json``: the account (display name, role, active, password hash);
- ``auth/sessions/<sha256 of the token>.json``: one signed-in browser. The cookie holds a random
  token; the store keeps only its hash, so a copy of the data signs nobody in;
- ``auth/access/projects/<pid>.json``, ``auth/access/estimates/<eid>.json``: who may open it;
- ``auth/audit.jsonl``: sign-ins, failed sign-ins, and changes to users and access.

Passwords are hashed with scrypt (``hashlib``) and a random salt each; the setting is stored
with the hash, so it can be raised later (a password is hashed again at its next sign-in).
Only the standard library is used.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import ipaddress
import json
import os
import re
import secrets
import threading
from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

import anyio
from fastapi import Depends, HTTPException, Request
from starlette.datastructures import Headers
from starlette.responses import JSONResponse
from starlette.types import ASGIApp, Receive, Scope, Send

from buildmetric.app.objects import ObjectStore
from buildmetric.app.store import ACTOR, NotFound

COOKIE = "bm_session"
ROLES = ("owner", "estimator", "reviewer")
LOGIN_RE = re.compile(r"[a-z0-9][a-z0-9._-]{1,39}")
PASSWORD_MIN = 10
PASSWORD_MAX = 256
NAME_MAX = 80

#: A session ends after this long without a request, and after LIFETIME in any case.
IDLE = timedelta(hours=12)
LIFETIME = timedelta(days=7)
#: How often a session's "last seen" is written (not on every request).
TOUCH_EVERY = timedelta(minutes=10)

#: Failed sign-ins: this many for one login within WINDOW lock that login for WINDOW; this many
#: from one address within WINDOW refuse that address for WINDOW.
FAILURES_PER_LOGIN = 5
FAILURES_PER_ADDRESS = 20
WINDOW = timedelta(minutes=15)

#: The Host names (port left out) a browser on this computer opens the app at. A page of another
#: site that renames itself to this computer (DNS rebinding) is refused by its Host.
LOCAL_HOSTS: frozenset[str] = frozenset({"localhost", "127.0.0.1", "::1"})
#: Clients taken as this computer besides loopback addresses: none in the app (the tests add
#: Starlette's test client, as Django's test runner adds its "testserver").
LOCAL_CLIENTS: frozenset[str] = frozenset()

SIGN_IN = "Sign in first."
SIGN_IN_OFF = "Sign-in is off: start BuildMetric with --auth to use accounts."
BLOCKS_REFUSED = "This estimate includes projects you cannot open; ask an owner."


@dataclass(frozen=True)
class Scrypt:
    n: int
    r: int
    p: int


#: OWASP's scrypt setting with 32 MiB a hash, as strong as its N=2^17, p=1 minimum (about 1 s).
RECOMMENDED = Scrypt(n=2**15, r=8, p=3)
#: The setting new hashes are made with (the tests use a cheaper one).
SCRYPT = RECOMMENDED

# -- what each role may do ---------------------------------------------------------------------

_ALL = frozenset(ROLES)
_MEASURE = frozenset({"owner", "estimator"})
_CHECK = frozenset({"owner", "reviewer"})
_OWNER = frozenset({"owner"})

#: The roles that may do each action. A "project." action needs access to the route's {pid}, an
#: "estimate." action access to its {eid} and to every block's project ("create" needs neither).
PERMISSIONS: dict[str, frozenset[str]] = {
    "signed_in": _ALL,
    "project.create": _MEASURE,
    "project.read": _ALL,
    "project.edit": _MEASURE,
    "project.ai": _MEASURE,
    "project.ai_consent": _OWNER,
    "project.verify": _CHECK,
    "project.confirm": _CHECK,
    "project.baseline": _MEASURE,
    "estimate.create": _MEASURE,
    "estimate.read": _ALL,
    "estimate.edit": _MEASURE,
    "estimate.baseline": _MEASURE,
    "users": _OWNER,
    "settings": _OWNER,
}
_WHAT = {
    "signed_in": "use BuildMetric",
    "project.create": "create projects",
    "project.read": "open projects",
    "project.edit": "change projects",
    "project.ai": "ask the AI helper",
    "project.ai_consent": "allow or withdraw AI for a project",
    "project.verify": "verify lines",
    "project.confirm": "confirm or withdraw a rule set",
    "project.baseline": "freeze baselines",
    "estimate.create": "create estimates",
    "estimate.read": "open estimates",
    "estimate.edit": "change estimates",
    "estimate.baseline": "freeze baselines",
    "users": "manage users",
    "settings": "change the settings",
}
#: Routes anyone may call before signing in: sign-in, notices, and health probes.
PUBLIC = "public"
HEALTH_PATHS = frozenset({"/healthz", "/readyz"})
PUBLIC_PATHS = frozenset(
    {"/api/auth/session", "/api/auth/login", "/api/auth/logout", "/api/about", *HEALTH_PATHS}
)
PUBLIC_PREFIXES = ("/api/about/licences/",)

ENV_BOOTSTRAP_OWNER = "BUILDMETRIC_BOOTSTRAP_OWNER"
ENV_BOOTSTRAP_PASSWORD = "BUILDMETRIC_BOOTSTRAP_OWNER_PASSWORD"
ENV_BOOTSTRAP_PASSWORD_FILE = "BUILDMETRIC_BOOTSTRAP_OWNER_PASSWORD_FILE"
#: Placeholders in the published example settings (deploy/demo/.env.example) start with this; a
#: bootstrap password containing it is refused.
BOOTSTRAP_PLACEHOLDER = "REPLACE"


def is_public(path: str) -> bool:
    return not path.startswith("/api/") or path in PUBLIC_PATHS or path.startswith(PUBLIC_PREFIXES)


def can(role: str) -> list[str]:
    """The actions a role may do (for the app to show only what a user can use)."""
    return sorted(action for action, roles in PERMISSIONS.items() if role in roles)


# -- passwords ---------------------------------------------------------------------------------

_HASHING = threading.Lock()


def _b64(data: bytes) -> str:
    return base64.b64encode(data).decode("ascii")


def _derive(password: str, salt: bytes, setting: Scrypt) -> bytes:
    # One at a time: each takes 32 MiB and most of a second.
    with _HASHING:
        return hashlib.scrypt(
            password.encode("utf-8"),
            salt=salt,
            n=setting.n,
            r=setting.r,
            p=setting.p,
            maxmem=256 * setting.r * setting.n + (1 << 20),
            dklen=32,
        )


def hash_password(password: str, setting: Scrypt | None = None) -> dict[str, Any]:
    setting = setting or SCRYPT
    salt = secrets.token_bytes(16)
    return {
        "scheme": "scrypt",
        "n": setting.n,
        "r": setting.r,
        "p": setting.p,
        "salt": _b64(salt),
        "hash": _b64(_derive(password, salt, setting)),
    }


def password_matches(password: str, stored: dict[str, Any]) -> bool:
    """Whether ``password`` is the one ``stored`` was made from (compared in constant time)."""
    try:
        if stored["scheme"] != "scrypt":
            return False
        setting = Scrypt(int(stored["n"]), int(stored["r"]), int(stored["p"]))
        salt = base64.b64decode(stored["salt"], validate=True)
        expected = base64.b64decode(stored["hash"], validate=True)
    except (KeyError, TypeError, ValueError):
        return False
    return hmac.compare_digest(_derive(password, salt, setting), expected)


def _setting_of(stored: dict[str, Any]) -> Scrypt | None:
    try:
        return Scrypt(int(stored["n"]), int(stored["r"]), int(stored["p"]))
    except (KeyError, TypeError, ValueError):
        return None


def password_problem(login: str, password: str) -> str | None:
    """Why a new password cannot be used; None when it can. Length only: no rules of letters
    and digits, which make passwords weaker, not stronger (NIST SP 800-63B)."""
    if len(password) < PASSWORD_MIN:
        return f"a password needs at least {PASSWORD_MIN} characters"
    if len(password) > PASSWORD_MAX:
        return f"a password has at most {PASSWORD_MAX} characters"
    if password.strip().lower() == login.lower():
        return "a password must not be the login"
    return None


# -- accounts, sessions and access -------------------------------------------------------------


class AuthError(ValueError):
    """A change to users or access that cannot be made; the message says why."""


def normal_login(login: str) -> str:
    """A login as stored: lower case. AuthError when it is not one."""
    value = login.strip().lower()
    if not LOGIN_RE.fullmatch(value):
        raise AuthError(
            "a login is 2-40 lower-case letters, digits, '.', '_' or '-', starting with a letter "
            "or a digit"
        )
    return value


def public(record: dict[str, Any]) -> dict[str, Any]:
    """An account without its password hash."""
    keys = ("login", "name", "role", "active", "created", "created_by", "last_sign_in")
    return {key: record.get(key) for key in keys}


KINDS = ("projects", "estimates")


class Accounts:
    """Users, sessions and access, in a documents store (``Store.docs``)."""

    def __init__(self, docs: ObjectStore, *, clock: Callable[[], datetime] | None = None):
        self.docs = docs
        self.clock = clock or (lambda: datetime.now(UTC))
        #: Held by whatever reads an account, a session or who may open something, and writes it
        #: back. Hashing a password takes most of a second and stays outside: what was read before
        #: it is looked at again within (``_as_checked``). It is a lock of this server's: a
        #: command that changes an account at that very moment (``buildmetric user``) is not seen.
        self._lock = threading.RLock()
        self._dummy: dict[str, Any] | None = None

    def _now(self) -> datetime:
        return self.clock().replace(microsecond=0)

    # -- users

    def user(self, login: str) -> dict[str, Any] | None:
        """The stored account, password hash included; None when there is none."""
        if not isinstance(login, str) or not LOGIN_RE.fullmatch(login):
            return None
        raw = self.docs.get(f"auth/users/{login}.json")
        return None if raw is None else json.loads(raw)

    def _need(self, login: str) -> dict[str, Any]:
        found = self.user(login)
        if found is None:
            raise NotFound(f"user {login}")
        return found

    def _put_user(self, record: dict[str, Any]) -> None:
        self.docs.put(f"auth/users/{record['login']}.json", _json(record))

    def users(self) -> list[dict[str, Any]]:
        out = []
        for info in self.docs.files("auth/users"):
            found = self.user(info.name.removesuffix(".json"))
            if found is not None:
                out.append(public(found))
        return out

    def active_owners(self) -> list[str]:
        return [u["login"] for u in self.users() if u["role"] == "owner" and u["active"]]

    def add_user(
        self, login: str, *, name: str, role: str, password: str, by: str
    ) -> dict[str, Any]:
        login = normal_login(login)
        name = _display_name(name)
        if role not in ROLES:
            raise AuthError(f"a role is one of {', '.join(ROLES)}")
        problem = password_problem(login, password)
        if problem:
            raise AuthError(problem)
        now = self._now().isoformat()
        record = {
            "login": login,
            "name": name,
            "role": role,
            "active": True,
            "created": now,
            "created_by": by,
            "password": hash_password(password),
            "password_changed": now,
            "last_sign_in": None,
        }
        if not self.docs.create(f"auth/users/{login}.json", _json(record)):
            raise AuthError(f"the login {login} is taken")
        self.log("user added", login, by=by, role=role)
        return public(record)

    def update_user(
        self,
        login: str,
        *,
        by: str,
        name: str | None = None,
        role: str | None = None,
        active: bool | None = None,
        password: str | None = None,
    ) -> dict[str, Any]:
        """Changes an account. A new password, or disabling, signs the user out everywhere. The
        last active owner cannot be disabled or made another role."""
        if role is not None and role not in ROLES:
            raise AuthError(f"a role is one of {', '.join(ROLES)}")
        new_hash = None if password is None else _new_hash(login, password)
        return self._update(login, by=by, name=name, role=role, active=active, new_hash=new_hash)

    def _update(
        self,
        login: str,
        *,
        by: str,
        name: str | None = None,
        role: str | None = None,
        active: bool | None = None,
        new_hash: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        with self._lock:
            record = self._need(login)
            leaves = record["role"] == "owner" and record["active"]
            leaves = leaves and ((role is not None and role != "owner") or active is False)
            if leaves and self.active_owners() == [login]:
                raise AuthError("this is the last active owner: make another user an owner first")
            changes = []
            if name is not None and _display_name(name) != record["name"]:
                record["name"] = _display_name(name)
                changes.append(f"name {record['name']}")
            if role is not None and role != record["role"]:
                changes.append(f"role {record['role']} -> {role}")
                record["role"] = role
            if active is not None and active != record["active"]:
                record["active"] = active
                changes.append("enabled" if active else "disabled")
            if new_hash is not None:
                record["password"] = new_hash
                record["password_changed"] = self._now().isoformat()
                changes.append("password set")
            self._put_user(record)
            if new_hash is not None or active is False:
                self.end_sessions(login)
        if changes:
            self.log("user changed", login, by=by, changes=changes)
        return public(record)

    def check_password(self, login: str, password: str) -> dict[str, Any] | None:
        """The active account whose password this is; None otherwise. An unknown login is
        checked against a stand-in hash, so it takes as long as a known one."""
        record = self.user(login.strip().lower()) if isinstance(login, str) else None
        stored = record["password"] if record else self._stand_in()
        if not password_matches(password, stored) or record is None or not record["active"]:
            return None
        return record

    def _as_checked(self, checked: dict[str, Any]) -> dict[str, Any] | None:
        """The account as it is now, if it is active and its password the one checked: it may have
        been disabled, or its password reset, while the check took its time. Within the lock."""
        now = self.user(checked["login"])
        if now is None or not now["active"] or now["password"] != checked["password"]:
            return None
        return now

    def sign_in(self, login: str, password: str) -> tuple[dict[str, Any], str] | None:
        """``check_password``, then the sign-in recorded (and the password hashed again when it
        was hashed with another setting than SCRYPT) and a session begun: the account and the
        session's token. An account disabled meanwhile, or whose password was reset, is not signed
        in, and nothing an owner changed is written over."""
        for _ in range(3):  # checked again when the account changed: against what it is now
            checked = self.check_password(login, password)
            if checked is None:
                return None
            again = hash_password(password) if _setting_of(checked["password"]) != SCRYPT else None
            with self._lock:
                record = self._as_checked(checked)
                if record is None:
                    continue
                if again is not None:
                    record["password"] = again
                record["last_sign_in"] = self._now().isoformat()
                self._put_user(record)
                return record, self.start_session(record["login"])
        return None

    def change_password(self, login: str, current: str, new: str) -> str | None:
        """A user's own new password: every session of theirs ends, and the token of a new one is
        returned. None when ``current`` is not the password (any more)."""
        checked = self.check_password(login, current)
        if checked is None:
            return None
        new_hash = _new_hash(login, new)
        with self._lock:
            if self._as_checked(checked) is None:
                return None
            self._update(login, by=login, new_hash=new_hash)
            return self.start_session(login)

    def _stand_in(self) -> dict[str, Any]:
        if self._dummy is None or _setting_of(self._dummy) != SCRYPT:
            self._dummy = hash_password(secrets.token_urlsafe(16))
        return self._dummy

    # -- sessions

    @staticmethod
    def _session_key(token: str) -> str:
        return f"auth/sessions/{hashlib.sha256(token.encode('utf-8')).hexdigest()}.json"

    def start_session(self, login: str) -> str:
        """A new session; the token goes in the cookie and is not kept."""
        self._sweep()
        token = secrets.token_urlsafe(32)
        now = self._now().isoformat()
        self.docs.put(
            self._session_key(token), _json({"login": login, "created": now, "seen": now})
        )
        return token

    def session_user(self, token: str | None) -> dict[str, Any] | None:
        """The active account a session token is for; None when it is not a live session."""
        if not token or len(token) > 100:
            return None
        key = self._session_key(token)
        raw = self.docs.get(key)
        if raw is None:
            return None
        session = json.loads(raw)
        now = self._now()
        if self._expired(session, now):
            self.docs.delete(key)
            return None
        record = self.user(session["login"])
        if record is None or not record["active"]:
            self.docs.delete(key)
            return None
        if now - datetime.fromisoformat(session["seen"]) >= TOUCH_EVERY:
            session["seen"] = now.isoformat()
            with self._lock:
                if self.docs.get(key) is not None:  # ended meanwhile: it stays ended
                    self.docs.put(key, _json(session))
        return public(record)

    @staticmethod
    def _expired(session: dict[str, Any], now: datetime) -> bool:
        created = datetime.fromisoformat(session["created"])
        seen = datetime.fromisoformat(session["seen"])
        return now - created >= LIFETIME or now - seen >= IDLE

    def end_session(self, token: str | None) -> str | None:
        """Ends a session; the login it was for, if it was one."""
        if not token or len(token) > 100:
            return None
        key = self._session_key(token)
        with self._lock:
            raw = self.docs.get(key)
            self.docs.delete(key)
        return None if raw is None else json.loads(raw).get("login")

    def end_sessions(self, login: str, *, keep: str | None = None) -> None:
        """Ends every session of a user (``keep``: a token to leave signed in)."""
        kept = self._session_key(keep).rsplit("/", 1)[1] if keep else None
        with self._lock:
            for info in self.docs.files("auth/sessions"):
                raw = self.docs.get(f"auth/sessions/{info.name}")
                if raw is not None and info.name != kept and json.loads(raw).get("login") == login:
                    self.docs.delete(f"auth/sessions/{info.name}")

    def _sweep(self) -> None:
        now = self._now()
        for info in self.docs.files("auth/sessions"):
            raw = self.docs.get(f"auth/sessions/{info.name}")
            if raw is not None and self._expired(json.loads(raw), now):
                self.docs.delete(f"auth/sessions/{info.name}")

    # -- access

    def members(self, kind: str, rid: str) -> list[str]:
        raw = self.docs.get(_access_key(kind, rid))
        return [] if raw is None else list(json.loads(raw).get("members", []))

    def access(self, kind: str) -> dict[str, list[str]]:
        """Every project (or estimate) that has members: id -> logins."""
        out = {}
        for info in self.docs.files(f"auth/access/{_kind(kind)}"):
            rid = info.name.removesuffix(".json")
            out[rid] = self.members(kind, rid)
        return out

    def granted(self, kind: str, login: str) -> set[str]:
        return {rid for rid, logins in self.access(kind).items() if login in logins}

    def grant(self, kind: str, rid: str, login: str, *, by: str) -> None:
        with self._lock:
            members = self.members(kind, rid)
            if login not in members:
                self.docs.put(_access_key(kind, rid), _json({"members": [*members, login]}))
                self.log("access given", login, by=by, **{kind.removesuffix("s"): rid})

    def revoke(self, kind: str, rid: str, login: str, *, by: str) -> None:
        with self._lock:
            members = self.members(kind, rid)
            if login in members:
                left = [m for m in members if m != login]
                self.docs.put(_access_key(kind, rid), _json({"members": left}))
                self.log("access taken away", login, by=by, **{kind.removesuffix("s"): rid})

    def set_access(self, login: str, kind: str, rids: Iterable[str], *, by: str) -> None:
        """Gives ``login`` access to exactly these projects (or estimates)."""
        wanted = set(rids)
        with self._lock:
            for rid in sorted(self.granted(kind, login) - wanted):
                self.revoke(kind, rid, login, by=by)
            for rid in sorted(wanted):
                self.grant(kind, rid, login, by=by)

    # -- the record of sign-ins and changes

    def log(self, event: str, login: str | None = None, **detail: Any) -> None:
        entry: dict[str, Any] = {"time": self._now().isoformat(), "event": event}
        if login is not None:
            entry["login"] = login
        entry.update(detail)
        line = json.dumps(entry, ensure_ascii=False) + "\n"
        self.docs.append("auth/audit.jsonl", line.encode("utf-8"))

    def audit_log(self, limit: int = 300) -> list[dict[str, Any]]:
        raw = self.docs.get("auth/audit.jsonl")
        if raw is None:
            return []
        lines = raw.decode("utf-8").splitlines()[-limit:]
        return [json.loads(line) for line in reversed(lines) if line.strip()]


def _new_hash(login: str, password: str) -> dict[str, Any]:
    """The hash of a new password, if it may be one (AuthError says why not)."""
    problem = password_problem(login, password)
    if problem:
        raise AuthError(problem)
    return hash_password(password)


def _kind(kind: str) -> str:
    if kind not in KINDS:
        raise ValueError(f"not a kind of access: {kind}")
    return kind


def _access_key(kind: str, rid: str) -> str:
    return f"auth/access/{_kind(kind)}/{rid}.json"


def _display_name(name: str) -> str:
    value = " ".join(name.split())
    if not value or len(value) > NAME_MAX:
        raise AuthError(f"a name is 1-{NAME_MAX} characters")
    return value


def _json(data: Any) -> bytes:
    return json.dumps(data, indent=1, ensure_ascii=False).encode("utf-8")


# -- failed sign-ins -----------------------------------------------------------------------------


class Throttle:
    """Counts failed sign-ins in memory (one server process): too many for one login, or from
    one address, refuse further tries for a while."""

    def __init__(self, clock: Callable[[], datetime] | None = None):
        self.clock = clock or (lambda: datetime.now(UTC))
        self._lock = threading.Lock()
        self._failures: dict[str, list[datetime]] = {}
        self._locked: dict[str, datetime] = {}

    def wait(self, login: str, address: str) -> float:
        """Seconds until ``login`` may try again from ``address`` (0: now)."""
        now = self.clock()
        with self._lock:
            until = [self._locked.get(f"login:{login}"), self._locked.get(f"address:{address}")]
            left = [(u - now).total_seconds() for u in until if u is not None and u > now]
        return max(left, default=0.0)

    def failed(self, login: str, address: str) -> None:
        now = self.clock()
        with self._lock:
            if len(self._failures) > 10_000:
                self._prune(now)
            for key, limit in (
                (f"login:{login}", FAILURES_PER_LOGIN),
                (f"address:{address}", FAILURES_PER_ADDRESS),
            ):
                recent = [t for t in self._failures.get(key, []) if now - t < WINDOW] + [now]
                if len(recent) >= limit:
                    self._locked[key] = now + WINDOW
                    recent = []
                self._failures[key] = recent

    def succeeded(self, login: str) -> None:
        with self._lock:
            self._failures.pop(f"login:{login}", None)

    def _prune(self, now: datetime) -> None:
        for key in [k for k, ts in self._failures.items() if not ts or now - ts[-1] >= WINDOW]:
            del self._failures[key]
        for key in [k for k, until in self._locked.items() if until <= now]:
            del self._locked[key]


# -- who may do what -----------------------------------------------------------------------------


class Gate:
    """Checks each route's action for the signed-in user (``need``). With sign-in off
    (``required`` False) every check passes: the app is one person's, on their computer."""

    def __init__(
        self,
        accounts: Accounts,
        *,
        required: bool,
        estimate_projects: Callable[[str], list[str] | None],
    ):
        self.accounts = accounts
        self.required = required
        #: The projects of an estimate's blocks (None: its file cannot be read).
        self.estimate_projects = estimate_projects

    def check(self, request: Request, action: str) -> None:
        if action == PUBLIC or not self.required:
            return
        user = user_of(request)
        if user is None:
            raise HTTPException(401, SIGN_IN)
        if action.startswith("project.") and action != "project.create":
            pid = request.path_params["pid"]
            if not self.can_open_project(user, pid):
                raise NotFound(f"project {pid}")  # as a project that does not exist
        elif action.startswith("estimate.") and action != "estimate.create":
            self._check_estimate(user, request.path_params["eid"])
        if user["role"] not in PERMISSIONS[action]:
            raise HTTPException(403, f"Your role ({user['role']}) cannot {_WHAT[action]}.")

    def can_open_project(self, user: dict[str, Any] | None, pid: str | None) -> bool:
        """``None``: a project nobody can tell any more, so only who may open every one."""
        if not self.required or (user is not None and user["role"] == "owner"):
            return True
        if user is None or pid is None:
            return False
        return user["login"] in self.accounts.members("projects", pid)

    def _check_estimate(self, user: dict[str, Any], eid: str) -> None:
        if user["role"] == "owner":
            return
        if user["login"] not in self.accounts.members("estimates", eid):
            raise NotFound(f"estimate {eid}")  # as an estimate that does not exist
        projects = self.estimate_projects(eid)
        if projects is None:
            raise HTTPException(
                403, "This estimate's file cannot be read to check who may open it; ask an owner."
            )
        if not all(self.can_open_project(user, pid) for pid in projects):
            raise HTTPException(403, BLOCKS_REFUSED)

    def visible(
        self, request: Request, kind: str, metas: list[dict[str, Any]]
    ) -> list[dict[str, Any]]:
        """The projects (or estimates) of a list the user may see."""
        user = user_of(request)
        if not self.required or (user is not None and user["role"] == "owner"):
            return metas
        if user is None:
            return []
        granted = self.accounts.granted(kind, user["login"])
        return [meta for meta in metas if meta["id"] in granted]


def user_of(request: Request) -> dict[str, Any] | None:
    """The signed-in user of a request (None with sign-in off)."""
    return getattr(request.state, "user", None)


def need(action: str) -> Any:
    """The dependency every ``/api`` route declares: what it does (a key of PERMISSIONS, or
    PUBLIC). ``tests/test_auth.py`` fails when a route declares none."""
    if action != PUBLIC and action not in PERMISSIONS:
        raise ValueError(f"not an action: {action}")

    def check(request: Request) -> None:
        request.app.state.gate.check(request, action)

    check.action = action  # type: ignore[attr-defined]
    return Depends(check)


def session_view(gate: Gate, user: dict[str, Any] | None) -> dict[str, Any]:
    if not gate.required:
        return {"auth": "off"}
    if user is None:
        return {"auth": "required", "user": None}
    who = {key: user[key] for key in ("login", "name", "role")}
    return {"auth": "required", "user": who, "can": can(user["role"])}


# -- the guard in front of every request ---------------------------------------------------------

SAFE_METHODS = frozenset({"GET", "HEAD", "OPTIONS"})


class Guard:
    """In front of the app, in both modes: refuses a Host the app was not started for and a
    request that changes something sent by a page of another site. With sign-in off it answers
    only this computer; with sign-in on it finds the session of the request (the cookie) and
    refuses ``/api`` routes but the public ones without one."""

    def __init__(
        self,
        app: ASGIApp,
        *,
        gate: Gate,
        hosts: frozenset[str] | None,
        local_clients: frozenset[str] = frozenset(),
    ):
        self.app = app
        self.gate = gate
        self.hosts = hosts
        self.local_clients = local_clients

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        headers = Headers(scope=scope)
        refusal = self._refusal(scope, headers)
        if refusal is not None:
            await refusal(scope, receive, send)
            return
        user = None
        if self.gate.required:
            token = Request(scope).cookies.get(COOKIE)
            if token:
                user = await anyio.to_thread.run_sync(self.gate.accounts.session_user, token)
            if user is None and not is_public(scope["path"]):
                await JSONResponse({"detail": SIGN_IN}, 401)(scope, receive, send)
                return
        scope.setdefault("state", {})["user"] = user
        mark = ACTOR.set(user["login"] if user else None)
        try:
            await self.app(scope, receive, send)
        finally:
            ACTOR.reset(mark)

    def _refusal(self, scope: Scope, headers: Headers) -> JSONResponse | None:
        is_health = scope["path"] in HEALTH_PATHS and scope["method"] in ("GET", "HEAD")
        if (
            not is_health
            and self.hosts is not None
            and not host_allowed(headers.get("host", ""), self.hosts)
        ):
            return JSONResponse(
                {"detail": "BuildMetric was not started for this address (see --allowed-host)."},
                400,
            )
        if not self.gate.required:
            client = scope.get("client")
            if not client or not is_local_client(client[0], self.local_clients):
                return JSONResponse(
                    {
                        "detail": "Sign-in is off, so only this computer can use BuildMetric: "
                        "start it with --auth to let others sign in."
                    },
                    403,
                )
        if scope["method"] not in SAFE_METHODS and not same_origin(headers):
            return JSONResponse({"detail": "A request from another site was refused."}, 403)
        return None


_DNS_LABEL_RE = re.compile(r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?")
_DNS_NAME_RE = re.compile(
    r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?(?:\.[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?)*"
)


def host_name(value: str) -> str:
    """The host of a Host header, lower case, without the port: "[::1]:8765" -> "::1"."""
    value = value.strip().lower()
    if value.startswith("["):
        end = value.find("]")
        return value[1:end] if end > 0 else value
    if value.count(":") == 1:
        value = value.split(":", 1)[0]
    return value.rstrip(".")


def normalize_allowed_host(value: str) -> str:
    """Normalizes an allowed host entry or suffix (``*.example.com`` -> ``.example.com``)."""
    text = value.strip().lower()
    if text.startswith("*."):
        return "." + host_name(text[2:])
    if text.startswith("."):
        return "." + host_name(text[1:])
    return host_name(text)


def host_pattern_problem(value: str) -> str | None:
    """Why an ``--allowed-host`` entry cannot be used; None when valid."""
    text = value.strip().lower()
    if not text:
        return "an empty --allowed-host entry is not allowed"
    norm = normalize_allowed_host(text)
    if "*" in norm or not norm:
        return (
            f"invalid --allowed-host {value!r}: wildcards are allowed only as a leading domain "
            "suffix such as .trycloudflare.com or *.trycloudflare.com"
        )
    if norm.startswith("."):
        labels = norm[1:].split(".")
        if len(labels) < 2 or any(not _DNS_LABEL_RE.fullmatch(lbl) for lbl in labels):
            return (
                f"invalid --allowed-host suffix {value!r}: name at least two domain labels, e.g. "
                ".trycloudflare.com"
            )
    return None


def host_allowed(host_header: str, allowed: frozenset[str]) -> bool:
    """Whether ``host_header`` matches an exact name or ``.suffix`` pattern in ``allowed``."""
    name = host_name(host_header)
    if not name:
        return False
    if name in allowed:
        return True
    for entry in allowed:
        if entry.startswith(".") and len(entry) > 1 and name.endswith(entry):
            sub = name[: -len(entry)]
            if sub and _DNS_NAME_RE.fullmatch(sub):
                return True
    return False


def bootstrap_owner(accounts: Accounts, *, login: str, password: str | None = None) -> str | None:
    """Creates an initial active owner only when no active owner exists yet. Never alters an
    existing user; raises ``AuthError`` if ``login`` already exists and is not an active owner or
    if bootstrap is needed without a valid password. Returns the created login, or None when an
    active owner already exists."""
    clean = normal_login(login)
    with accounts._lock:
        existing = accounts.user(clean)
        if existing is not None:
            if existing["role"] == "owner" and existing["active"]:
                return None
            state = "active" if existing["active"] else "disabled"
            raise AuthError(
                f"{ENV_BOOTSTRAP_OWNER} {clean!r} already exists as {state} {existing['role']}"
            )
        if accounts.active_owners():
            return None
        if not password:
            raise AuthError(
                f"{ENV_BOOTSTRAP_OWNER} needs {ENV_BOOTSTRAP_PASSWORD} or "
                f"{ENV_BOOTSTRAP_PASSWORD_FILE} when no active owner exists"
            )
        if BOOTSTRAP_PLACEHOLDER in password:
            # The example settings are public: a placeholder left in place would be a known
            # password on a server others can reach.
            raise AuthError(
                f"the bootstrap owner's password still holds an example placeholder (it contains "
                f"{BOOTSTRAP_PLACEHOLDER!r}): set a passphrase of your own in "
                f"{ENV_BOOTSTRAP_PASSWORD} or {ENV_BOOTSTRAP_PASSWORD_FILE}"
            )
        try:
            accounts.add_user(clean, name=clean, role="owner", password=password, by="(bootstrap)")
        except AuthError:
            other = accounts.user(clean)
            if other is not None and other["role"] == "owner" and other["active"]:
                return None
            raise
        return clean


def bootstrap_owner_from_env(accounts: Accounts, env: Mapping[str, str] = os.environ) -> str | None:
    """Reads ``BUILDMETRIC_BOOTSTRAP_OWNER`` and its password env var / file, and bootstraps the
    initial owner when needed. Never logs or echoes passwords."""
    raw_login = (env.get(ENV_BOOTSTRAP_OWNER) or "").strip()
    raw_pw = env.get(ENV_BOOTSTRAP_PASSWORD)
    raw_file = (env.get(ENV_BOOTSTRAP_PASSWORD_FILE) or "").strip()
    if raw_pw is not None and raw_pw == "":
        raw_pw = None
    if not raw_login:
        if raw_pw is not None or raw_file:
            raise AuthError(
                f"{ENV_BOOTSTRAP_OWNER} must be set with {ENV_BOOTSTRAP_PASSWORD} or "
                f"{ENV_BOOTSTRAP_PASSWORD_FILE}"
            )
        return None
    if raw_pw is not None and raw_file:
        raise AuthError(f"set {ENV_BOOTSTRAP_PASSWORD} or {ENV_BOOTSTRAP_PASSWORD_FILE}, not both")
    clean = normal_login(raw_login)
    with accounts._lock:
        existing = accounts.user(clean)
        if existing is not None:
            if existing["role"] == "owner" and existing["active"]:
                return None
            state = "active" if existing["active"] else "disabled"
            raise AuthError(
                f"{ENV_BOOTSTRAP_OWNER} {clean!r} already exists as {state} {existing['role']}"
            )
        if accounts.active_owners():
            return None
        password = raw_pw
        if raw_file:
            try:
                password = Path(raw_file).read_text(encoding="utf-8").rstrip("\r\n")
            except OSError as exc:
                raise AuthError(
                    f"cannot read {ENV_BOOTSTRAP_PASSWORD_FILE}: {exc.strerror or exc}"
                ) from exc
        return bootstrap_owner(accounts, login=clean, password=password)


def is_local_client(host: str, extra: frozenset[str] = frozenset()) -> bool:
    if host in extra:
        return True
    try:
        address = ipaddress.ip_address(host)
    except ValueError:
        return False
    if isinstance(address, ipaddress.IPv6Address) and address.ipv4_mapped is not None:
        return address.ipv4_mapped.is_loopback
    return address.is_loopback


def is_loopback_host(host: str) -> bool:
    """Whether an address the server listens on is reachable from this computer only."""
    host = host.strip().lower().strip("[]")
    return host == "localhost" or is_local_client(host)


def same_origin(headers: Headers) -> bool:
    """Whether a browser sent this request from a page of this app. A browser says where a
    request comes from (Origin, or Sec-Fetch-Site, or Referer); a request that says none is not
    a browser's, and a page of another site cannot send one."""
    host = headers.get("host", "").strip().lower()
    origin = headers.get("origin")
    if origin is not None:
        return origin != "null" and urlsplit(origin).netloc.lower() == host
    site = headers.get("sec-fetch-site")
    if site is not None:
        return site in ("same-origin", "none")
    referer = headers.get("referer")
    if referer is not None:
        return urlsplit(referer).netloc.lower() == host
    return True


#: Addresses that listen on every network of the computer: people open it by another name.
WILDCARD_HOSTS = frozenset({"0.0.0.0", "::", ""})


def serve_problems(
    host: str, *, required: bool, accounts: Accounts, allowed_hosts: frozenset[str]
) -> list[str]:
    """Why ``buildmetric serve`` refuses to start: sign-in required with no owner to sign in, an
    address other computers reach without sign-in, every network without the names people open
    BuildMetric at, or an invalid allowed-host pattern."""
    problems = []
    for entry in sorted(allowed_hosts):
        bad = host_pattern_problem(entry)
        if bad:
            problems.append(bad)
    if required and not accounts.active_owners():
        problems.append(
            "sign-in is required but there is no active owner: create one first with "
            "'buildmetric user add LOGIN --role owner --data DIR'"
        )
    if not is_loopback_host(host):
        if not required:
            problems.append(
                f"{host} can be reached from other computers: start with --auth (or "
                "BUILDMETRIC_AUTH=required) so that everyone signs in"
            )
        if host.strip("[]") in WILDCARD_HOSTS and not allowed_hosts:
            problems.append(
                f"{host} listens on every network: name the addresses people will open "
                "BuildMetric at with --allowed-host NAME (or BUILDMETRIC_ALLOWED_HOSTS=a,b)"
            )
    return problems


def served_hosts(host: str, allowed_hosts: frozenset[str]) -> frozenset[str]:
    """The Host names the app answers to: this computer's, the names given, and the address it
    listens on (unless that is every network)."""
    names = LOCAL_HOSTS | {normalize_allowed_host(name) for name in allowed_hosts}
    bare = host.strip().strip("[]").lower()
    if bare not in WILDCARD_HOSTS:
        names |= {bare}
    return frozenset(names)
