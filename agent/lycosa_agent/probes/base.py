"""The shape every probe returns, and small parsing helpers."""

from __future__ import annotations

import math
from dataclasses import dataclass, field
from typing import Any, Literal

Confidence = Literal["high", "medium", "low"]

GB = 1024**3


@dataclass
class ProbeResult:
    """What a probe found, how sure it is, where it looked, and what failed."""

    value: Any
    confidence: Confidence
    source: str
    error: str | None = None
    notes: list[str] = field(default_factory=list)

    def summary(self) -> dict[str, Any]:
        return {
            "confidence": self.confidence,
            "source": self.source,
            "error": self.error,
        }


def gb(value_bytes: float | int | None, digits: int = 1) -> float | None:
    """Bytes → GiB, rounded; unknown stays unknown (never zero)."""
    if value_bytes is None:
        return None
    try:
        number = float(value_bytes)
    except (TypeError, ValueError):
        return None
    if not math.isfinite(number) or number <= 0:
        return None
    return round(number / GB, digits)


def to_int(text: Any, base: int = 10) -> int | None:
    try:
        return int(str(text).strip(), base)
    except (TypeError, ValueError):
        return None


def to_float(text: Any) -> float | None:
    try:
        number = float(str(text).strip())
    except (TypeError, ValueError):
        return None
    return number if math.isfinite(number) else None
