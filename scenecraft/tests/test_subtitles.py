import re

from scenecraft.core.pipeline import subtitles as st

LONG = ("Scenecraft crée des vidéos de démonstration pour les logiciels. Écrivez vos notes en quelques secondes, étiquetez-les et "
        "retrouvez aussitôt ce que vous cherchez ! Mot_très_long_" + "x" * 50 + " am Ende.")


def test_wrap_respects_limits():
    for line in st.wrap_text(LONG):
        assert len(line) <= 42
    assert " ".join(st.wrap_text("a b c")) == "a b c"


def test_captions_have_max_two_lines_and_42_chars():
    caps = st.split_captions(LONG)
    assert caps and all(1 <= len(c) <= 2 for c in caps)
    assert all(len(ln) <= 42 for c in caps for ln in c)
    # all words preserved in order (a hard-split long word is only cut, never lost)
    joined = "".join("".join(c) for c in caps).replace(" ", "")
    assert joined == LONG.replace(" ", "")


def test_captions_do_not_span_sentences():
    caps = st.split_captions("Erster Satz. Zweiter Satz.")
    assert caps == [["Erster Satz."], ["Zweiter Satz."]]


def timed(text, start=0.3, voice=6.0):
    return st.proportional_times(text.split(), start, voice)


def test_proportional_times_monotonic_and_bounded():
    t = timed(LONG)
    assert t[0][1] == 0.3 and abs(t[-1][2] - 6.3) < 1e-6
    assert all(a[2] <= b[1] + 1e-9 for a, b in zip(t, t[1:]))


def test_build_captions_monotonic_inside_scene():
    text = "Schreiben Sie Notizen. Taggen Sie sie und finden Sie alles sofort."
    caps = st.build_captions(text, timed(text, 0.3, 4.0), scene_end=4.9)
    assert len(caps) == 2
    assert all(c.start < c.end for c in caps)
    assert all(a.end <= b.start + 1e-9 for a, b in zip(caps, caps[1:]))
    assert caps[-1].end <= 4.9 and caps[0].start >= 0.3
    assert st.validate_srt_rules(caps) == []


def test_srt_format():
    caps = [st.Caption(0.0, 1.5, ["Hallo"]), st.Caption(3661.25, 3662.0, ["Zweite", "Zeile"])]
    srt = st.to_srt(caps)
    assert srt.startswith("1\n00:00:00,000 --> 00:00:01,500\nHallo\n\n2\n01:01:01,250 --> 01:01:02,000\nZweite\nZeile")
    assert re.search(r"\n\n2\n", srt)


def test_align_uses_recognised_times_and_interpolates():
    words = "hoy abrimos ya una nueva nota".split()
    heard = [("Hoy", 0.1, 0.5), ("abrimos", 0.6, 0.9), ("una", 1.4, 1.6), ("nota", 2.5, 3.0)]  # 'ya','nueva' missed
    out = st.align_words(words, heard, start=10.0, duration=3.2)
    assert out[0][1] == 10.1 and out[1][2] == 10.9 and out[5][2] == 13.0
    # interpolated word sits between its neighbours
    assert out[1][2] <= out[2][1] <= out[2][2] <= out[3][1]
    assert all(a[1] <= b[1] for a, b in zip(out, out[1:]))


def test_align_falls_back_when_recognition_is_poor():
    words = "uno dos tres cuatro cinco seis".split()
    out = st.align_words(words, [("unrelated", 0, 1)], start=0.0, duration=6.0)
    assert out == st.proportional_times(words, 0.0, 6.0)
    assert st.align_words(words, [], 0.0, 6.0) == st.proportional_times(words, 0.0, 6.0)
