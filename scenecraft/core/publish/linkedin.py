"""LinkedIn: upload a video with the Videos API and share it with the Posts API (member account)."""
from __future__ import annotations

import os
import re

import httpx

from scenecraft.core.publish import base
from scenecraft.core.publish.base import OAuthSpec, Progress, Provider, PublishError, PublishRequest, PublishResult, Token

API = "https://api.linkedin.com"
# LinkedIn versions its REST API by month (YYYYMM) and retires old ones: bump this when it stops being accepted.
LINKEDIN_VERSION = "202511"
PART_SIZE = 4 * 1024 * 1024
_RESERVED = re.compile(r"([|{}@\[\]()<>#\\*_~])")   # characters the Posts API treats as markup in "commentary"


def escape_commentary(text: str) -> str:
    return _RESERVED.sub(r"\\\1", text)


class LinkedIn(Provider):
    id = "linkedin"
    label = "LinkedIn"
    spec = OAuthSpec(
        auth_url="https://www.linkedin.com/oauth/v2/authorization",
        token_url="https://www.linkedin.com/oauth/v2/accessToken",
        scopes=["openid", "profile", "w_member_social"],
        pkce=False,
    )
    visibilities = {"connections": "Connections only", "public": "Public"}
    supports_subtitles = False
    limits = ("Posts to your personal profile. Subtitles are not uploaded (add them on LinkedIn if you need them). "
              "LinkedIn tokens last about 60 days and normally cannot be renewed by an app: when it expires, "
              "connect the account again.")
    setup_hint = ("In the LinkedIn Developer portal: create an app, add the product 'Share on LinkedIn' and "
                  "'Sign In with LinkedIn using OpenID Connect', add the redirect URI shown below, then paste the "
                  "client id and secret here.")

    def _headers(self, token: Token) -> dict[str, str]:
        return {"Authorization": f"Bearer {token.access_token}", "LinkedIn-Version": LINKEDIN_VERSION,
                "X-Restli-Protocol-Version": "2.0.0"}

    async def _userinfo(self, client: httpx.AsyncClient, token: Token) -> dict:
        resp = await client.get(f"{API}/v2/userinfo", headers={"Authorization": f"Bearer {token.access_token}"})
        if resp.status_code >= 400:
            raise base.http_error(resp, token.access_token)
        return resp.json()

    async def account_name(self, client: httpx.AsyncClient, token: Token) -> str:
        info = await self._userinfo(client, token)
        return info.get("name") or info.get("given_name") or "LinkedIn member"

    async def publish(self, client: httpx.AsyncClient, token: Token, req: PublishRequest,
                      progress: Progress) -> PublishResult:
        if req.visibility not in self.visibilities:
            raise PublishError("Choose Connections only or Public.")
        sub = (await self._userinfo(client, token)).get("sub")
        if not sub:
            raise PublishError("LinkedIn did not return the member id.")
        author = f"urn:li:person:{sub}"
        size = os.path.getsize(req.video)
        h = self._headers(token)

        progress("Starting the upload…")
        init = await client.post(f"{API}/rest/videos", params={"action": "initializeUpload"}, headers=h, json={
            "initializeUploadRequest": {"owner": author, "fileSizeBytes": size,
                                        "uploadCaptions": False, "uploadThumbnail": False}})
        if init.status_code >= 400:
            raise base.http_error(init, token.access_token)
        value = init.json().get("value") or {}
        video_urn, instructions = value.get("video"), value.get("uploadInstructions") or []
        if not video_urn or not instructions:
            raise PublishError("LinkedIn did not accept the upload request.")

        etags: list[str] = []
        with open(req.video, "rb") as f:
            for i, part in enumerate(instructions, 1):
                first, last = int(part["firstByte"]), int(part["lastByte"])
                f.seek(first)
                up = await client.put(part["uploadUrl"], content=f.read(last - first + 1),
                                      headers={"Content-Type": "application/octet-stream"})
                if up.status_code >= 400:
                    raise base.http_error(up, token.access_token)
                etags.append(up.headers.get("etag", "").strip('"'))
                progress(f"Uploading… {int(i * 100 / len(instructions))}%")

        fin = await client.post(f"{API}/rest/videos", params={"action": "finalizeUpload"}, headers=h, json={
            "finalizeUploadRequest": {"video": video_urn, "uploadToken": value.get("uploadToken", ""),
                                      "uploadedPartIds": etags}})
        if fin.status_code >= 400:
            raise base.http_error(fin, token.access_token)

        progress("Publishing the post…")
        text = (req.title.strip() + ("\n\n" + req.description.strip() if req.description.strip() else ""))[:3000]
        post = await client.post(f"{API}/rest/posts", headers=h, json={
            "author": author, "commentary": escape_commentary(text),
            "visibility": "PUBLIC" if req.visibility == "public" else "CONNECTIONS",
            "distribution": {"feedDistribution": "MAIN_FEED", "targetEntities": [], "thirdPartyDistributionChannels": []},
            "content": {"media": {"title": req.title.strip()[:200], "id": video_urn}},
            "lifecycleState": "PUBLISHED", "isReshareDisabledByAuthor": False})
        if post.status_code >= 400:
            raise base.http_error(post, token.access_token)
        post_urn = post.headers.get("x-restli-id", "")
        return PublishResult(post_urn or video_urn, f"https://www.linkedin.com/feed/update/{post_urn}/" if post_urn else "")
