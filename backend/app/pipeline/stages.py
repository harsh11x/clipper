"""Single place that imports all stage modules so they register themselves."""

from __future__ import annotations

_imported = False


def import_stages() -> None:
    global _imported
    if _imported:
        return
    # Ingest providers + stage
    from .ingest import ytdlp as _ytdlp  # noqa: F401
    from .ingest import upload as _upload  # noqa: F401
    from .ingest import stage as _ingest_stage  # noqa: F401
    # Transcription stage
    from .transcribe import transcriber as _transcriber  # noqa: F401
    # Highlight detection (audio energy, scene changes, optional LLM scoring)
    from .highlights import stage as _highlights_stage  # noqa: F401
    # Face-tracked crop plans
    from .reframe import stage as _reframe_stage  # noqa: F401
    # Tight edits, punch-in zooms, SFX cues
    from .edit import stage as _edit_stage  # noqa: F401
    # Captions, music, FFmpeg render, ZIP
    from .render import stage as _render_stage  # noqa: F401

    _imported = True
