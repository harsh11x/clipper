"""Highlight candidate building, heuristic scoring and clip selection.

Pure functions only (no DB, no subprocess) so the logic is easy to test.
"""

from __future__ import annotations

import math
import re
from dataclasses import dataclass, field
from typing import Any

# ---------------------------------------------------------------------------
# Word lists for the heuristic scorer
# ---------------------------------------------------------------------------

HOOK_RE = re.compile(
    r"^(how|why|what|when|the reason|here'?s|this is|nobody|everyone|most people|if you|did you|have you|"
    r"stop|never|always|listen|imagine|secret|the truth|let me tell|3 |three |5 |five |\d+ (ways|things|tips|rules|steps))",
    re.I,
)
EMOTION_WORDS = {
    "amazing", "incredible", "crazy", "insane", "shocking", "unbelievable", "love", "loved", "hate", "hated",
    "terrifying", "scary", "afraid", "fear", "angry", "furious", "sad", "cried", "crying", "happy", "excited",
    "worst", "best", "never", "impossible", "mind", "blown", "unreal", "wild", "brutal", "painful", "beautiful",
    "inspiring", "powerful", "heartbreaking", "hilarious",
}
HUMOR_WORDS = {"funny", "laugh", "laughing", "laughs", "joke", "joking", "hilarious", "lol", "haha", "kidding", "ridiculous", "absurd"}
STORY_WORDS = {"because", "then", "suddenly", "finally", "until", "however", "but", "so", "when", "after", "before", "realized", "remember", "happened"}
INSPIRING_WORDS = {"dream", "success", "goal", "goals", "discipline", "growth", "better", "future", "believe", "mindset", "habit", "habits", "change", "win", "winner", "learn", "lesson"}
FILLER_WORDS = {"um", "uh", "umm", "uhh", "erm", "er", "hmm", "mmm", "ah", "eh"}
STOPWORDS = {
    "the", "a", "an", "and", "or", "but", "if", "of", "to", "in", "on", "at", "for", "with", "from", "by", "as",
    "is", "are", "was", "were", "be", "been", "being", "am", "do", "does", "did", "have", "has", "had", "will",
    "would", "can", "could", "should", "may", "might", "must", "that", "this", "these", "those", "it", "its",
    "i", "me", "my", "we", "us", "our", "you", "your", "he", "him", "his", "she", "her", "they", "them", "their",
    "what", "which", "who", "whom", "when", "where", "why", "how", "not", "no", "yes", "so", "then", "than",
    "just", "about", "into", "over", "after", "before", "all", "any", "some", "more", "most", "very", "too",
    "there", "here", "out", "up", "down", "off", "again", "also", "get", "got", "go", "going", "want", "know",
    "like", "really", "one", "two", "thing", "things", "lot", "now", "right", "well", "okay", "ok", "yeah",
}

_SENTENCE_END_RE = re.compile(r"[.!?…][\"')\]]*$")


@dataclass
class Unit:
    """A sentence-sized piece of speech. Clip boundaries snap to these."""

    start: float
    end: float
    text: str
    complete: bool = True  # False when the unit was split only because it became too long


@dataclass
class Candidate:
    id: int
    start: float
    end: float
    text: str
    unit_start: int
    unit_end: int
    scores: dict[str, float] = field(default_factory=dict)
    score: float = 0.0
    title: str = ""
    description: str = ""
    hashtags: list[str] = field(default_factory=list)
    hook: str = ""
    mood: str = "energetic"
    source: str = "heuristic"

    @property
    def duration(self) -> float:
        return self.end - self.start


def clean_word(text: str) -> str:
    return re.sub(r"^[^A-Za-z0-9']+|[^A-Za-z0-9']+$", "", text or "").lower()


def build_units(segments: list[dict[str, Any]], max_unit_sec: float = 12.0) -> list[Unit]:
    """Split transcript segments into sentence-like units using word timings and punctuation."""
    units: list[Unit] = []
    for seg in segments:
        words = seg.get("words") or []
        if not words:
            text = (seg.get("text") or "").strip()
            if text:
                units.append(Unit(float(seg["start"]), float(seg["end"]), text))
            continue
        cur: list[dict[str, Any]] = []
        for w in words:
            cur.append(w)
            word_text = (w.get("word") or "").strip()
            span = float(cur[-1]["end"]) - float(cur[0]["start"])
            if _SENTENCE_END_RE.search(word_text):
                units.append(_unit_from_words(cur, complete=True))
                cur = []
            elif span >= max_unit_sec:
                # Long sentence without punctuation: split it, and mark it for re-joining.
                units.append(_unit_from_words(cur, complete=False))
                cur = []
        if cur:
            units.append(_unit_from_words(cur, complete=True))

    # Re-join pieces of a sentence that was split only because it was too long.
    merged: list[Unit] = []
    for u in units:
        if merged and not merged[-1].complete:
            merged[-1] = _join_units(merged[-1], u)
        else:
            merged.append(u)
    return merged


def _join_units(a: Unit, b: Unit) -> Unit:
    text = (a.text + " " + b.text).strip()
    return Unit(start=a.start, end=max(a.end, b.end), text=text, complete=b.complete)


def _unit_from_words(words: list[dict[str, Any]], *, complete: bool = True) -> Unit:
    start = float(words[0]["start"])
    end = float(words[-1]["end"])
    text = ""
    for w in words:
        t = (w.get("word") or "").strip()
        if not t:
            continue
        if not text or t in (".", ",", "!", "?", ";", ":", "…") or text.endswith(("—", "-")):
            text += t
        else:
            text += " " + t
    return Unit(start, end, text.strip(), complete=complete)


def build_candidates(
    units: list[Unit],
    source_duration: float,
    min_sec: float,
    max_sec: float,
) -> list[Candidate]:
    """Sliding windows over sentence units. Boundaries snap to sentence edges."""
    if not units or source_duration <= 0:
        return []
    # Clamp the requested range to what the source can give.
    effective_min = min(min_sec, max(3.0, source_duration - 0.5))
    effective_max = min(max_sec, source_duration)

    def snapped(i: int, j: int) -> tuple[float, float]:
        start = max(0.0, units[i].start - 0.12)
        end = min(source_duration, units[j].end + 0.30)
        return start, end

    candidates: list[Candidate] = []
    n = len(units)
    seen: set[tuple[int, int]] = set()
    for i in range(n):
        if units[i].start >= source_duration:
            break
        # Skip starts inside a long pause > 1.2s so clips open on speech.
        for j in range(i, n):
            start, end = snapped(i, j)
            dur = end - start
            if dur > effective_max and j > i:
                break
            if dur >= effective_min * 0.85 and dur <= effective_max + 0.6:
                key = (i, j)
                if key not in seen:
                    seen.add(key)
                    text = " ".join(u.text for u in units[i : j + 1]).strip()
                    candidates.append(Candidate(id=len(candidates), start=round(start, 3), end=round(end, 3), text=text, unit_start=i, unit_end=j))
            if dur > effective_max:
                break

    # Tiny source (shorter than the minimum clip length): one clip over the whole speech.
    if not candidates:
        start, end = snapped(0, n - 1)
        if end - start >= 1.0:
            text = " ".join(u.text for u in units).strip()
            candidates.append(Candidate(id=0, start=round(start, 3), end=round(end, 3), text=text, unit_start=0, unit_end=n - 1))
    return candidates


# ---------------------------------------------------------------------------
# Audio / visual signal lookup helpers
# ---------------------------------------------------------------------------


def _window_values(times: list[float], hop: float, values: list[float], start: float, end: float) -> list[float]:
    if not values or hop <= 0:
        return []
    a = max(0, int(start / hop))
    b = min(len(values), int(math.ceil(end / hop)))
    return values[a:b]


def scene_count(scene_times: list[float], start: float, end: float) -> int:
    return sum(1 for t in scene_times if start <= t <= end)


def laugh_score(laugh_times: list[float], start: float, end: float) -> float:
    """0..1: how much laugh-like sound falls inside the window."""
    if not laugh_times:
        return 0.0
    inside = sum(1 for t in laugh_times if start <= t <= end)
    return min(1.0, inside / max(1.0, (end - start) / 6.0))


def heuristic_scores(candidate: Candidate, audio: dict[str, Any] | None = None, scene_times: list[float] | None = None) -> dict[str, float]:
    """Return 0..10 scores for hook, emotion, humor, story, clarity, plus audio/visual signals."""
    audio = audio or {}
    scene_times = scene_times or []
    text = candidate.text
    lower = text.lower()
    words = re.findall(r"[A-Za-z0-9']+", lower)
    word_count = max(1, len(words))
    sentences = [s.strip() for s in re.split(r"(?<=[.!?])\s+", text.strip()) if s.strip()]
    first = sentences[0].lower() if sentences else lower
    dur = max(0.5, candidate.duration)

    # Hook: strong opener, question, number, second person.
    hook = 2.0
    if HOOK_RE.search(first.strip()):
        hook += 4.0
    if "?" in first:
        hook += 1.5
    if "you" in first or "your" in first:
        hook += 1.2
    if re.search(r"\b\d+\b", first):
        hook += 1.0

    # Emotion: emotional words and exclamations.
    emo_hits = sum(1 for w in words if w in EMOTION_WORDS)
    emotion = min(10.0, 2.0 + emo_hits * 1.1 + min(2.0, text.count("!") * 0.8))

    # Humor: funny words + laugh-like audio.
    hum_hits = sum(1 for w in words if w in HUMOR_WORDS)
    laugh = laugh_score(audio.get("laugh_times") or [], candidate.start, candidate.end)
    humor = min(10.0, 1.5 + hum_hits * 2.0 + laugh * 5.0)

    # Story: narrative connectors and length.
    story_hits = sum(1 for w in words if w in STORY_WORDS)
    story = min(10.0, 2.5 + min(4.0, story_hits * 0.7) + (2.0 if 20 <= dur <= 55 else 0.5))

    # Clarity / standalone: speech density inside the window.
    energy = _window_values(audio.get("hop", 0.5), audio.get("hop", 0.5), audio.get("speech") or [], candidate.start, candidate.end)
    speech_density = (sum(energy) / len(energy)) if energy else min(1.0, word_count / (dur * 2.2))
    clarity = min(10.0, 3.0 + speech_density * 5.0 + (2.0 if sentences and sentences[0][:1].isupper() else 0.0))

    # Audio energy lift (0..10) compared with the rest of the video.
    energy_score = 5.0
    ew = _window_values(audio.get("hop", 0.5), audio.get("hop", 0.5), audio.get("energy") or [], candidate.start, candidate.end)
    if ew:
        mean_all = float(audio.get("energy_mean", 0.0))
        std_all = float(audio.get("energy_std", 0.0)) or 1e-6
        lift = (sum(ew) / len(ew) - mean_all) / std_all
        energy_score = max(0.0, min(10.0, 5.0 + lift * 2.5))

    # Visual activity (0..10): scene changes per 10 seconds.
    scenes = scene_count(scene_times, candidate.start, candidate.end)
    visual = max(0.0, min(10.0, 4.0 + scenes * 10.0 / dur))

    return {
        "hook": round(hook, 2),
        "emotion": round(emotion, 2),
        "humor": round(humor, 2),
        "story": round(story, 2),
        "clarity": round(clarity, 2),
        "energy": round(energy_score, 2),
        "visual": round(visual, 2),
    }


WEIGHTS = {"hook": 0.28, "emotion": 0.18, "humor": 0.12, "story": 0.16, "clarity": 0.14, "energy": 0.08, "visual": 0.04}


def total_score(scores: dict[str, float]) -> float:
    value = sum(scores.get(k, 0.0) * w for k, w in WEIGHTS.items()) * 10.0
    return round(max(0.0, min(100.0, value)), 1)


def pick_mood(scores: dict[str, float], text: str) -> str:
    lower = text.lower()
    if scores.get("humor", 0) >= 6.5:
        return "funny"
    if sum(1 for w in INSPIRING_WORDS if re.search(rf"\b{re.escape(w)}\b", lower)) >= 2 and scores.get("energy", 0) < 6.5:
        return "inspiring"
    if scores.get("emotion", 0) >= 7.0 and scores.get("energy", 0) < 6.0:
        return "dramatic"
    if scores.get("energy", 0) >= 6.2 or scores.get("hook", 0) >= 7.0:
        return "energetic"
    return "chill"


def keywords(text: str, limit: int = 5) -> list[str]:
    counts: dict[str, int] = {}
    for w in re.findall(r"[A-Za-z][A-Za-z']+", text.lower()):
        if len(w) < 4 or w in STOPWORDS:
            continue
        counts[w] = counts.get(w, 0) + 1
    ranked = sorted(counts.items(), key=lambda kv: (-kv[1], -len(kv[0]), kv[0]))
    return [w for w, _ in ranked[:limit]]


def key_phrases(text: str, limit: int = 4) -> list[str]:
    """Content phrases for hashtags: repeated single words and two-word phrases.

    Phrases are returned as one lowercase token ("personal" + "growth" -> "personalgrowth")
    so they work as hashtags. No phrase shares a word with an earlier phrase.
    """
    content = [
        w for w in (clean_word(t) for t in re.findall(r"[A-Za-z][A-Za-z']+", text))
        if len(w) >= 4 and w not in STOPWORDS
    ]
    items: dict[str, tuple[float, tuple[str, ...]]] = {}
    for w in content:
        score, _ = items.get(w, (0.0, (w,)))
        items[w] = (score + 1.0, (w,))
    for a, b in zip(content, content[1:]):
        if a == b:
            continue
        key = a + b
        score, _ = items.get(key, (0.0, (a, b)))
        items[key] = (score + 1.8, (a, b))
    ranked = sorted(items.items(), key=lambda kv: (-kv[1][0], -len(kv[0]), kv[0]))
    chosen: list[str] = []
    used: set[str] = set()
    for phrase, (_, words) in ranked:
        if any(w in used for w in words):
            continue
        chosen.append(phrase)
        used.update(words)
        if len(chosen) >= limit:
            break
    return chosen


def _title_sentence_score(sentence: str) -> float:
    low = sentence.lower().strip()
    score = 0.0
    if HOOK_RE.search(low):
        score += 3.0
    if "?" in sentence:
        score += 2.5
    if re.search(r"\b(you|your|never|always|secret|truth|nobody|everyone)\b", low):
        score += 1.2
    if re.search(r"\b\d+\b", sentence):
        score += 0.8
    if sentence.count("!") >= 1:
        score += 0.5
    wc = len(sentence.split())
    if 4 <= wc <= 14:
        score += 1.0
    elif wc > 24:
        score -= 1.5
    return score


def heuristic_title(text: str, max_len: int = 62) -> str:
    """Pick the strongest opening line (a question, a hook or a bold claim) as the title."""
    sentences = [s.strip() for s in re.split(r"(?<=[.!?])\s+", text.strip()) if s.strip()]
    if not sentences:
        return "Untitled clip"
    idx = 0
    best = _title_sentence_score(sentences[0])
    for i in range(1, min(3, len(sentences))):
        score = _title_sentence_score(sentences[i])
        if score > best + 0.5:
            idx, best = i, score
    first = sentences[idx]
    if len(first) < 12 and idx + 1 < len(sentences):
        first = first + " " + sentences[idx + 1]
    first = re.sub(r"\s+", " ", first).strip().strip("\"'")
    first = first.rstrip(".,;:!? ")
    if len(first) > max_len:
        cut = first[: max_len - 1].rsplit(" ", 1)[0].rstrip(",;:")
        first = cut + "…"
    if first:
        first = first[0].upper() + first[1:]
    return first or "Untitled clip"


def heuristic_hashtags(text: str, mood: str, limit: int = 5) -> list[str]:
    tags = ["#" + p for p in key_phrases(text, max(0, limit - 1))]
    mood_tags = {"energetic": "#energy", "chill": "#vibes", "dramatic": "#storytime", "funny": "#funny", "inspiring": "#motivation"}
    mood_tag = mood_tags.get(mood, "#clips")
    if mood_tag not in tags:
        tags.append(mood_tag)
    return tags[:limit]


def heuristic_description(text: str) -> str:
    clean = re.sub(r"\s+", " ", text).strip()
    if len(clean) <= 180:
        return clean
    return clean[:177].rsplit(" ", 1)[0].rstrip(",;:") + "…"


def snap_units_to_range(units: list[Unit], min_sec: float, max_sec: float, source_duration: float) -> list[Candidate]:
    return build_candidates(units, source_duration, min_sec, max_sec)


def overlap_ratio(a: Candidate, b: Candidate) -> float:
    inter = max(0.0, min(a.end, b.end) - max(a.start, b.start))
    shorter = max(1e-6, min(a.duration, b.duration))
    return inter / shorter


def select_clips(candidates: list[Candidate], num_clips: int, max_overlap: float = 0.22) -> list[Candidate]:
    """Pick the best clips, preferring clips that do not overlap each other."""
    ranked = sorted(candidates, key=lambda c: (-c.score, -c.duration, c.id))
    chosen: list[Candidate] = []
    for cand in ranked:
        if any(overlap_ratio(cand, other) > max_overlap for other in chosen):
            continue
        chosen.append(cand)
        if len(chosen) >= num_clips:
            break
    if not chosen and ranked:
        chosen = ranked[:1]
    chosen.sort(key=lambda c: c.start)
    return chosen


def fill_metadata(candidate: Candidate) -> Candidate:
    """Heuristic title, description, hashtags and mood. Used directly or as a fallback."""
    if not candidate.hook:
        candidate.hook = heuristic_title(candidate.text, 80)
    if not candidate.mood:
        candidate.mood = pick_mood(candidate.scores, candidate.text)
    if not candidate.title:
        candidate.title = heuristic_title(candidate.text)
    if not candidate.description:
        candidate.description = heuristic_description(candidate.text)
    if not candidate.hashtags:
        candidate.hashtags = heuristic_hashtags(candidate.text, candidate.mood)
    return candidate


def apply_llm_result(candidate: Candidate, data: dict[str, Any]) -> None:
    """Blend one LLM scoring object into a candidate. Unknown keys are ignored safely."""
    num_keys = ("hook", "emotion", "humor", "story", "clarity")
    llm_scores: dict[str, float] = {}
    for k in num_keys:
        try:
            llm_scores[k] = max(0.0, min(10.0, float(data.get(k, candidate.scores.get(k, 5.0)))))
        except (TypeError, ValueError):
            llm_scores[k] = candidate.scores.get(k, 5.0)
    llm_total = total_score({**candidate.scores, **llm_scores})
    candidate.scores.update(llm_scores)
    candidate.score = round(0.8 * llm_total + 0.2 * candidate.score, 1)
    candidate.source = "llm"
    title = str(data.get("title") or "").strip()
    if title:
        candidate.title = title[:90]
    desc = str(data.get("description") or "").strip()
    if desc:
        candidate.description = desc[:400]
    tags = data.get("hashtags")
    if isinstance(tags, list):
        clean_tags: list[str] = []
        for t in tags[:6]:
            t = re.sub(r"[^A-Za-z0-9_]", "", str(t)).strip("_")
            if t:
                clean_tags.append("#" + t)
        if clean_tags:
            candidate.hashtags = clean_tags
    hook = str(data.get("hook_text") or "").strip()
    if hook:
        candidate.hook = hook[:120]
    mood = str(data.get("mood") or "").strip().lower()
    if mood in ("energetic", "chill", "dramatic", "funny", "inspiring"):
        candidate.mood = mood
    fill_metadata(candidate)
