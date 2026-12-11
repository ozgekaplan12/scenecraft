"""YouTube Data API v3: resumable video upload (+ captions)."""
from __future__ import annotations

import json
import os
import uuid

import httpx

from scenecraft.core.publish import base
from scenecraft.core.publish.base import OAuthSpec, Progress, Provider, PublishError, PublishRequest, PublishResult, Token

UPLOAD_URL = "https://www.googleapis.com/upload/youtube/v3/videos"
CAPTIONS_URL = "https://www.googleapis.com/upload/youtube/v3/captions"
CHANNELS_URL = "https://www.googleapis.com/youtube/v3/channels"
CHUNK = 8 * 1024 * 1024   # must be a multiple of 256 KiB
MAX_RETRIES = 5


def _clean(text: str, limit: int) -> str:
    return text.replace("<", "").replace(">", "").strip()[:limit]   # YouTube rejects angle brackets in titles/descriptions


class YouTube(Provider):
    id = "youtube"
    label = "YouTube"
    spec = OAuthSpec(
        auth_url="https://accounts.google.com/o/oauth2/v2/auth",
        token_url="https://oauth2.googleapis.com/token",
        scopes=["https://www.googleapis.com/auth/youtube.upload", "https://www.googleapis.com/auth/youtube.force-ssl"],
        pkce=True,
        extra_auth_params={"access_type": "offline", "prompt": "consent"},   # offline = we get a refresh token
    )
    visibilities = {"private": "Private", "unlisted": "Unlisted", "public": "Public"}
    supports_subtitles = True
    limits = ("Videos uploaded by an API project that Google has not audited are locked to Private, whatever you choose "
              "here. You can switch them to Public in YouTube Studio, or have the project audited.")
    setup_hint = ("In Google Cloud Console: enable 'YouTube Data API v3', create an OAuth client of type 'Web application' "
                  "and add the redirect URI shown below, then paste its client id and secret here.")

    async def account_name(self, client: httpx.AsyncClient, token: Token) -> str:
        resp = await client.get(CHANNELS_URL, params={"part": "snippet", "mine": "true"},
                                headers={"Authorization": f"Bearer {token.access_token}"})
        if resp.status_code >= 400:
            raise base.http_error(resp, token.access_token)
        items = resp.json().get("items") or []
        return items[0]["snippet"]["title"] if items else "YouTube account (no channel yet)"

    async def publish(self, client: httpx.AsyncClient, token: Token, req: PublishRequest,
                      progress: Progress) -> PublishResult:
        if req.visibility not in self.visibilities:
            raise PublishError("Choose Private, Unlisted or Public.")
        title = _clean(req.title, 100)
        if not title:
            raise PublishError("The title cannot be empty.")
        size = os.path.getsize(req.video)
        auth = {"Authorization": f"Bearer {token.access_token}"}
        snippet: dict = {"title": title, "description": _clean(req.description, 5000),
                         "tags": [t for t in (x.strip() for x in req.tags) if t][:30]}
        if req.language:
            snippet["defaultLanguage"] = req.language
            snippet["defaultAudioLanguage"] = req.language
        body = {"snippet": snippet, "status": {"privacyStatus": req.visibility}}

        progress("Starting the upload…")
        init = await client.post(
            UPLOAD_URL, params={"uploadType": "resumable", "part": "snippet,status"}, content=json.dumps(body),
            headers={**auth, "Content-Type": "application/json; charset=UTF-8",
                     "X-Upload-Content-Length": str(size), "X-Upload-Content-Type": "video/mp4"})
        if init.status_code >= 400 or not init.headers.get("location"):
            raise base.http_error(init, token.access_token)
        session = init.headers["location"]

        video_id = await self._upload(client, session, req, size, auth, progress)
        note = ""
        if req.subtitles and req.subtitles.exists():
            progress("Uploading subtitles…")
            try:
                await self._captions(client, auth, video_id, req)
            except (PublishError, httpx.HTTPError) as exc:
                note = f"The video was uploaded, but the subtitles were not: {exc}"
        return PublishResult(video_id, f"https://www.youtube.com/watch?v={video_id}", note)

    async def _upload(self, client, session: str, req: PublishRequest, size: int, auth: dict, progress: Progress) -> str:
        offset, retries = 0, 0
        with open(req.video, "rb") as f:
            while True:
                f.seek(offset)
                chunk = f.read(CHUNK)
                end = offset + len(chunk) - 1
                headers = {**auth, "Content-Type": "video/mp4", "Content-Range": f"bytes {offset}-{end}/{size}"}
                try:
                    resp = await client.put(session, content=chunk, headers=headers)
                    transient = resp.status_code >= 500
                except httpx.TransportError:
                    resp, transient = None, True
                if transient:
                    retries += 1
                    if retries > MAX_RETRIES:
                        raise PublishError("The upload kept failing. Try again later.")
                    offset = await self._resume_offset(client, session, size, auth)
                    continue
                retries = 0
                if resp.status_code in (200, 201):
                    try:
                        return resp.json()["id"]
                    except (ValueError, KeyError):
                        raise PublishError("YouTube did not return a video id.") from None
                if resp.status_code == 308:   # chunk accepted, more to send
                    rng = resp.headers.get("range", "")   # e.g. bytes=0-8388607
                    offset = int(rng.rsplit("-", 1)[1]) + 1 if "-" in rng else 0
                    progress(f"Uploading… {min(100, int(offset * 100 / size))}%")
                    continue
                raise base.http_error(resp, auth["Authorization"].removeprefix("Bearer "))

    async def _resume_offset(self, client, session: str, size: int, auth: dict) -> int:
        """Ask the session how many bytes it has (used to continue after a transient failure)."""
        try:
            resp = await client.put(session, content=b"", headers={**auth, "Content-Range": f"bytes */{size}"})
        except httpx.TransportError:
            return 0
        rng = resp.headers.get("range", "") if resp.status_code == 308 else ""
        return int(rng.rsplit("-", 1)[1]) + 1 if "-" in rng else 0

    async def _captions(self, client, auth: dict, video_id: str, req: PublishRequest) -> None:
        meta = {"snippet": {"videoId": video_id, "language": req.language or "en", "name": "Subtitles", "isDraft": False}}
        boundary = uuid.uuid4().hex
        body = (f"--{boundary}\r\nContent-Type: application/json; charset=UTF-8\r\n\r\n{json.dumps(meta)}\r\n"
                f"--{boundary}\r\nContent-Type: application/octet-stream\r\n\r\n").encode() \
            + req.subtitles.read_bytes() + f"\r\n--{boundary}--\r\n".encode()
        resp = await client.post(CAPTIONS_URL, params={"uploadType": "multipart", "part": "snippet"}, content=body,
                                 headers={**auth, "Content-Type": f"multipart/related; boundary={boundary}"})
        if resp.status_code >= 400:
            raise base.http_error(resp, auth["Authorization"].removeprefix("Bearer "))
