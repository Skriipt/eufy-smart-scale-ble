"""Passive Eufy P2 and P2 Pro measurements. Composition bytes stay opaque."""

from __future__ import annotations

from .base import MeasurementEvent, MeasurementPhase, valid_heart_rate, valid_weight


def parse_p2_advertisement(
    raw: object, *, supports_heart_rate: bool
) -> MeasurementEvent | None:
    if not isinstance(raw, (bytes, bytearray, memoryview)):
        return None
    data = bytes(raw)
    if len(data) != 19 or data[6] != 0xCF:
        return None
    weight = int.from_bytes(data[9:11], "little") / 100
    if not valid_weight(weight):
        return None
    final = data[15] == 0
    heart_rate = None
    if supports_heart_rate and data[8] >> 6 == 0b11:
        candidate = data[7]
        if valid_heart_rate(candidate):
            heart_rate = candidate
    return MeasurementEvent(
        phase=MeasurementPhase.LOCKED if final else MeasurementPhase.LIVE,
        weight_kg=weight,
        heart_rate_bpm=heart_rate,
        status="locked" if final else "live",
    )
