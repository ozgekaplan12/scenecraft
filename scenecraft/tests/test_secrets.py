import logging
import sqlite3

from scenecraft.core import secrets
from scenecraft.core.prompt import build_instruction

KEY = "sk-super-secret-ABCDEFGH-12345678"


def test_mask_hides_key():
    m = secrets.mask(KEY)
    assert KEY not in m and m.endswith(KEY[-4:]) and len(m) == 12
    assert secrets.mask("abc") == "•••" and secrets.mask(None) == ""


def test_key_only_in_keyring(reg, fake_keyring, tmp_path, caplog):
    caplog.set_level(logging.DEBUG)
    reg.save_key("elevenlabs", KEY)
    assert fake_keyring.store[("scenecraft", "conn:elevenlabs")] == KEY
    reg.db.commit()
    # not in the SQLite file
    reg.db.close()
    for f in tmp_path.rglob("*"):
        if f.is_file():
            assert KEY.encode() not in f.read_bytes(), f
    # not in logs
    assert KEY not in caplog.text
    # not in the assembled agent instruction
    from scenecraft.core.registry import Registry
    r2 = Registry(tmp_path / "test.db", skills_dir=tmp_path / "skills")
    for mode in ("animated", "live_demo", "clips"):
        assert KEY not in build_instruction(r2, mode)
    assert KEY not in repr(r2.list_connections())
    assert r2.key_mask("elevenlabs") == secrets.mask(KEY)


def test_save_key_on_keyless_connection_rejected(reg):
    import pytest
    from scenecraft.core.registry import RegistryError
    with pytest.raises(RegistryError):
        reg.save_key("ffmpeg", KEY)
    with pytest.raises(RegistryError):
        reg.save_key("elevenlabs", "  ")


def test_removing_connection_deletes_key(reg, fake_keyring):
    reg.add_connection("x", "X", "http", "https://example.com", needs_key=True)
    reg.save_key("x", KEY)
    reg.remove_connection("x")
    assert ("scenecraft", "conn:x") not in fake_keyring.store
