"""Step 6: publishing providers/OAuth/confirmation gate (all with fakes: no network, no real credentials),
skill export, Hugging Face package and the MCP server."""
from __future__ import annotations

import asyncio
import json
import os
import sys
import zipfile
from pathlib import Path
from urllib.parse import parse_qs, urlparse

import httpx
import pytest

from scenecraft.core import share
from scenecraft.core.projects import Brief, Project
from scenecraft.core.publish import (Confirmation, NeedsReconnect, OAuthFlow, Publisher, PublishError, PublishRequest,
                                PublishResult, Token, add_history, base, instagram, read_history, redirect_uri)
from scenecraft.core.publish.base import OAuthSpec, Provider
from scenecraft.core.publish.instagram import Instagram
from scenecraft.core.publish.linkedin import LinkedIn, escape_commentary
from scenecraft.core.publish.oauth import ConnectionStore, valid_token
from scenecraft.core.publish.youtube import YouTube
from scenecraft.core.skill_files import parse_skill_text

REDIRECT = redirect_uri(8000)


def mock(monkeypatch, handler):
    monkeypatch.setattr(base, "TRANSPORT", httpx.MockTransport(handler))


@pytest.fixture
def store(fake_keyring):
    return ConnectionStore()


@pytest.fixture
def project(tmp_path):
    return Project.create(Brief(mode="animated", duration=60, product_name="Acme", topics="demo"), root=tmp_path)


@pytest.fixture
def video(tmp_path):
    f = tmp_path / "final.mp4"
    f.write_bytes(b"x" * 25)
    return f


class FakeProvider(Provider):
    id = "fake"
    label = "Fake"
    spec = OAuthSpec("https://auth.example/authorize", "https://auth.example/token", ["a", "b"], pkce=True)
    visibilities = {"private": "Private", "public": "Public"}

    def __init__(self, account="Acct"):
        self.account = account
        self.published: list[PublishRequest] = []

    async def account_name(self, client, token):
        return self.account

    async def publish(self, client, token, req, progress):
        self.published.append(req)
        progress("uploading")
        return PublishResult("vid1", "https://example.com/vid1")


# ---- OAuth: state, PKCE, code exchange ---------------------------------------
def test_flow_start_builds_url_with_state_and_pkce(store):
    store.set_client("youtube", "cid", "csecret")
    flow = OAuthFlow(store, REDIRECT)
    url = flow.start(YouTube())
    q = parse_qs(urlparse(url).query)
    assert q["client_id"] == ["cid"] and q["redirect_uri"] == [REDIRECT]
    assert q["code_challenge_method"] == ["S256"] and q["access_type"] == ["offline"]
    assert "csecret" not in url and q["state"][0]
    assert "youtube.upload" in q["scope"][0]


def test_flow_without_pkce_and_comma_scopes(store):
    store.set_client("instagram", "app", "sec")
    url = OAuthFlow(store, REDIRECT).start(Instagram())
    q = parse_qs(urlparse(url).query)
    assert "code_challenge" not in q
    assert q["scope"][0].startswith("instagram_basic,")


def test_start_requires_client(store):
    with pytest.raises(PublishError, match="client id"):
        OAuthFlow(store, REDIRECT).start(YouTube())


def test_complete_exchanges_code_and_stores_token(store, monkeypatch):
    store.set_client("youtube", "cid", "csecret")
    seen = {}

    def handler(req: httpx.Request) -> httpx.Response:
        if req.url.host == "oauth2.googleapis.com":
            seen["form"] = parse_qs(req.content.decode())
            return httpx.Response(200, json={"access_token": "AT", "refresh_token": "RT", "expires_in": 3600,
                                             "scope": "x"})
        return httpx.Response(200, json={"items": [{"snippet": {"title": "My Channel"}}]})

    mock(monkeypatch, handler)
    flow = OAuthFlow(store, REDIRECT, now=lambda: 1000.0)
    state = parse_qs(urlparse(flow.start(YouTube())).query)["state"][0]
    tok = asyncio.run(flow.complete({"youtube": YouTube()}, state, code="the-code"))
    form = seen["form"]
    assert form["grant_type"] == ["authorization_code"] and form["code"] == ["the-code"]
    assert form["code_verifier"][0] and form["client_secret"] == ["csecret"]
    assert tok.account == "My Channel" and tok.expires_at == 4600.0
    saved = store.token("youtube")
    assert saved.access_token == "AT" and saved.refresh_token == "RT"
    assert store.status("youtube") == "connected"


def test_state_is_single_use_unknown_or_expired(store, monkeypatch):
    store.set_client("youtube", "cid", "csecret")
    mock(monkeypatch, lambda r: httpx.Response(200, json={"access_token": "AT", "expires_in": 10, "items": []}))
    clock = {"t": 0.0}
    flow = OAuthFlow(store, REDIRECT, now=lambda: clock["t"])
    state = parse_qs(urlparse(flow.start(YouTube())).query)["state"][0]
    with pytest.raises(PublishError, match="unknown or has expired"):
        asyncio.run(flow.complete({"youtube": YouTube()}, "forged-state", code="c"))
    asyncio.run(flow.complete({"youtube": YouTube()}, state, code="c"))
    with pytest.raises(PublishError, match="unknown or has expired"):        # a state works only once
        asyncio.run(flow.complete({"youtube": YouTube()}, state, code="c"))
    state2 = parse_qs(urlparse(flow.start(YouTube())).query)["state"][0]
    clock["t"] = 10_000.0                                                    # sign-in took too long
    with pytest.raises(PublishError, match="unknown or has expired"):
        asyncio.run(flow.complete({"youtube": YouTube()}, state2, code="c"))


def test_complete_denied_and_failed_exchange_leak_no_secret(store, monkeypatch):
    store.set_client("youtube", "cid", "csecret")
    flow = OAuthFlow(store, REDIRECT)
    state = parse_qs(urlparse(flow.start(YouTube())).query)["state"][0]
    with pytest.raises(PublishError, match="did not authorize"):
        asyncio.run(flow.complete({"youtube": YouTube()}, state, error="access_denied"))

    mock(monkeypatch, lambda r: httpx.Response(401, json={"error": "invalid_client",
                                                          "error_description": "bad csecret for the-code"}))
    state = parse_qs(urlparse(flow.start(YouTube())).query)["state"][0]
    with pytest.raises(PublishError) as ei:
        asyncio.run(flow.complete({"youtube": YouTube()}, state, code="the-code"))
    assert "csecret" not in str(ei.value) and "the-code" not in str(ei.value) and "[removed]" in str(ei.value)
    assert store.token("youtube") is None


# ---- token refresh ------------------------------------------------------------
def test_valid_token_not_expired_makes_no_request(store, monkeypatch):
    mock(monkeypatch, lambda r: pytest.fail("no network call expected"))
    store.save_token("youtube", Token("AT", "RT", expires_at=10_000.0))
    assert asyncio.run(valid_token(YouTube(), store, now=100.0)).access_token == "AT"


def test_expired_token_is_refreshed_and_saved(store, monkeypatch):
    store.set_client("youtube", "cid", "csecret")
    store.save_token("youtube", Token("OLD", "RT", expires_at=50.0, account="Chan", extra={"k": "v"}))
    seen = {}

    def handler(req):
        seen["form"] = parse_qs(req.content.decode())
        return httpx.Response(200, json={"access_token": "NEW", "expires_in": 3600})   # no new refresh token

    mock(monkeypatch, handler)
    tok = asyncio.run(valid_token(YouTube(), store, now=100.0))
    assert seen["form"]["grant_type"] == ["refresh_token"] and seen["form"]["refresh_token"] == ["RT"]
    assert tok.access_token == "NEW" and tok.refresh_token == "RT" and tok.account == "Chan" and tok.extra == {"k": "v"}
    assert tok.expires_at == 3700.0
    assert store.token("youtube").access_token == "NEW"


def test_expired_without_refresh_token_or_failed_refresh_needs_reconnect(store, monkeypatch):
    store.set_client("linkedin", "cid", "sec")
    store.save_token("linkedin", Token("OLD", "", expires_at=50.0))
    with pytest.raises(NeedsReconnect):
        asyncio.run(valid_token(LinkedIn(), store, now=100.0))
    store.save_token("youtube", Token("OLD", "RT", expires_at=50.0))
    store.set_client("youtube", "cid", "sec")
    mock(monkeypatch, lambda r: httpx.Response(400, json={"error": "invalid_grant"}))
    with pytest.raises(NeedsReconnect):
        asyncio.run(valid_token(YouTube(), store, now=100.0))
    with pytest.raises(NeedsReconnect, match="not connected"):
        asyncio.run(valid_token(Instagram(), store, now=1.0))   # never connected


def test_instagram_refresh_uses_token_exchange(store):
    body = Instagram().refresh_request(Token("LONG", expires_at=1.0), "app", "sec")
    assert body["grant_type"] == "fb_exchange_token" and body["fb_exchange_token"] == "LONG"
    assert Instagram().can_refresh(Token("LONG"))


def test_secrets_only_in_keyring(store, fake_keyring, tmp_path):
    store.set_client("youtube", "cid-123", "secret-456")
    store.save_token("youtube", Token("access-789", "refresh-000"))
    assert all(s == "scenecraft" for s, _ in fake_keyring.store)
    assert {u for _, u in fake_keyring.store} == {"publish:youtube:client", "publish:youtube:token"}
    store.disconnect("youtube")
    assert store.status("youtube") == "configured"
    store.forget("youtube")
    assert store.status("youtube") == "not_configured"


# ---- confirmation gate + history ------------------------------------------------
def _publisher(store, provider=None):
    p = provider or FakeProvider()
    store.save_token(p.id, Token("tok"))
    return p, Publisher({p.id: p}, store)


def _req(video, vis="private"):
    return PublishRequest(video=video, title="Hello", visibility=vis, language="en")


def test_publish_impossible_without_matching_confirmation(store, project, video):
    p, pub = _publisher(store)
    bad = [None,
           Confirmation("other", "Acct", "private"),          # other provider
           Confirmation("fake", "Acct", "public"),            # other visibility than the request
           Confirmation("fake", "", "private")]               # no account shown
    for c in bad:
        with pytest.raises(PublishError, match="confirmation"):
            asyncio.run(pub.publish(project, "fake", _req(video), confirmation=c))
    assert p.published == [] and read_history(project) == []


def test_publish_with_confirmation_succeeds_and_records_history(store, project, video):
    p, pub = _publisher(store)
    msgs = []
    res = asyncio.run(pub.publish(project, "fake", _req(video), confirmation=Confirmation("fake", "Acct", "private"),
                                  progress=msgs.append))
    assert res.id == "vid1" and msgs == ["uploading"] and len(p.published) == 1
    [h] = read_history(project)
    assert h["status"] == "done" and h["provider"] == "fake" and h["url"] == "https://example.com/vid1"
    assert h["visibility"] == "private" and "ts" in h
    assert "tok" not in json.dumps(h)


def test_account_changed_since_dialog_is_refused(store, project, video):
    p, pub = _publisher(store, FakeProvider(account="Other Account"))
    with pytest.raises(PublishError, match="Review and confirm again"):
        asyncio.run(pub.publish(project, "fake", _req(video), confirmation=Confirmation("fake", "Acct", "private")))
    assert p.published == []
    assert read_history(project)[0]["status"] == "failed"


def test_not_connected_and_unsupported_visibility(store, project, video):
    pub = Publisher({"fake": FakeProvider()}, store)    # no token stored
    with pytest.raises(NeedsReconnect):
        asyncio.run(pub.publish(project, "fake", _req(video), confirmation=Confirmation("fake", "Acct", "private")))
    p, pub = _publisher(store)
    with pytest.raises(PublishError, match="visibility"):
        asyncio.run(pub.publish(project, "fake", _req(video, "unlisted"),
                                confirmation=Confirmation("fake", "Acct", "unlisted")))
    with pytest.raises(PublishError, match="Unknown"):
        asyncio.run(pub.publish(project, "nope", _req(video), confirmation=Confirmation("nope", "A", "private")))


def test_history_roundtrip(project):
    assert read_history(project) == []
    add_history(project, {"provider": "youtube", "status": "done"})
    add_history(project, {"provider": "linkedin", "status": "failed", "error": "x"})
    assert [h["provider"] for h in read_history(project)] == ["youtube", "linkedin"]


# ---- providers against a mocked API ---------------------------------------------
def test_youtube_resumable_upload_with_chunks_and_captions(monkeypatch, tmp_path, video):
    from scenecraft.core.publish import youtube
    monkeypatch.setattr(youtube, "CHUNK", 10)
    srt = tmp_path / "subs.srt"
    srt.write_text("1\n00:00:00,000 --> 00:00:01,000\nHi\n", encoding="utf-8")
    log: list[tuple[str, str, dict]] = []
    sent = []

    def handler(req: httpx.Request) -> httpx.Response:
        log.append((req.method, str(req.url), dict(req.headers)))
        url = str(req.url)
        if req.method == "POST" and "videos?uploadType=resumable" in url:
            log[-1] = (*log[-1][:2], {**log[-1][2], "_body": json.loads(req.content)})
            return httpx.Response(200, headers={"location": "https://upload.example/session1"})
        if req.url.host == "upload.example":
            sent.append(req.headers["content-range"])
            if req.headers["content-range"].endswith("20-24/25"):
                return httpx.Response(201, json={"id": "YT123"})
            end = int(req.headers["content-range"].split("-")[1].split("/")[0])
            return httpx.Response(308, headers={"range": f"bytes=0-{end}"})
        if "captions" in url:
            assert b"Hi" in req.content and b"YT123" in req.content
            return httpx.Response(200, json={"id": "cap1"})
        pytest.fail(f"unexpected {req.method} {url}")

    mock(monkeypatch, handler)
    req = PublishRequest(video=video, title="Title <b>", description="d", tags=["a", " ", "b"], visibility="unlisted",
                         language="en", subtitles=srt)
    progress = []
    res = asyncio.run(_run_provider(YouTube(), req, progress.append))
    assert res.id == "YT123" and res.url.endswith("YT123") and res.note == ""
    assert sent == ["bytes 0-9/25", "bytes 10-19/25", "bytes 20-24/25"]
    init = log[0]
    assert init[2]["authorization"] == "Bearer tok" and init[2]["x-upload-content-length"] == "25"
    body = init[2]["_body"]
    assert body["status"]["privacyStatus"] == "unlisted" and body["snippet"]["title"] == "Title b"
    assert body["snippet"]["tags"] == ["a", "b"] and body["snippet"]["defaultLanguage"] == "en"
    assert progress[-1].startswith("Uploading subtitles") and any("%" in m for m in progress)


def test_youtube_caption_failure_does_not_fail_the_upload(monkeypatch, tmp_path, video):
    srt = tmp_path / "s.srt"
    srt.write_text("x", encoding="utf-8")

    def handler(req):
        if req.method == "POST" and "resumable" in str(req.url):
            return httpx.Response(200, headers={"location": "https://upload.example/s"})
        if req.url.host == "upload.example":
            return httpx.Response(200, json={"id": "V"})
        return httpx.Response(403, json={"error": {"message": "captions forbidden"}})

    mock(monkeypatch, handler)
    res = asyncio.run(_run_provider(YouTube(), PublishRequest(video=video, title="T", visibility="private",
                                                              subtitles=srt, language="en")))
    assert res.id == "V" and "subtitles were not" in res.note


def test_youtube_resumes_after_server_error(monkeypatch, video):
    calls = {"n": 0}

    def handler(req):
        if req.method == "POST":
            return httpx.Response(200, headers={"location": "https://upload.example/s"})
        calls["n"] += 1
        if calls["n"] == 1:
            return httpx.Response(503)
        if req.headers["content-range"].startswith("bytes */"):
            return httpx.Response(308, headers={"range": "bytes=0-9"})
        return httpx.Response(200, json={"id": "V2"})

    mock(monkeypatch, handler)
    res = asyncio.run(_run_provider(YouTube(), PublishRequest(video=video, title="T", visibility="private")))
    assert res.id == "V2"


def test_youtube_rejects_bad_input(video):
    with pytest.raises(PublishError, match="Private, Unlisted or Public"):
        asyncio.run(_run_provider(YouTube(), PublishRequest(video=video, title="T", visibility="secret")))
    with pytest.raises(PublishError, match="title"):
        asyncio.run(_run_provider(YouTube(), PublishRequest(video=video, title=" <> ", visibility="private")))


def test_linkedin_video_post_flow(monkeypatch, video):
    calls = []

    def handler(req: httpx.Request) -> httpx.Response:
        url = str(req.url)
        calls.append((req.method, url))
        if url.endswith("/v2/userinfo"):
            return httpx.Response(200, json={"sub": "abc123", "name": "Ada L."})
        if "initializeUpload" in url:
            assert json.loads(req.content)["initializeUploadRequest"]["fileSizeBytes"] == 25
            assert req.headers["linkedin-version"] and req.headers["x-restli-protocol-version"] == "2.0.0"
            return httpx.Response(200, json={"value": {"video": "urn:li:video:V1", "uploadToken": "ut", "uploadInstructions": [
                {"uploadUrl": "https://up.example/1", "firstByte": 0, "lastByte": 9},
                {"uploadUrl": "https://up.example/2", "firstByte": 10, "lastByte": 24}]}})
        if req.url.host == "up.example":
            return httpx.Response(200, headers={"etag": f'"tag-{req.url.path[-1]}"'})
        if "finalizeUpload" in url:
            assert json.loads(req.content)["finalizeUploadRequest"]["uploadedPartIds"] == ["tag-1", "tag-2"]
            return httpx.Response(200, json={})
        if url.endswith("/rest/posts"):
            body = json.loads(req.content)
            assert body["author"] == "urn:li:person:abc123" and body["visibility"] == "CONNECTIONS"
            assert body["content"]["media"]["id"] == "urn:li:video:V1" and body["lifecycleState"] == "PUBLISHED"
            assert body["commentary"] == "Hi \\(team\\)\\#1"
            return httpx.Response(201, headers={"x-restli-id": "urn:li:share:99"})
        pytest.fail(f"unexpected {url}")

    mock(monkeypatch, handler)
    res = asyncio.run(_run_provider(LinkedIn(), PublishRequest(video=video, title="Hi (team)#1", visibility="connections")))
    assert res.id == "urn:li:share:99" and "urn:li:share:99" in res.url
    assert [m for m, _ in calls].count("PUT") == 2


def test_linkedin_commentary_escaping():
    assert escape_commentary("a_b *c* [d] @e") == "a\\_b \\*c\\* \\[d\\] \\@e"


def test_instagram_reel_flow_polls_until_finished(monkeypatch, video):
    status = iter(["IN_PROGRESS", "IN_PROGRESS", "FINISHED"])
    slept = []

    async def fake_sleep(s):
        slept.append(s)

    monkeypatch.setattr(instagram, "SLEEP", fake_sleep)

    def handler(req: httpx.Request) -> httpx.Response:
        url = str(req.url)
        if "/me/accounts" in url:
            return httpx.Response(200, json={"data": [{"name": "Page"}, {"name": "Page2", "instagram_business_account": {
                "id": "IG1", "username": "acme"}}]})
        if url.endswith("/IG1/media"):
            form = parse_qs(req.content.decode())
            assert form["media_type"] == ["REELS"] and form["video_url"] == ["https://cdn.example/v.mp4"]
            assert form["caption"] == ["T\n\nd\n\n#a #b"]
            return httpx.Response(200, json={"id": "C1"})
        if "/C1" in url:
            return httpx.Response(200, json={"status_code": next(status)})
        if url.endswith("/IG1/media_publish"):
            assert parse_qs(req.content.decode())["creation_id"] == ["C1"]
            return httpx.Response(200, json={"id": "M1"})
        if "/M1" in url:
            return httpx.Response(200, json={"permalink": "https://instagram.com/reel/xyz"})
        pytest.fail(f"unexpected {url}")

    mock(monkeypatch, handler)
    res = asyncio.run(_run_provider(Instagram(), PublishRequest(
        video=video, title="T", description="d", tags=["a", "#b"], visibility="public",
        public_url="https://cdn.example/v.mp4")))
    assert res.id == "M1" and res.url == "https://instagram.com/reel/xyz" and len(slept) == 2
    assert asyncio.run(_account(Instagram(), monkeypatch, handler)) == "@acme"


async def _account(provider, monkeypatch, handler):
    async with base.new_client() as c:
        return await provider.account_name(c, Token("tok"))


def test_instagram_needs_public_https_url_and_reports_processing_errors(monkeypatch, video):
    with pytest.raises(PublishError, match="public https link"):
        asyncio.run(_run_provider(Instagram(), PublishRequest(video=video, title="T", visibility="public")))
    with pytest.raises(PublishError, match="public https link"):
        asyncio.run(_run_provider(Instagram(), PublishRequest(video=video, title="T", visibility="public",
                                                              public_url="http://insecure.example/v.mp4")))

    def handler(req):
        url = str(req.url)
        if "/me/accounts" in url:
            return httpx.Response(200, json={"data": [{"instagram_business_account": {"id": "IG1", "username": "a"}}]})
        if url.endswith("/IG1/media"):
            return httpx.Response(200, json={"id": "C1"})
        return httpx.Response(200, json={"status_code": "ERROR", "status": "Video format not supported"})

    mock(monkeypatch, handler)
    with pytest.raises(PublishError, match="could not process"):
        asyncio.run(_run_provider(Instagram(), PublishRequest(video=video, title="T", visibility="public",
                                                              public_url="https://cdn.example/v.mp4")))


def test_instagram_without_linked_account(monkeypatch):
    mock(monkeypatch, lambda r: httpx.Response(200, json={"data": [{"name": "Page only"}]}))
    with pytest.raises(PublishError, match="professional account"):
        asyncio.run(_account(Instagram(), monkeypatch, None))


def test_api_error_message_is_safe(monkeypatch, video):
    mock(monkeypatch, lambda r: httpx.Response(401, json={"error": {"message": "Invalid token tok"}}))
    with pytest.raises(PublishError) as ei:
        asyncio.run(_run_provider(LinkedIn(), PublishRequest(video=video, title="T", visibility="public")))
    assert "tok" not in str(ei.value) and "401" in str(ei.value)


async def _run_provider(provider, req, progress=lambda _m: None):
    async with base.new_client() as client:
        return await provider.publish(client, Token("tok"), req, progress)


# ---- skill export -------------------------------------------------------------------
def test_export_standard_format(reg, make_skill, tmp_path):
    src = make_skill("customer-note", description='Writes notes: with "quotes" and colons',
                     frontmatter="---\nname: customer-note\ntitle: Customer note\n"
                                 'description: Writes notes: with "quotes" and colons\nlicense: MIT\n---\n')
    reg.add_skill(str(src), "ours", ["animated"])
    sid = next(s.id for s in reg.list_skills() if s.name in ("customer-note", "Customer note"))
    zpath, warns = share.export_skills(reg, [sid], tmp_path / "out")
    with zipfile.ZipFile(zpath) as z:
        names = z.namelist()
        assert "scenecraft-skills/skills/customer-note/SKILL.md" in names and "scenecraft-skills/README.md" in names
        text = z.read("scenecraft-skills/skills/customer-note/SKILL.md").decode("utf-8")
        readme = z.read("scenecraft-skills/README.md").decode("utf-8")
    meta, body = parse_skill_text(text)
    assert meta["name"] == "customer-note"                                    # the folder name equals the skill name
    assert 'Writes notes: with \\"quotes\\" and colons' in text               # JSON-quoted description keeps YAML valid
    assert meta["license"] == "MIT" and "metadata" in meta and "Customer note" in text
    assert "title:" not in text.split("metadata:")[0]                         # no non-standard top-level field
    assert body.startswith("Sample skill content") and "npx skills add" in readme and "customer-note" in readme


def test_export_all_builtin_skills_and_warnings(reg, tmp_path):
    ids = [s.id for s in reg.list_skills()]
    zpath, warns = share.export_skills(reg, ids, tmp_path)
    with zipfile.ZipFile(zpath) as z:
        skill_files = [n for n in z.namelist() if n.endswith("/SKILL.md")]
        assert len(skill_files) == len(ids)
        for n in skill_files:
            meta, body = parse_skill_text(z.read(n).decode("utf-8"))
            assert n.split("/")[-2] == meta["name"] and meta["description"] and body
    assert any("expects the connections" in w for w in warns)                 # built-ins that need Scenecraft's tools say so
    with pytest.raises(share.ShareError, match="at least one"):
        share.export_skills(reg, [], tmp_path)


def test_export_long_description_warns(reg, make_skill, tmp_path):
    src = make_skill("long-one", description="x" * 1100)
    reg.add_skill(str(src), "ours", ["animated"])
    sid = next(s.id for s in reg.list_skills() if "long" in s.name.lower() or s.name == "long-one")
    _, warns = share.export_skills(reg, [sid], tmp_path)
    assert any("1024" in w for w in warns)


# ---- Hugging Face package ------------------------------------------------------------
def test_hf_package_contents(tmp_path):
    folder = share.build_hf_package(tmp_path / "space")
    assert share.package_files(folder) == ["README.md", "app.py", "requirements.txt", "scenecraft-local-mcp.json"]
    readme = (folder / "README.md").read_text(encoding="utf-8")
    front = readme.split("---")[1]
    for key in ("title:", "sdk: gradio", "app_file: app.py"):
        assert key in front
    assert "gradio_api/mcp/" in readme and "scenecraft.mcp_server" in readme
    assert (folder / "requirements.txt").read_text().strip() == "gradio[mcp]"
    assert json.loads((folder / "scenecraft-local-mcp.json").read_text())["mcpServers"]["scenecraft"]["args"] == ["-m", "scenecraft.mcp_server"]
    assert str(Path.home()) not in readme                                       # no local paths leak into the package
    compile((folder / "app.py").read_text(encoding="utf-8"), "app.py", "exec")
    assert "mcp_server=True" in (folder / "app.py").read_text(encoding="utf-8")


def test_hf_app_tools_work_with_a_stub_gradio(tmp_path, monkeypatch):
    import types
    folder = share.build_hf_package(tmp_path / "space")

    class Anything:
        def __getattr__(self, name):
            return lambda *a, **k: Anything()

        def __call__(self, *a, **k):
            return Anything()

    stub = types.ModuleType("gradio")
    stub.__getattr__ = lambda name: Anything()      # type: ignore[attr-defined]
    monkeypatch.setitem(sys.modules, "gradio", stub)
    ns: dict = {"__name__": "hf_app"}
    exec(compile((folder / "app.py").read_text(encoding="utf-8"), "app.py", "exec"), ns)
    opts = ns["list_options"]()
    assert "animated" in opts["modes"] and 60 in opts["durations"] and "en" in opts["languages"]
    assert ns["validate_brief"]("animated", 60, "Acme", "features")["valid"] is True
    bad = ns["validate_brief"]("nope", 7, " ", "", "xx")
    assert bad["valid"] is False and len(bad["problems"]) == 5


class FakeHf:
    def __init__(self, exists=False, fail=False):
        self.calls, self.exists, self.fail = [], exists, fail

    def whoami(self):
        return {"name": "ada"}

    def repo_exists(self, **kw):
        return self.exists

    def create_repo(self, **kw):
        self.calls.append(("create", kw))
        if self.fail:
            raise RuntimeError("boom hf_SECRETTOKEN")

    def upload_folder(self, **kw):
        self.calls.append(("upload", kw))


def test_hf_upload_requires_explicit_confirmation(tmp_path):
    folder = share.build_hf_package(tmp_path / "space")
    api = FakeHf()
    for flag in (False, None, "yes", 1):
        with pytest.raises(share.ShareError, match="confirmation"):
            share.upload_to_hf(folder, "ada/scenecraft-mcp", "tok", confirmed=flag, api=api)
    assert api.calls == []
    url = share.upload_to_hf(folder, "ada/scenecraft-mcp", "tok", confirmed=True, api=api)
    assert url == "https://huggingface.co/spaces/ada/scenecraft-mcp"
    kind, kw = api.calls[0]
    assert kind == "create" and kw["private"] is True and kw["repo_type"] == "space" and kw["space_sdk"] == "gradio"
    assert api.calls[1][0] == "upload" and api.calls[1][1]["folder_path"] == str(folder)


def test_hf_upload_validation_and_token_never_in_errors(tmp_path):
    folder = share.build_hf_package(tmp_path / "space")
    for bad in ("", "nospace", "a/b/c", "../x/y", "ada/ with space"):
        with pytest.raises(share.ShareError, match="username/space-name"):
            share.upload_to_hf(folder, bad, "tok", confirmed=True, api=FakeHf())
    with pytest.raises(share.ShareError, match="Build the package"):
        share.upload_to_hf(tmp_path / "empty", "ada/x", "tok", confirmed=True, api=FakeHf())
    with pytest.raises(share.ShareError) as ei:
        share.upload_to_hf(folder, "ada/x", "hf_SECRETTOKEN", confirmed=True, api=FakeHf(fail=True))
    assert "SECRETTOKEN" not in str(ei.value)
    info = share.describe_target("ada/x", "tok", api=FakeHf(exists=True))
    assert info == {"account": "ada", "exists": True}


def test_hf_token_goes_to_keyring(fake_keyring):
    share.set_hf_token("  hf_abc  ")
    assert share.hf_token() == "hf_abc" and ("scenecraft", "hf:token") in fake_keyring.store
    with pytest.raises(share.ShareError):
        share.set_hf_token(" ")


# ---- MCP server over stdio -------------------------------------------------------------
def _mcp_call(home: Path, calls: list[tuple[str, dict]]):
    from mcp import ClientSession, StdioServerParameters
    from mcp.client.stdio import stdio_client

    async def go():
        env = {**os.environ, "SCENECRAFT_HOME": str(home)}
        params = StdioServerParameters(command=sys.executable, args=["-m", "scenecraft.mcp_server"], env=env)
        async with stdio_client(params) as (r, w):
            async with ClientSession(r, w) as s:
                await s.initialize()
                out = [await s.list_tools()]
                for name, args in calls:
                    out.append(await s.call_tool(name, args))
                return out

    return asyncio.run(asyncio.wait_for(go(), 60))


def _is_error(result) -> bool:
    return bool(getattr(result, "is_error", getattr(result, "isError", False)))


def _payload(result):
    sc = getattr(result, "structured_content", None) or getattr(result, "structuredContent", None)
    if sc:
        return sc.get("result", sc) if isinstance(sc, dict) else sc
    texts = [json.loads(c.text) for c in result.content if getattr(c, "text", None)]
    return texts[0] if len(texts) == 1 else texts


def test_mcp_server_lists_tools_and_creates_projects(tmp_path):
    out = _mcp_call(tmp_path, [
        ("list_options", {}),
        ("list_projects", {}),
        ("create_project", {"product_name": "Acme", "topics": "Show the dashboard", "mode": "slides", "duration": 60,
                            "language": "de"}),
        ("create_project", {"product_name": "Live", "topics": "x", "mode": "live_demo", "url": "https://x.example"}),
        ("create_project", {"product_name": "", "topics": "x"}),
    ])
    tools = {t.name for t in out[0].tools}
    assert tools == {"list_options", "list_projects", "get_status", "create_project"}
    assert "slides" in _payload(out[1])["modes"]
    assert _payload(out[2]) == []
    created = _payload(out[3])
    assert created["mode"] == "slides" and created["language"] == "de" and created["stage"].startswith("brief only")
    assert "Script review" in created["next"]
    assert _is_error(out[4]) and "Only 'animated' and 'slides'" in out[4].content[0].text   # needs the app (password)
    assert _is_error(out[5]) and "Product name" in out[5].content[0].text
    # the project exists on disk under the home folder, the brief only
    [pid] = [d.name for d in (tmp_path / "projects").iterdir()]
    assert pid == created["id"] and not (tmp_path / "projects" / pid / "storyboard.json").exists()

    again = _mcp_call(tmp_path, [("list_projects", {}), ("get_status", {"project_id": pid}),
                                 ("get_status", {"project_id": "does-not-exist-1"})])
    listed = _payload(again[1])
    assert [p["id"] for p in (listed if isinstance(listed, list) else [listed])] == [pid]
    st = _payload(again[2])
    assert st["scenes"] == 0 and st["progress"] == 0.0 and st["stage"].startswith("brief only")
    assert _is_error(again[3])
