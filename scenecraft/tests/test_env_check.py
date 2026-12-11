import pytest
from scenecraft.core import env_check


def test_python_ok():
    assert env_check.check_python().ok


def test_run_all_returns_three_named_results():
    results = env_check.run_all()
    assert len(results) == 3
    assert all(r.name and r.detail for r in results)
    assert all(r.fix for r in results if not r.ok)


def test_missing_ffmpeg_gives_fix(monkeypatch):
    monkeypatch.setattr(env_check.tools, "find_tool", lambda _: None)
    r = env_check.check_ffmpeg()
    assert not r.ok and "ffmpeg" in r.fix.lower()


def test_probe_works_without_ffprobe(tmp_path, monkeypatch):
    """The packaged app ships only ffmpeg; durations/streams must be readable without ffprobe."""
    import subprocess

    from scenecraft.core import tools

    f = tmp_path / "a.mp4"
    subprocess.run([tools.require_tool("ffmpeg"), "-y", "-loglevel", "error", "-f", "lavfi", "-i", "testsrc=size=640x360:rate=25",
                    "-f", "lavfi", "-i", "sine=frequency=440", "-t", "3", "-pix_fmt", "yuv420p", str(f)], check=True)
    with_probe = tools.probe_media(f)
    real_which = tools.shutil.which
    monkeypatch.setattr(tools.shutil, "which", lambda name, path=None: None if name == "ffprobe" else real_which(name, path=path) if path else real_which(name))
    monkeypatch.setattr(tools, "_windows_path", lambda: "")
    no_probe = tools.probe_media(f)
    assert no_probe["width"] == 640 and no_probe["height"] == 360 and no_probe["has_audio"] is True
    assert no_probe["duration"] == pytest.approx(with_probe["duration"], abs=0.05)
    sd = tools.probe_stream_durations(f)
    assert sd["video"] == pytest.approx(3.0, abs=0.1) and sd["audio"] == pytest.approx(3.0, abs=0.1)
