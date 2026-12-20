import pytest

from app.pipeline.render.captions import (
    STYLES,
    CaptionComposer,
    CaptionWord,
    Style,
    build_chunks,
    display_text,
    find_font_path,
    load_font,
    map_words_to_edited_timeline,
)


def _segments(words: list[tuple[float, float, str]], seg_id: int = 0):
    return [{
        "id": seg_id,
        "start": words[0][0],
        "end": words[-1][1],
        "text": " ".join(w[2] for w in words),
        "words": [{"start": s, "end": e, "word": w, "prob": 0.9} for s, e, w in words],
    }]


def test_all_eight_presets_exist():
    assert set(STYLES) == {"hormozi", "pop", "neon", "minimal", "karaoke", "boxed", "outline", "gradient"}
    for style in STYLES.values():
        assert isinstance(style, Style)
        assert style.size > 0 and style.max_words >= 2


def test_map_words_to_edited_timeline_removes_cut_words_and_shifts():
    segs = _segments([(10.0, 10.4, "one"), (10.5, 10.9, "two"), (14.0, 14.4, "three"), (14.5, 14.9, "four")])
    # clip starts at 10.0; keep [0, 1.0] and [3.9, 4.9] (the pause is cut)
    words = map_words_to_edited_timeline(segs, 10.0, 15.0, keeps=[[0.0, 1.0], [3.9, 4.9]])
    assert [w.text for w in words] == ["one", "two", "three", "four"]
    assert words[0].start == pytest.approx(0.0, abs=1e-3)
    assert words[1].start == pytest.approx(0.5, abs=1e-3)
    # "three" was at 14.0 -> clip-relative 4.0 -> inside second keep which starts at 3.9 and edited at 1.0
    assert words[2].start == pytest.approx(1.1, abs=1e-3)
    assert words[3].end <= 2.0 + 1e-3


def test_map_words_drops_words_in_removed_parts():
    segs = _segments([(0.0, 0.4, "keep1"), (2.0, 2.4, "cut"), (4.0, 4.4, "keep2")])
    words = map_words_to_edited_timeline(segs, 0.0, 5.0, keeps=[[0.0, 0.8], [3.8, 4.8]])
    assert [w.text for w in words] == ["keep1", "keep2"]
    assert words[1].start == pytest.approx(0.8 + 0.2, abs=1e-2)


def test_map_words_empty_keeps_uses_full_clip():
    segs = _segments([(5.0, 5.4, "hello"), (5.5, 5.9, "there")])
    words = map_words_to_edited_timeline(segs, 5.0, 6.0, keeps=[])
    assert [w.text for w in words] == ["hello", "there"]
    assert words[0].start == pytest.approx(0.0, abs=1e-3)


def test_display_text_uppercase_follows_style():
    assert display_text("Hello", STYLES["hormozi"]) == "HELLO"
    assert display_text("Hello", STYLES["minimal"]) == "Hello"


def test_build_chunks_limits_words_width_and_time():
    style = STYLES["hormozi"]
    font = load_font(style.font_kind, 80)
    assert find_font_path("heavy") is None or True  # font discovery must not crash
    words = [CaptionWord(i * 0.3, i * 0.3 + 0.25, f"word{i}") for i in range(12)]
    chunks = build_chunks(words, style, max_width=700, font=font)
    assert chunks
    flat = [w for c in chunks for w in c.words]
    assert [w.text for w in flat] == [w.text for w in words]  # every word is shown once, in order
    for c in chunks:
        assert len(c.words) <= style.max_words
        assert c.end > c.start
    for a, b in zip(chunks, chunks[1:]):
        assert a.end <= b.start + 1e-6  # no overlapping chunks


def test_build_chunks_handles_empty():
    style = STYLES["pop"]
    font = load_font(style.font_kind, 80)
    assert build_chunks([], style, 700, font) == []


def test_composer_frame_size_and_transparent_gaps():
    words = [CaptionWord(0.5, 0.9, "hello"), CaptionWord(1.0, 1.3, "world")]
    composer = CaptionComposer(words, "hormozi", 1080, 1920, fps=30)
    expected_bytes = composer.w * composer.h * 4
    assert composer.w % 2 == 0 and composer.h % 2 == 0
    assert composer.w == 540
    # Before the first caption: fully transparent
    blank = composer.frame(0.1)
    assert len(blank) == expected_bytes
    assert set(blank) == {0}
    # During a caption: something is drawn (alpha channel has non-zero bytes)
    drawn = composer.frame(0.6)
    assert len(drawn) == expected_bytes
    assert any(b != 0 for b in drawn[3::4])
    # After the last caption ends: transparent again
    after = composer.frame(5.0)
    assert set(after) == {0}


@pytest.mark.parametrize("style_name", sorted(STYLES))
def test_every_style_renders_without_error(style_name):
    words = [CaptionWord(0.0, 0.3, "make"), CaptionWord(0.35, 0.7, "it"), CaptionWord(0.75, 1.2, "punchy")]
    composer = CaptionComposer(words, style_name, 1080, 1920, fps=30)
    frame = composer.frame(0.8)  # active word, pop animation may be in progress
    assert len(frame) == composer.w * composer.h * 4
    assert any(b != 0 for b in frame[3::4])


def test_composer_landscape_band_fits_inside_frame():
    words = [CaptionWord(0.0, 1.0, "wide")]
    composer = CaptionComposer(words, "outline", 1920, 1080, fps=30)
    assert 0 <= composer.band_y <= 1080 - composer.band_full_h
    assert composer.w == 960
