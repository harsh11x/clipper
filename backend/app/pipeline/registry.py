"""Stage registry. A stage exists in the pipeline only when it is registered here."""

from __future__ import annotations

from collections.abc import Callable

from .base import StageContext

StageFn = Callable[[StageContext], dict]

REGISTRY: dict[str, StageFn] = {}


def register_stage(name: str) -> Callable[[StageFn], StageFn]:
    def decorator(fn: StageFn) -> StageFn:
        REGISTRY[name] = fn
        return fn

    return decorator
