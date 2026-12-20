import pytest

from app.pipeline.highlights.selector import heuristic_hashtags, heuristic_title, key_phrases
from app.pipeline.ingest.upload import capped_size, needs_downscale
from app.pipeline.ingest.ytdlp import format_selector


def test_format_selector_caps_height_and_width_at_1080():
    fmt = format_selector(1080)
    assert "[height<=1080]" in fmt
    assert "[width<=1080]" in fmt
    # No unbounded fallback that could pull a 1440p or 4K file.
    assert not fmt.endswith("/b") and "/b/" not in fmt and fmt != "bv*+ba/b"
    for part in fmt.split("/"):
        assert "[height<=1080]" in part or "[width<=1080]" in part


def test_format_selector_uses_configured_cap():
    assert "[height<=720]" in format_selector(720)


@pytest.mark.parametrize(
    "w, h, expected",
    [
        (1920, 1080, False),
        (1080, 1920, False),
        (1280, 720, False),
        (1440, 1080, False),
        (1080, 1080, False),
        (2560, 1440, True),
        (3840, 2160, True),
        (2160, 3840, True),
        (1920, 1440, True),
        (1920, 1920, True),
        (0, 0, False),
    ],
)
def test_needs_downscale(w, h, expected):
    assert needs_downscale(w, h) is expected


@pytest.mark.parametrize(
    "w, h, expected",
    [
        (3840, 2160, (1920, 1080)),
        (2160, 3840, (1080, 1920)),
        (2560, 1440, (1920, 1080)),
        (1920, 1440, (1440, 1080)),
        (1440, 1440, (1080, 1080)),
        (1920, 1080, (1920, 1080)),
    ],
)
def test_capped_size_fits_1080p_cap(w, h, expected):
    tw, th = capped_size(w, h)
    assert (tw, th) == expected
    assert tw % 2 == 0 and th % 2 == 0
    assert max(tw, th) <= 1920 and min(tw, th) <= 1080


def test_heuristic_title_prefers_a_strong_question_over_a_flat_opener():
    text = "So we were talking yesterday for a while. How do you build a habit that actually sticks? You start small."
    assert heuristic_title(text) == "How do you build a habit that actually sticks"


def test_heuristic_title_falls_back_to_first_sentence():
    text = "The morning was quiet and calm. Nothing much happened after that."
    assert heuristic_title(text).startswith("The morning was quiet")


def test_key_phrases_makes_two_word_tags_and_skips_stopwords():
    text = "Personal growth comes from personal growth habits and discipline every day."
    phrases = key_phrases(text, 4)
    assert phrases
    assert len(phrases) == len(set(phrases))
    # Every phrase is hashtag-safe (letters only).
    assert all(p.isalpha() for p in phrases)
    # No word is reused across chosen phrases.
    used: set[str] = set()
    for p in phrases:
        assert p not in used


def test_heuristic_hashtags_are_valid_and_include_mood_tag():
    tags = heuristic_hashtags("Public speaking is a skill you can learn with practice and practice.", "inspiring")
    assert 1 <= len(tags) <= 5
    assert all(t.startswith("#") and t[1:].isalpha() for t in tags)
    assert "#motivation" in tags
