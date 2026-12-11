"""OAuth for the publishing accounts: the user's own client id/secret, a loopback redirect to Scenecraft itself, token refresh.

Everything secret (client id/secret, tokens) lives in the OS keyring under ``publish:<provider>:client|token``.
Nothing here writes a secret to a file or a log, and error messages never contain one.
"""
from __future__ import annotations

import base64
import hashlib
import json
import secrets as rand
import time
from dataclasses import dataclass
from typing import Callable
from urllib.parse import urlencode

from scenecraft.core import secrets as keystore
from scenecraft.core.publish import base
from scenecraft.core.publish.base import NeedsReconnect, Provider, PublishError, Token

CALLBACK_PATH = "/oauth/callback"
PENDING_TTL = 600.0   # seconds a sign-in may take before its state is forgotten


def redirect_uri(port: int) -> str:
    return f"http://127.0.0.1:{port}{CALLBACK_PATH}"


def _client_ref(pid: str) -> str:
    return f"publish:{pid}:client"


def _token_ref(pid: str) -> str:
    return f"publish:{pid}:token"


class ConnectionStore:
    """Client credentials and tokens per provider, in the OS keyring."""

    def client(self, pid: str) -> tuple[str, str] | None:
        raw = keystore.get_secret(_client_ref(pid))
        if not raw:
            return None
        try:
            d = json.loads(raw)
            return d["client_id"], d["client_secret"]
        except (ValueError, KeyError):
            return None

    def set_client(self, pid: str, client_id: str, client_secret: str) -> None:
        client_id, client_secret = client_id.strip(), client_secret.strip()
        if not client_id or not client_secret:
            raise PublishError("Enter both the client id and the client secret.")
        keystore.set_secret(_client_ref(pid), json.dumps({"client_id": client_id, "client_secret": client_secret}))

    def token(self, pid: str) -> Token | None:
        raw = keystore.get_secret(_token_ref(pid))
        if not raw:
            return None
        try:
            d = json.loads(raw)
            return Token(d["access_token"], d.get("refresh_token", ""), float(d.get("expires_at", 0)),
                         d.get("scope", ""), d.get("account", ""), d.get("extra") or {})
        except (ValueError, KeyError, TypeError):
            return None

    def save_token(self, pid: str, t: Token) -> None:
        keystore.set_secret(_token_ref(pid), json.dumps({
            "access_token": t.access_token, "refresh_token": t.refresh_token, "expires_at": t.expires_at,
            "scope": t.scope, "account": t.account, "extra": t.extra}))

    def disconnect(self, pid: str) -> None:
        """Forget the signed-in account; the client id/secret stay so the user can connect again."""
        keystore.delete_secret(_token_ref(pid))

    def forget(self, pid: str) -> None:
        keystore.delete_secret(_token_ref(pid))
        keystore.delete_secret(_client_ref(pid))

    def status(self, pid: str) -> str:
        """'not_configured' (no client yet) | 'configured' (client, not signed in) | 'connected'."""
        if self.token(pid):
            return "connected"
        return "configured" if self.client(pid) else "not_configured"


def _pkce() -> tuple[str, str]:
    verifier = rand.token_urlsafe(64)
    challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).rstrip(b"=").decode()
    return verifier, challenge


@dataclass
class _Pending:
    provider_id: str
    verifier: str
    created: float


class OAuthFlow:
    """Authorization-code flow with a loopback redirect to Scenecraft's own ``/oauth/callback`` page."""

    def __init__(self, store: ConnectionStore, redirect: str, now: Callable[[], float] = time.time):
        self.store = store
        self.redirect = redirect
        self.now = now
        self._pending: dict[str, _Pending] = {}

    def start(self, provider: Provider) -> str:
        """The URL to open in the browser. Remembers a one-time ``state`` for the callback."""
        creds = self.store.client(provider.id)
        if not creds:
            raise PublishError(f"Enter the {provider.label} client id and secret first.")
        self._purge()
        state = rand.token_urlsafe(24)
        verifier, challenge = _pkce()
        self._pending[state] = _Pending(provider.id, verifier, self.now())
        s = provider.spec
        params = {"response_type": "code", "client_id": creds[0], "redirect_uri": self.redirect,
                  "scope": s.scope_sep.join(s.scopes), "state": state, **s.extra_auth_params}
        if s.pkce:
            params.update(code_challenge=challenge, code_challenge_method="S256")
        return s.auth_url + ("&" if "?" in s.auth_url else "?") + urlencode(params)

    def _purge(self) -> None:
        cutoff = self.now() - PENDING_TTL
        for k in [k for k, v in self._pending.items() if v.created < cutoff]:
            del self._pending[k]

    def pending_provider(self, state: str) -> str | None:
        p = self._pending.get(state)
        return p.provider_id if p else None

    async def complete(self, providers: dict[str, Provider], state: str, code: str = "", error: str = "") -> Token:
        """Finish a sign-in from the callback query. The state is single-use and must be one we issued."""
        self._purge()
        pend = self._pending.pop(state, None)
        if pend is None:
            raise PublishError("This sign-in link is unknown or has expired. Start the connection again from Scenecraft.")
        if error or not code:
            raise PublishError(f"The platform did not authorize the connection ({(error or 'no code')[:80]}).")
        provider = providers[pend.provider_id]
        creds = self.store.client(provider.id)
        if not creds:
            raise PublishError("The client id and secret are missing.")
        data = {"grant_type": "authorization_code", "code": code, "redirect_uri": self.redirect,
                "client_id": creds[0], "client_secret": creds[1]}
        if provider.spec.pkce:
            data["code_verifier"] = pend.verifier
        async with base.new_client() as client:
            token = await base.token_request(client, provider, data, creds[1], self.now())
            token = await provider.after_connect(client, token, creds[0], creds[1])
            token.account = await provider.account_name(client, token)
        self.store.save_token(provider.id, token)
        return token


async def valid_token(provider: Provider, store: ConnectionStore, now: float | None = None) -> Token:
    """The stored token, refreshed first when it is (about to be) expired. Raises NeedsReconnect if that is impossible."""
    now = time.time() if now is None else now
    token = store.token(provider.id)
    if token is None:
        raise NeedsReconnect(f"{provider.label} is not connected.")
    if not token.expired(now):
        return token
    creds = store.client(provider.id)
    if not creds or not provider.can_refresh(token):
        raise NeedsReconnect(f"The {provider.label} sign-in has expired. Connect the account again.")
    async with base.new_client() as client:
        try:
            fresh = await base.token_request(client, provider, provider.refresh_request(token, *creds), creds[1], now, old=token)
        except PublishError:
            raise NeedsReconnect(f"The {provider.label} sign-in could not be renewed. Connect the account again.") from None
    store.save_token(provider.id, fresh)
    return fresh
