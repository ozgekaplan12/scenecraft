import pytest

from scenecraft.core import registry as regmod
from scenecraft.core.registry import Registry, RegistryError


def test_seed_is_idempotent_and_keeps_user_state(tmp_path, fake_keyring):
    db = tmp_path / "a.db"
    r = Registry(db, skills_dir=tmp_path / "s")
    r.set_skill_enabled("clips", False)
    r.set_skill_extra("clips", "not")
    r.close()
    r2 = Registry(db, skills_dir=tmp_path / "s")
    s = r2.get_skill("clips")
    assert not s.enabled and s.extra_instruction == "not"
    assert len(r2.list_skills()) == 9
    assert len(r2.list_connections()) == 4


def test_add_skill_from_folder(reg, make_skill):
    d = make_skill()
    s = reg.add_skill(str(d), source="ours", modes=["clips"])
    assert s.id == "sample-skill" and s.source == "ours" and s.modes == ["clips"]
    assert [x.id for x in reg.skills_for_mode("clips")][-1] == "sample-skill"


@pytest.mark.parametrize("frontmatter,msg", [
    ("", "frontmatter"),
    ("---\nname: x\n---\n", "description"),
    ("---\ndescription: d\n---\n", "name"),
    ("---\nname: Bad Name\ndescription: d\n---\n", "lowercase"),
])
def test_invalid_skill_rejected_with_reason(reg, make_skill, frontmatter, msg):
    d = make_skill(name="invalid", frontmatter=frontmatter)
    with pytest.raises(RegistryError) as e:
        reg.add_skill(str(d))
    assert msg in str(e.value)
    assert not any(s.id == "invalid" for s in reg.list_skills())


def test_missing_skill_md_and_folder(reg, tmp_path):
    (tmp_path / "empty-dir").mkdir()
    with pytest.raises(RegistryError, match="SKILL.md"):
        reg.add_skill(str(tmp_path / "empty-dir"))
    with pytest.raises(RegistryError, match="not found"):
        reg.add_skill(str(tmp_path / "missing"))


def test_duplicate_skill_rejected(reg, make_skill):
    d = make_skill()
    reg.add_skill(str(d))
    with pytest.raises(RegistryError, match="already"):
        reg.add_skill(str(d))


def test_git_url_scheme_is_validated(reg):
    # A real clone needs a network remote; only input validation is covered here.
    with pytest.raises(RegistryError, match="git URL|Folder"):
        reg.add_skill("file:///nope")
    with pytest.raises(RegistryError, match="git URL|Folder"):
        reg.add_skill("--upload-pack=evil")


def test_remove_skill(reg, make_skill):
    reg.add_skill(str(make_skill()))
    reg.remove_skill("sample-skill")
    assert not any(s.id == "sample-skill" for s in reg.list_skills())
    with pytest.raises(RegistryError):
        reg.remove_skill("clips")


def test_connection_add_remove_validation(reg):
    c = reg.add_connection("my-mcp", "My MCP", "stdio", "python-missing-command --x", needs_key=True)
    assert c.status == "disconnected" and c.key_ref == "conn:my-mcp"
    with pytest.raises(RegistryError):
        reg.add_connection("my-mcp", "x", "stdio", "y")
    with pytest.raises(RegistryError):
        reg.add_connection("bad id", "x", "stdio", "y")
    reg.remove_connection("my-mcp")
    with pytest.raises(RegistryError):
        reg.remove_connection("ffmpeg")


def test_test_connection_writes_status(reg, monkeypatch):
    monkeypatch.setattr(regmod, "_run_test", lambda c: ("local", "ok"))
    assert reg.test_connection("ffmpeg")[0] == "local"
    assert reg.get_connection("ffmpeg").status == "local"
    monkeypatch.setattr(regmod, "_run_test", lambda c: ("disconnected", "missing"))
    reg.test_connection("ffmpeg")
    assert reg.get_connection("ffmpeg").status == "disconnected"


def test_stdio_test_uses_which(reg):
    reg.add_connection("py", "Py", "stdio", "python --version")
    assert reg.test_connection("py")[0] == "connected"
    reg.add_connection("missing", "Missing", "stdio", "no-such-command-123")
    assert reg.test_connection("missing")[0] == "disconnected"


def test_key_required_for_connected_status(reg, monkeypatch):
    monkeypatch.setattr(regmod, "_run_test", lambda c: ("connected", "reachable"))
    status, detail = reg.test_connection("elevenlabs")
    assert status == "disconnected" and "key" in detail.lower()
    reg.save_key("elevenlabs", "sk-test-1234567890")
    assert reg.test_connection("elevenlabs")[0] == "connected"


def test_missing_connections_warning(reg):
    names = {c.id for c in reg.missing_connections("animated")}
    assert {"playwright", "ffmpeg", "elevenlabs"} <= names
    reg._set_status("ffmpeg", "local")
    assert "ffmpeg" not in {c.id for c in reg.missing_connections("animated")}
    reg.set_skill_enabled("animation-builder", False)
    assert "playwright" not in {c.id for c in reg.missing_connections("animated")}


def test_mode_mapping_edit(reg):
    reg.set_skill_modes("brand-kit", ["clips"])
    assert "brand-kit" not in [s.id for s in reg.skills_for_mode("animated")]
    reg.set_skill_modes("router", [])  # locked: always all modes
    assert set(reg.get_skill("router").modes) == set(regmod.MODES)
