"""Sign-in, sessions and users (M10e): the session the app asks for first, signing in and out,
and an owner's accounts with what each may open (``app/auth.py`` holds the rules)."""

from __future__ import annotations

import math
from typing import Annotated, Any, Literal

from fastapi import FastAPI, HTTPException, Query, Request
from fastapi.responses import Response
from pydantic import BaseModel, Field

from buildmetric.app import auth as signin
from buildmetric.app.auth import COOKIE, LIFETIME, PUBLIC, AuthError, need, session_view, user_of
from buildmetric.app.routes.common import estimate_projects
from buildmetric.app.routes.context import Context, by
from buildmetric.app.store import NotFound

Role = Literal["owner", "estimator", "reviewer"]


class SignIn(BaseModel):
    model_config = {"extra": "forbid"}
    login: str = Field(min_length=1, max_length=60)
    password: str = Field(min_length=1, max_length=signin.PASSWORD_MAX)


class NewPassword(BaseModel):
    model_config = {"extra": "forbid"}
    current: str = Field(min_length=1, max_length=signin.PASSWORD_MAX)
    new: str = Field(min_length=1, max_length=signin.PASSWORD_MAX)


class NewUser(BaseModel):
    model_config = {"extra": "forbid"}
    login: str = Field(min_length=1, max_length=60)
    name: str = Field(min_length=1, max_length=signin.NAME_MAX)
    role: Role
    password: str = Field(min_length=1, max_length=signin.PASSWORD_MAX)


class UserChange(BaseModel):
    """What an owner changes of an account; what is left out stays as it is."""

    model_config = {"extra": "forbid"}
    name: str | None = Field(None, min_length=1, max_length=signin.NAME_MAX)
    role: Role | None = None
    active: bool | None = None
    password: str | None = Field(None, min_length=1, max_length=signin.PASSWORD_MAX)


class UserAccess(BaseModel):
    """The projects and estimates a user may open: exactly these, replacing what was given."""

    model_config = {"extra": "forbid"}
    projects: list[str] = Field(max_length=5000)
    estimates: list[str] = Field(max_length=5000)


def register(app: FastAPI, ctx: Context) -> None:
    """The session, signing in and out, and the users."""
    store, gate, accounts, throttle = ctx.store, ctx.gate, ctx.accounts, ctx.throttle
    banner = ctx.banner

    def _session_payload(user: dict[str, Any] | None) -> dict[str, Any]:
        payload = session_view(gate, user)
        if banner is not None:
            payload["demo_banner"] = banner
        return payload

    def signin_on() -> None:
        if not gate.required:
            raise HTTPException(404, signin.SIGN_IN_OFF)

    def set_session_cookie(request: Request, response: Response, token: str) -> None:
        response.set_cookie(
            COOKIE,
            token,
            max_age=int(LIFETIME.total_seconds()),
            path="/",
            httponly=True,
            samesite="lax",
            secure=request.url.scheme == "https",
        )

    @app.get("/api/auth/session", dependencies=[need(PUBLIC)])
    def session(request: Request) -> dict[str, Any]:
        """Whether sign-in is on and who is signed in: the app asks this first."""
        return _session_payload(user_of(request))

    @app.post("/api/auth/login", dependencies=[need(PUBLIC)])
    def sign_in(body: SignIn, request: Request, response: Response) -> dict[str, Any]:
        signin_on()
        login = body.login.strip().lower()
        address = request.client.host if request.client else ""
        wait = throttle.wait(login, address)
        if wait:
            minutes = math.ceil(wait / 60)
            raise HTTPException(429, f"Too many failed sign-ins: try again in {minutes} minute(s).")
        user = accounts.sign_in(login, body.password)
        if user is None:
            throttle.failed(login, address)
            tried = login if signin.LOGIN_RE.fullmatch(login) else None
            accounts.log("sign-in failed", tried, address=address)
            raise HTTPException(401, "The login or the password is wrong.")
        throttle.succeeded(login)
        # Always a new session: a token the browser had before is never carried on.
        accounts.end_session(request.cookies.get(COOKIE))
        set_session_cookie(request, response, accounts.start_session(user["login"]))
        accounts.log("signed in", user["login"], address=address)
        return _session_payload(signin.public(user))

    @app.post("/api/auth/logout", dependencies=[need(PUBLIC)])
    def sign_out(request: Request, response: Response) -> dict[str, Any]:
        if gate.required:
            login = accounts.end_session(request.cookies.get(COOKIE))
            if login is not None:
                accounts.log("signed out", login)
        response.delete_cookie(
            COOKIE, path="/", httponly=True, samesite="lax", secure=request.url.scheme == "https"
        )
        return _session_payload(None)

    @app.post("/api/auth/password", dependencies=[need("signed_in")])
    def change_password(body: NewPassword, request: Request, response: Response) -> dict:
        """A user's own new password; every other session of theirs is signed out."""
        signin_on()
        login = user_of(request)["login"]
        address = request.client.host if request.client else ""
        if throttle.wait(login, address):
            raise HTTPException(429, "Too many failed tries: try again later.")
        if accounts.check_password(login, body.current) is None:
            throttle.failed(login, address)
            raise HTTPException(400, "The current password is wrong.")
        try:
            accounts.update_user(login, by=login, password=body.new)
        except AuthError as exc:
            raise HTTPException(400, str(exc)) from exc
        set_session_cookie(request, response, accounts.start_session(login))
        return {"changed": True}

    # -- users -----------------------------------------------------------------------------

    @app.get("/api/users", dependencies=[need("users")])
    def users() -> dict[str, Any]:
        """Every account (no password hashes), with the projects and estimates it may open, and
        the estimates it may not open after all because a block's project is not given."""
        signin_on()
        projects = {m["id"]: m["name"] for m in store.list_projects()}
        estimates = {m["id"]: m["name"] for m in store.list_estimates()}
        project_access, estimate_access = accounts.access("projects"), accounts.access("estimates")
        out = []
        for user in accounts.users():
            login = user["login"]
            given = {pid for pid, logins in project_access.items() if login in logins}
            mine = sorted(eid for eid, logins in estimate_access.items() if login in logins)
            mine = [eid for eid in mine if eid in estimates]
            incomplete = []
            if user["role"] != "owner":
                for eid in mine:
                    blocks = estimate_projects(store, eid)
                    if blocks is None or not set(blocks) <= given:
                        incomplete.append(eid)
            out.append(
                {
                    **user,
                    "projects": sorted(pid for pid in given if pid in projects),
                    "estimates": mine,
                    "incomplete": incomplete,
                }
            )
        return {
            "users": out,
            "projects": [{"id": k, "name": v} for k, v in projects.items()],
            "estimates": [{"id": k, "name": v} for k, v in estimates.items()],
        }

    @app.post("/api/users", status_code=201, dependencies=[need("users")])
    def add_user(body: NewUser, request: Request) -> dict[str, Any]:
        signin_on()
        try:
            return accounts.add_user(
                body.login, name=body.name, role=body.role, password=body.password, by=by(request)
            )
        except AuthError as exc:
            raise HTTPException(400, str(exc)) from exc

    @app.patch("/api/users/{login}", dependencies=[need("users")])
    def change_user(login: str, body: UserChange, request: Request) -> dict[str, Any]:
        signin_on()
        try:
            return accounts.update_user(login, by=by(request), **body.model_dump(exclude_none=True))
        except AuthError as exc:
            raise HTTPException(400, str(exc)) from exc

    @app.put("/api/users/{login}/access", dependencies=[need("users")])
    def set_access(login: str, body: UserAccess, request: Request) -> dict[str, Any]:
        """The projects and estimates a user may open, exactly (an owner opens all)."""
        signin_on()
        if accounts.user(login) is None:
            raise NotFound(f"user {login}")
        known_projects = {m["id"] for m in store.list_projects()}
        known_estimates = {m["id"] for m in store.list_estimates()}
        unknown = [f"project {pid} not found" for pid in body.projects if pid not in known_projects]
        unknown += [
            f"estimate {eid} not found" for eid in body.estimates if eid not in known_estimates
        ]
        if unknown:
            raise HTTPException(422, {"message": "access not changed", "problems": unknown})
        accounts.set_access(login, "projects", body.projects, by=by(request))
        accounts.set_access(login, "estimates", body.estimates, by=by(request))
        return users()

    @app.get("/api/users/activity", dependencies=[need("users")])
    def users_activity(
        limit: Annotated[int, Query(ge=1, le=2000)] = 300,
    ) -> list[dict[str, Any]]:
        """Sign-ins, failed sign-ins and changes to users and access, newest first."""
        signin_on()
        return accounts.audit_log(limit)
