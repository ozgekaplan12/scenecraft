"""Publishing: provider interface and shared types.

Providers (YouTube, LinkedIn, Instagram) talk to a platform's API with an access token. Nothing here sends anything
by itself: the only caller of ``Provider.publish`` is ``service.Publisher.publish``, which refuses to run without a
matching ``Confirmation`` (what the user saw in the confirmation dialog).
"""
from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable

import httpx

# Tests set this to an ``httpx.MockTransport`` so provider code runs without any network access.
TRANSPORT: httpx.AsyncBaseTransport | None = None


def new_client(timeout: float = 60.0) -> httpx.AsyncClient:
    return httpx.AsyncClient(transport=TRANSPORT, timeout=timeout, follow_redirects=False)


class PublishError(RuntimeError):
    """Publishing failed or is not allowed (message is user-facing and never contains a token or secret)."""


class NeedsReconnect(PublishError):
    """The account's token is missing or expired and cannot be refreshed: connect the account again."""


@dataclass
class OAuthSpec:
    auth_url: str
    token_url: str
    scopes: list[str]
    pkce: bool = True                       # Google supports PKCE; LinkedIn and Facebook login do not need it
    extra_auth_params: dict[str, str] = field(default_factory=dict)
    scope_sep: str = " "


@dataclass
class Token:
    access_token: str
    refresh_token: str = ""
    expires_at: float = 0.0                 # unix seconds; 0 = unknown / does not expire
    scope: str = ""
    account: str = ""                       # display name of the connected account (not a secret)
    extra: dict[str, Any] = field(default_factory=dict)  # provider data, e.g. the Instagram user id

    def expired(self, now: float, margin: float = 60.0) -> bool:
        return bool(self.expires_at) and self.expires_at - margin <= now


@dataclass
class PublishRequest:
    video: Path
    title: str
    description: str = ""
    tags: list[str] = field(default_factory=list)
    visibility: str = ""                    # one of the provider's ``visibilities`` keys
    language: str = ""                      # language code of the narration (for platforms that take it)
    subtitles: Path | None = None
    public_url: str = ""                    # Instagram only: where the platform can download the video from


@dataclass
class PublishResult:
    id: str
    url: str = ""
    note: str = ""


@dataclass(frozen=True)
class Confirmation:
    """What the user approved in the confirmation dialog. Built only by the UI after the click."""
    provider_id: str
    account: str
    visibility: str


Progress = Callable[[str], None]


class Provider(ABC):
    id: str = ""
    label: str = ""
    spec: OAuthSpec
    visibilities: dict[str, str] = {}       # key -> English label; the first one is the safest and is the default
    supports_subtitles: bool = False
    needs_public_url: bool = False
    limits: str = ""                        # shown in the UI so nobody is surprised by a platform rule
    setup_hint: str = ""                    # how to create the OAuth client (shown next to the client id field)

    @property
    def default_visibility(self) -> str:
        return next(iter(self.visibilities))

    def refresh_request(self, token: Token, client_id: str, client_secret: str) -> dict[str, str]:
        """Form body for the token-refresh call. Default: the standard OAuth2 ``refresh_token`` grant."""
        return {"grant_type": "refresh_token", "refresh_token": token.refresh_token,
                "client_id": client_id, "client_secret": client_secret}

    def can_refresh(self, token: Token) -> bool:
        return bool(token.refresh_token)

    @abstractmethod
    async def account_name(self, client: httpx.AsyncClient, token: Token) -> str:
        """Human-readable account the token publishes to (channel / profile / username)."""

    async def after_connect(self, client: httpx.AsyncClient, token: Token, client_id: str, client_secret: str) -> Token:
        """Hook after the first token exchange (e.g. exchange for a long-lived token). Default: unchanged."""
        return token

    @abstractmethod
    async def publish(self, client: httpx.AsyncClient, token: Token, req: PublishRequest,
                      progress: Progress) -> PublishResult:
        ...


def http_error(resp: httpx.Response, *secrets_: str) -> PublishError:
    """A short, safe error from a failed API response (status + the platform's message, secrets scrubbed)."""
    msg = ""
    try:
        data = resp.json()
        if isinstance(data, dict):
            err = data.get("error")
            if isinstance(err, dict):
                msg = str(err.get("message") or err.get("status") or "")
            elif err:
                msg = str(data.get("error_description") or err)
            else:
                msg = str(data.get("message") or "")
    except ValueError:
        pass
    msg = msg or resp.reason_phrase or "request failed"
    for s in secrets_:
        if s:
            msg = msg.replace(s, "[removed]")
    return PublishError(f"HTTP {resp.status_code}: {msg[:200]}")


async def token_request(client: httpx.AsyncClient, provider: Provider, data: dict[str, str], client_secret: str,
                        now: float, old: Token | None = None) -> Token:
    """POST to the provider's token endpoint and turn the answer into a Token (keeps the old refresh token/account)."""
    try:
        resp = await client.post(provider.spec.token_url, data=data, headers={"Accept": "application/json"})
    except httpx.HTTPError as exc:
        raise PublishError(f"Could not reach {provider.label}: {type(exc).__name__}") from None
    if resp.status_code >= 400:
        raise http_error(resp, client_secret, data.get("code", ""), data.get("refresh_token", ""),
                         data.get("fb_exchange_token", ""))
    try:
        d = resp.json()
        access = d["access_token"]
    except (ValueError, KeyError, TypeError):
        raise PublishError(f"{provider.label} returned an unexpected token response.") from None
    expires_in = float(d.get("expires_in") or 0)
    return Token(
        access_token=access,
        refresh_token=d.get("refresh_token") or (old.refresh_token if old else ""),
        expires_at=now + expires_in if expires_in else 0.0,
        scope=d.get("scope") or (old.scope if old else ""),
        account=old.account if old else "",
        extra=dict(old.extra) if old else {},
    )
