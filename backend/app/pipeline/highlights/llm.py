"""Optional LLM scoring and metadata with the Anthropic API.

Without ANTHROPIC_API_KEY (or when the call fails) the highlights stage uses the
heuristic scorer only, so the pipeline keeps working offline.
"""

from __future__ import annotations

import json
import logging
import re
from typing import Any

from ...config import Settings
from .selector import Candidate

log = logging.getLogger(__name__)

SYSTEM_PROMPT = (
    "You are a short-form video editor who finds the best moments in long videos for TikTok, Reels and Shorts. "
    "Score every candidate clip from 0 to 10 on: hook (does the first line stop the scroll), emotion, humor, "
    "story (does it have a clear arc), clarity (does it make sense without the rest of the video). "
    "Also write a short catchy title (max 60 characters), a one or two sentence description, 3 to 6 hashtags "
    "(lowercase, with the # sign, no spaces), the exact opening hook line (hook_text), and a mood: one of "
    "energetic, chill, dramatic, funny, inspiring. "
    "Reply with ONLY a JSON array. Each item: "
    '{"id": <number>, "hook": <0-10>, "emotion": <0-10>, "humor": <0-10>, "story": <0-10>, "clarity": <0-10>, '
    '"title": "...", "description": "...", "hashtags": ["#..."], "hook_text": "...", "mood": "..."}. '
    "Use the same id numbers that you receive. Do not include any text before or after the JSON."
)

BATCH_TIMEOUT_SEC = 90


def _extract_json_array(text: str) -> list[dict[str, Any]]:
    text = text.strip()
    start = text.find("[")
    end = text.rfind("]")
    if start == -1 or end == -1 or end <= start:
        raise ValueError("no JSON array in the reply")
    data = json.loads(text[start : end + 1])
    if not isinstance(data, list):
        raise ValueError("the reply is not a JSON array")
    return [item for item in data if isinstance(item, dict)]


class LLMScorer:
    def __init__(self, settings: Settings):
        self.settings = settings
        from anthropic import Anthropic  # imported lazily: optional dependency at runtime

        self.client = Anthropic(api_key=settings.anthropic_api_key, timeout=BATCH_TIMEOUT_SEC, max_retries=1)

    def score_batch(self, batch: list[Candidate]) -> dict[int, dict[str, Any]]:
        payload = [
            {
                "id": c.id,
                "duration_sec": round(c.duration, 1),
                "transcript": re.sub(r"\s+", " ", c.text)[:1100],
            }
            for c in batch
        ]
        message = self.client.messages.create(
            model=self.settings.anthropic_model,
            max_tokens=2500,
            system=SYSTEM_PROMPT,
            messages=[{"role": "user", "content": "Score these candidate clips:\n" + json.dumps(payload, ensure_ascii=False)}],
        )
        text = "".join(block.text for block in message.content if getattr(block, "type", "") == "text")
        items = _extract_json_array(text)
        out: dict[int, dict[str, Any]] = {}
        for item in items:
            try:
                out[int(item.get("id"))] = item  # type: ignore[arg-type]
            except (TypeError, ValueError):
                continue
        return out

    def score(self, candidates: list[Candidate]) -> int:
        """Score candidates in batches. Returns how many candidates got LLM scores."""
        from .selector import apply_llm_result

        batch_size = max(1, self.settings.llm_batch_size)
        updated = 0
        for offset in range(0, len(candidates), batch_size):
            batch = candidates[offset : offset + batch_size]
            try:
                results = self.score_batch(batch)
            except Exception as exc:  # network, quota, bad JSON: fall back to heuristic
                log.warning("LLM scoring failed for batch at %s: %s", offset, exc)
                continue
            for cand in batch:
                data = results.get(cand.id)
                if data is not None:
                    apply_llm_result(cand, data)
                    updated += 1
        return updated
