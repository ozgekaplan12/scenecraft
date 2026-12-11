"""Instagram Reels through the Instagram Graph API (Facebook Login).

Rules of the platform, which Scenecraft states in the UI instead of hiding:
- the account must be an Instagram *professional* (Business/Creator) account linked to a Facebook Page;
- the API does not take an upload: it downloads the video from a **public https URL** you provide, so Scenecraft cannot
  publish a local file by itself. Host the MP4 somewhere public first and paste the link.
"""
from __future__ import annotations

import asyncio

import httpx

from scenecraft.core.publish import base
from scenecraft.core.publish.base import OAuthSpec, Progress, Provider, PublishError, PublishRequest, PublishResult, Token

# Graph API versions are retired about two years after release: bump this when it stops being accepted.
GRAPH = "https://graph.facebook.com/v23.0"
POLL_EVERY = 5.0
POLL_TRIES = 60
SLEEP = asyncio.sleep   # replaced in tests so polling does not wait


class Instagram(Provider):
    id = "instagram"
    label = "Instagram"
    spec = OAuthSpec(
        auth_url="https://www.facebook.com/v23.0/dialog/oauth",
        token_url=f"{GRAPH}/oauth/access_token",
        scopes=["instagram_basic", "instagram_content_publish", "pages_show_list", "pages_read_engagement"],
        pkce=False,
        scope_sep=",",
    )
    visibilities = {"public": "Public (Instagram has no private option)"}
    supports_subtitles = False
    needs_public_url = True
    limits = ("Needs an Instagram professional account linked to a Facebook Page, and a public https link to the MP4 "
              "(Instagram downloads the video itself; it cannot receive a file from Scenecraft). Reels only; no subtitles file.")
    setup_hint = ("In Meta for Developers: create an app with 'Instagram Graph API' / Facebook Login, add the redirect URI "
                  "shown below under Valid OAuth Redirect URIs, then paste the app id and app secret here.")

    def refresh_request(self, token: Token, client_id: str, client_secret: str) -> dict[str, str]:
        # Facebook has no refresh tokens: a still-valid token is exchanged for a new long-lived one.
        return {"grant_type": "fb_exchange_token", "fb_exchange_token": token.access_token,
                "client_id": client_id, "client_secret": client_secret}

    def can_refresh(self, token: Token) -> bool:
        return True

    async def after_connect(self, client: httpx.AsyncClient, token: Token, client_id: str, client_secret: str) -> Token:
        """Swap the short-lived login token for a long-lived one (about 60 days)."""
        import time
        return await base.token_request(client, self, self.refresh_request(token, client_id, client_secret),
                                        client_secret, time.time(), old=token)

    async def _ig_account(self, client: httpx.AsyncClient, token: Token) -> tuple[str, str]:
        resp = await client.get(f"{GRAPH}/me/accounts", params={
            "fields": "name,instagram_business_account{id,username}", "access_token": token.access_token})
        if resp.status_code >= 400:
            raise base.http_error(resp, token.access_token)
        for page in resp.json().get("data", []):
            ig = page.get("instagram_business_account")
            if ig and ig.get("id"):
                return ig["id"], ig.get("username") or page.get("name") or "Instagram account"
        raise PublishError("No Instagram professional account is linked to your Facebook Pages.")

    async def account_name(self, client: httpx.AsyncClient, token: Token) -> str:
        _, name = await self._ig_account(client, token)
        return "@" + name.lstrip("@")

    async def publish(self, client: httpx.AsyncClient, token: Token, req: PublishRequest,
                      progress: Progress) -> PublishResult:
        if not req.public_url.startswith("https://"):
            raise PublishError("Instagram needs a public https link to the MP4. Host the video first and paste the link.")
        ig_id, _ = await self._ig_account(client, token)
        caption = req.title.strip() + ("\n\n" + req.description.strip() if req.description.strip() else "")
        tags = " ".join("#" + t.strip().lstrip("#").replace(" ", "") for t in req.tags if t.strip())
        caption = (caption + ("\n\n" + tags if tags else ""))[:2200]

        progress("Asking Instagram to fetch the video…")
        created = await client.post(f"{GRAPH}/{ig_id}/media", data={
            "media_type": "REELS", "video_url": req.public_url, "caption": caption, "share_to_feed": "true",
            "access_token": token.access_token})
        if created.status_code >= 400:
            raise base.http_error(created, token.access_token)
        container = created.json().get("id")
        if not container:
            raise PublishError("Instagram did not return a media container.")

        for _ in range(POLL_TRIES):
            st = await client.get(f"{GRAPH}/{container}", params={"fields": "status_code,status",
                                                                 "access_token": token.access_token})
            if st.status_code >= 400:
                raise base.http_error(st, token.access_token)
            code = st.json().get("status_code", "")
            if code == "FINISHED":
                break
            if code in ("ERROR", "EXPIRED"):
                raise PublishError(f"Instagram could not process the video ({st.json().get('status', code)[:120]}).")
            progress("Instagram is processing the video…")
            await SLEEP(POLL_EVERY)
        else:
            raise PublishError("Instagram is still processing the video. Try again in a few minutes.")

        progress("Publishing the Reel…")
        pub = await client.post(f"{GRAPH}/{ig_id}/media_publish",
                                data={"creation_id": container, "access_token": token.access_token})
        if pub.status_code >= 400:
            raise base.http_error(pub, token.access_token)
        media_id = pub.json().get("id", "")
        link = ""
        if media_id:
            pl = await client.get(f"{GRAPH}/{media_id}", params={"fields": "permalink", "access_token": token.access_token})
            if pl.status_code < 400:
                link = pl.json().get("permalink", "")
        return PublishResult(media_id, link)
