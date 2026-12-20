import pytest

from app.pipeline.highlights.selector import (
    Candidate,
    apply_llm_result,
    build_candidates,
    build_units,
    fill_metadata,
    heuristic_scores,
    pick_mood,
    select_clips,
    total_score,
)


def make_segments(lines: list[str], start: float = 0.0, word_sec: float = 0.35, seg_gap: float = 0.2):
    """Build a fake transcript: one segment per line, word timings evenly spaced."""
    segments = []
    t = start
    for idx, line in enumerate(lines):
        words = []
        for w in line.split():
            words.append({"start": round(t, 3), "end": round(t + word_sec, 3), "word": w, "prob": 0.95})
            t += word_sec
        segments.append({"id": idx, "start": words[0]["start"], "end": words[-1]["end"], "text": line, "words": words})
        t += seg_gap
    return segments


def test_build_units_splits_on_sentence_punctuation():
    segs = make_segments(["Hello there. How are you? I am fine!"])
    units = build_units(segs)
    assert [u.text for u in units] == ["Hello there.", "How are you?", "I am fine!"]
    assert units[0].start == 0.0
    assert units[-1].end > units[0].end


def test_build_units_rejoins_long_sentence_split_by_length():
    # One sentence with no punctuation, 40 words at 0.5 s each = 20 s -> split at 12 s, then re-joined.
    long_line = " ".join(["word"] * 40)
    segs = make_segments([long_line], word_sec=0.5)
    units = build_units(segs, max_unit_sec=12.0)
    assert len(units) == 1
    assert len(units[0].text.split()) == 40
    assert units[0].start == 0.0


def test_build_candidates_snaps_to_sentence_boundaries_and_length_range():
    # 10 sentences of about 3.5 s each = ~35 s
    lines = [f"This is sentence number {i} and it has a few words." for i in range(10)]
    segs = make_segments(lines, word_sec=0.4)
    units = build_units(segs)
    total = units[-1].end
    cands = build_candidates(units, total, min_sec=10, max_sec=16)
    assert cands, "expected candidates"
    for c in cands:
        assert c.start >= 0.0
        # boundaries snap to (sentence start - 0.12) and (sentence end + 0.30)
        assert any(abs(c.start - max(0.0, u.start - 0.12)) < 1e-6 for u in units)
        assert any(abs(c.end - min(total, u.end + 0.30)) < 1e-6 for u in units)
        assert c.duration <= 16 + 0.7
        assert c.duration >= 10 * 0.85 - 0.01
    # All candidates cover whole sentences, no clipped sentence text
    for c in cands:
        assert c.text.startswith(units[c.unit_start].text.split()[0])
        assert c.text.endswith(units[c.unit_end].text.split()[-1])


def test_build_candidates_tiny_source_gives_one_full_clip():
    segs = make_segments(["A very short clip with speech."])
    units = build_units(segs)
    total = units[-1].end
    cands = build_candidates(units, total, min_sec=20, max_sec=60)
    assert len(cands) == 1
    assert cands[0].start == 0.0
    assert abs(cands[0].end - total) < 0.05


def test_build_candidates_empty_units():
    assert build_candidates([], 100.0, 20, 60) == []


def test_heuristic_score_prefers_strong_hook_and_emotion():
    weak = Candidate(id=0, start=10, end=40, text="and then we went to the store and bought some things.", unit_start=0, unit_end=1)
    strong = Candidate(
        id=1, start=40, end=70,
        text="How did I turn $5 into a million? This crazy secret changed everything! You will not believe it.",
        unit_start=2, unit_end=3,
    )
    audio = {"hop": 0.5, "energy": [0.2] * 40 + [0.95] * 60 + [0.2] * 40, "speech": [1.0] * 140, "energy_mean": 0.5, "energy_std": 0.2, "laugh_times": []}
    weak_scores = heuristic_scores(weak, audio=audio, scene_times=[])
    strong_scores = heuristic_scores(strong, audio=audio, scene_times=[])
    assert strong_scores["hook"] > weak_scores["hook"]
    assert strong_scores["emotion"] > weak_scores["emotion"]
    assert total_score(strong_scores) > total_score(weak_scores)


def test_pick_mood():
    assert pick_mood({"humor": 8, "emotion": 5, "energy": 5, "hook": 5}, "laughing at this joke") == "funny"
    assert pick_mood({"humor": 2, "emotion": 4, "energy": 8, "hook": 5}, "let's go") == "energetic"
    assert pick_mood({"humor": 2, "emotion": 8, "energy": 4, "hook": 5}, "terrifying story") == "dramatic"
    assert pick_mood({"humor": 2, "emotion": 3, "energy": 3, "hook": 3}, "just talking slowly") == "chill"


def test_select_clips_prefers_high_score_and_avoids_overlap():
    cands = [
        Candidate(id=0, start=0, end=30, text="low", unit_start=0, unit_end=1, score=40),
        Candidate(id=1, start=200, end=230, text="best", unit_start=5, unit_end=6, score=90),
        Candidate(id=2, start=205, end=235, text="overlaps best", unit_start=6, unit_end=7, score=85),
        Candidate(id=3, start=100, end=130, text="good", unit_start=3, unit_end=4, score=70),
    ]
    chosen = select_clips(cands, num_clips=3)
    ids = [c.id for c in chosen]
    assert ids == [3, 1, 0] or ids == [0, 3, 1]  # sorted by start, no overlap
    assert 2 not in ids
    assert [c.start for c in chosen] == sorted(c.start for c in chosen)


def test_select_clips_respects_num_clips():
    cands = [Candidate(id=i, start=i * 50, end=i * 50 + 30, text="x", unit_start=i, unit_end=i, score=50 + i) for i in range(6)]
    chosen = select_clips(cands, num_clips=3)
    assert len(chosen) == 3
    assert {c.id for c in chosen} == {3, 4, 5}


def test_select_clips_returns_one_even_if_all_overlap():
    cands = [
        Candidate(id=0, start=0, end=30, text="a", unit_start=0, unit_end=1, score=50),
        Candidate(id=1, start=5, end=35, text="b", unit_start=0, unit_end=1, score=60),
    ]
    chosen = select_clips(cands, num_clips=5)
    assert len(chosen) == 1 and chosen[0].id == 1


def test_fill_metadata_generates_title_description_hashtags():
    cand = Candidate(id=0, start=0, end=30, text="The secret to building better habits is simple. Start tiny and stay consistent!", unit_start=0, unit_end=1)
    cand.scores = {"hook": 6, "emotion": 5, "humor": 2, "story": 5, "clarity": 6, "energy": 5, "visual": 5}
    cand.score = total_score(cand.scores)
    fill_metadata(cand)
    assert cand.title.startswith("The secret")
    assert len(cand.title) <= 64
    assert cand.description
    assert all(t.startswith("#") for t in cand.hashtags)
    assert 1 <= len(cand.hashtags) <= 5
    assert cand.mood in ("energetic", "chill", "dramatic", "funny", "inspiring")
    assert cand.hook


def test_apply_llm_result_blends_scores_and_metadata():
    cand = Candidate(id=3, start=0, end=30, text="some text here", unit_start=0, unit_end=1)
    cand.scores = {"hook": 4, "emotion": 4, "humor": 4, "story": 4, "clarity": 4, "energy": 5, "visual": 5}
    cand.score = total_score(cand.scores)
    before = cand.score
    apply_llm_result(cand, {
        "id": 3, "hook": 10, "emotion": 9, "humor": 7, "story": 9, "clarity": 9,
        "title": "AI title", "description": "AI description", "hashtags": ["#one", "two words", "!!!"],
        "hook_text": "The opening line", "mood": "funny",
    })
    assert cand.score > before
    assert cand.source == "llm"
    assert cand.title == "AI title"
    assert cand.description == "AI description"
    assert cand.hashtags == ["#one", "#twowords"]
    assert cand.hook == "The opening line"
    assert cand.mood == "funny"
    assert cand.scores["hook"] == 10.0


def test_apply_llm_result_ignores_bad_values():
    cand = Candidate(id=0, start=0, end=30, text="hello world", unit_start=0, unit_end=1)
    cand.scores = {"hook": 5, "emotion": 5, "humor": 5, "story": 5, "clarity": 5, "energy": 5, "visual": 5}
    cand.score = total_score(cand.scores)
    apply_llm_result(cand, {"hook": "not a number", "mood": "unknown", "hashtags": "nope", "title": ""})
    assert cand.scores["hook"] == 5.0
    assert cand.mood in ("energetic", "chill", "dramatic", "funny", "inspiring")
    assert cand.title  # heuristic fallback
