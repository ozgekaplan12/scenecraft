"""The only path to the outside world: Publisher.publish. It refuses to run without a matching Confirmation."""
from __future__ import annotations

import time
from pathlib import Path
from typing import Any

import httpx

from scenecraft.core.publish import base
from scenecraft.core.publish.base import (Confirmation, NeedsReconnect, Progress, Provider, PublishError, PublishRequest,
                                     PublishResult)
from scenecraft.core.publish.oauth import ConnectionStore, valid_token
from scenecraft.core.projects import Project

HISTORY_FILE = "publish.json"


# ---- per-project history -----------------------------------------------------
def read_history(project: Project) -> list[dict[str, Any]]:
    return project.read_json(HISTORY_FILE) or []


def add_history(project: Project, entry: dict[str, Any]) -> None:
    items = read_history(project)
    items.append({"ts": time.strftime("%Y-%m-%dT%H:%M:%S"), **entry})
    project.write_json(HISTORY_FILE, items)


# ---- files -------------------------------------------------------------------
def video_files(project: Project, language: str | None = None) -> tuple[Path, Path | None]:
    """(video, subtitles-or-None) of the original or a dubbed language variant."""
    out = project.dir / "output"
    d = out if not language or language == project.brief().language else out / language
    video = d / "final.mp4"
    if not video.exists():
        raise PublishError("That video does not exist yet.")
    subs = d / "subs.srt"
    return video, subs if subs.exists() else None


# ---- publisher ---------------------------------------------------------------
class Publisher:
    def __init__(self, providers: dict[str, Provider], store: ConnectionStore | None = None):
        self.providers = providers
        self.store = store or ConnectionStore()

    async def account(self, provider_id: str) -> str:
        """The live account name behind the stored token (what the confirmation dialog shows)."""
        provider = self.providers[provider_id]
        token = await valid_token(provider, self.store)
        async with base.new_client() as client:
            try:
                return await provider.account_name(client, token)
            except httpx.HTTPError as exc:
                raise PublishError(f"Could not reach {provider.label}: {type(exc).__name__}") from None

    async def publish(self, project: Project, provider_id: str, req: PublishRequest, *,
                      confirmation: Confirmation | None, progress: Progress = lambda _m: None) -> PublishResult:
        """Upload and publish. Needs the Confirmation the user gave for exactly this provider, account and visibility.
        Every attempt (done or failed) is written to the project's publish history."""
        provider = self.providers.get(provider_id)
        if provider is None:
            raise PublishError("Unknown publishing provider.")
        if (confirmation is None or confirmation.provider_id != provider_id
                or confirmation.visibility != req.visibility or not confirmation.account):
            raise PublishError("Publishing needs your confirmation of the account and the visibility first.")
        if req.visibility not in provider.visibilities:
            raise PublishError(f"{provider.label} does not support that visibility.")
        if not req.video.exists():
            raise PublishError("The video file is missing.")

        entry = {"provider": provider_id, "account": confirmation.account, "title": req.title,
                 "visibility": req.visibility, "language": req.language}
        try:
            token = await valid_token(provider, self.store)
            async with base.new_client(timeout=600.0) as client:
                live = await provider.account_name(client, token)
                if live != confirmation.account:   # the account changed since the dialog: ask again
                    raise PublishError(f"The connected {provider.label} account is now '{live}', not "
                                       f"'{confirmation.account}'. Review and confirm again.")
                result = await provider.publish(client, token, req, progress)
        except httpx.HTTPError as exc:
            err = PublishError(f"Network problem while talking to {provider.label}: {type(exc).__name__}")
            add_history(project, {**entry, "status": "failed", "error": str(err)})
            raise err from None
        except (PublishError, NeedsReconnect) as exc:
            add_history(project, {**entry, "status": "failed", "error": str(exc)[:300]})
            raise
        add_history(project, {**entry, "status": "done", "id": result.id, "url": result.url, "note": result.note})
        project.log("published", provider=provider_id, visibility=req.visibility)   # no tokens, no account details
        return result
