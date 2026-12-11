from scenecraft.core.prompt import build_instruction
from scenecraft.core.registry import MODES


def test_builtin_skills_seeded(reg):
    ids = [s.id for s in reg.list_skills()]
    assert len(ids) == 9
    assert reg.get_skill("router").locked


def test_order_global_mode_then_skills_with_extra(reg):
    reg.set_global_instruction("GLOBAL-TEXT")
    reg.set_mode_instruction("animated", "MODE-TEXT")
    reg.set_skill_extra("script-writer", "EXTRA-INSTRUCTION-SCRIPT")
    text = build_instruction(reg, "animated")
    i_global, i_mode = text.index("GLOBAL-TEXT"), text.index("MODE-TEXT")
    i_router = text.index("# Skill: Router")
    i_writer = text.index("# Skill: Script writer")
    i_extra = text.index("EXTRA-INSTRUCTION-SCRIPT")
    i_anim = text.index("# Skill: Animation maker")
    assert i_global < i_mode < i_router < i_writer < i_extra < i_anim


def test_disabled_skill_not_in_instruction(reg):
    assert "# Skill: Brand kit" in build_instruction(reg, "animated")
    reg.set_skill_extra("brand-kit", "BRAND-EXTRA")
    reg.set_skill_enabled("brand-kit", False)
    text = build_instruction(reg, "animated")
    assert "Brand kit" not in text
    assert "BRAND-EXTRA" not in text


def test_locked_skill_cannot_be_disabled(reg):
    import pytest
    from scenecraft.core.registry import RegistryError
    with pytest.raises(RegistryError):
        reg.set_skill_enabled("router", False)
    assert "# Skill: Router" in build_instruction(reg, "clips")


def test_skill_only_in_its_modes(reg):
    assert "Live recording" not in build_instruction(reg, "animated")
    assert "# Skill: Live recording" in build_instruction(reg, "live_demo")


def test_extra_instruction_does_not_modify_skill_file(reg):
    from pathlib import Path
    path = Path(reg.get_skill("clips").path) / "SKILL.md"
    before = path.read_bytes()
    reg.set_skill_extra("clips", "something else")
    assert path.read_bytes() == before


def test_only_connected_connections_listed(reg, monkeypatch):
    text = build_instruction(reg, "animated")
    assert "# Available connections" not in text  # nothing tested yet -> all 'disconnected'
    reg._set_status("ffmpeg", "local")
    text = build_instruction(reg, "animated")
    assert "- ffmpeg:" in text and "- playwright:" not in text


def test_all_modes_build(reg):
    for m in MODES:
        assert build_instruction(reg, m).strip()
