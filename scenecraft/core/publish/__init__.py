"""Publishing connections: YouTube, LinkedIn, Instagram. See service.Publisher for the (confirmed-only) entry point."""
from __future__ import annotations

from scenecraft.core.publish.base import (Confirmation, NeedsReconnect, Provider, PublishError, PublishRequest,
                                     PublishResult, Token)
from scenecraft.core.publish.instagram import Instagram
from scenecraft.core.publish.linkedin import LinkedIn
from scenecraft.core.publish.oauth import CALLBACK_PATH, ConnectionStore, OAuthFlow, redirect_uri
from scenecraft.core.publish.service import Publisher, add_history, read_history, video_files
from scenecraft.core.publish.youtube import YouTube

__all__ = ["Confirmation", "NeedsReconnect", "Provider", "PublishError", "PublishRequest", "PublishResult", "Token",
           "CALLBACK_PATH", "ConnectionStore", "OAuthFlow", "redirect_uri", "Publisher", "add_history",
           "read_history", "video_files", "providers", "get_publisher", "get_flow"]


def providers() -> dict[str, Provider]:
    return {p.id: p for p in (YouTube(), LinkedIn(), Instagram())}


_publisher: Publisher | None = None
_flow: OAuthFlow | None = None


def get_publisher() -> Publisher:
    global _publisher
    if _publisher is None:
        _publisher = Publisher(providers())
    return _publisher


def get_flow() -> OAuthFlow:
    """One flow per app run (its pending sign-ins live in memory); redirect to this app's own port."""
    import os
    global _flow
    if _flow is None:
        _flow = OAuthFlow(get_publisher().store, redirect_uri(int(os.environ.get("SCENECRAFT_PORT") or 8000)))
    return _flow
