"""Ingest provider interface and registry.

An ingest provider fetches the source video for a job and returns its metadata.
Swap providers by registering a new class here.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Protocol

from ..base import StageContext


@dataclass
class IngestResult:
    path: Path
    title: str | None
    duration_sec: float
    width: int
    height: int
    fps: float


ProgressFn = Callable[[float, str], None]


class IngestProvider(Protocol):
    name: str

    def fetch(self, ctx: StageContext, dest_dir: Path, on_progress: ProgressFn) -> IngestResult:
        ...


_PROVIDERS: dict[str, IngestProvider] = {}


def register_provider(provider: IngestProvider) -> IngestProvider:
    _PROVIDERS[provider.name] = provider
    return provider


def get_provider(name: str) -> IngestProvider:
    if name not in _PROVIDERS:
        raise KeyError(f"No ingest provider registered for source type '{name}'")
    return _PROVIDERS[name]
