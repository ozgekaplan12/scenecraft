import keyring
import pytest
from keyring.backend import KeyringBackend
from keyring.errors import PasswordDeleteError

from scenecraft.core.registry import Registry


class MemoryKeyring(KeyringBackend):
    priority = 100

    def __init__(self):
        self.store: dict[tuple[str, str], str] = {}

    def set_password(self, service, username, password):
        self.store[(service, username)] = password

    def get_password(self, service, username):
        return self.store.get((service, username))

    def delete_password(self, service, username):
        if (service, username) not in self.store:
            raise PasswordDeleteError("missing")
        del self.store[(service, username)]


@pytest.fixture
def fake_keyring():
    old = keyring.get_keyring()
    kr = MemoryKeyring()
    keyring.set_keyring(kr)
    yield kr
    keyring.set_keyring(old)


@pytest.fixture
def reg(tmp_path, fake_keyring):
    r = Registry(tmp_path / "test.db", skills_dir=tmp_path / "skills")
    yield r
    r.close()


@pytest.fixture
def make_skill(tmp_path):
    def _make(name="sample-skill", description="Sample", body="Sample skill content.", frontmatter=None):
        d = tmp_path / "src" / name
        d.mkdir(parents=True, exist_ok=True)
        fm = frontmatter if frontmatter is not None else f"---\nname: {name}\ndescription: {description}\n---\n"
        (d / "SKILL.md").write_text(fm + body + "\n", encoding="utf-8")
        return d
    return _make
