"""Generic weighing-session state for all supported Eufy scales."""

from __future__ import annotations

from collections.abc import Callable
from contextlib import suppress
from datetime import UTC, datetime, timedelta

from .body_composition import BodyMeasurement
from .models import ScaleState
from .protocols.base import MeasurementEvent, MeasurementPhase

StateCallback = Callable[[ScaleState], None]
Clock = Callable[[], datetime]
_SAME_SESSION_WINDOW = timedelta(seconds=30)


def _utcnow() -> datetime:
    return datetime.now(UTC)


class EufyScaleDevice:
    def __init__(
        self,
        *,
        now: Clock = _utcnow,
        restored_measurement: BodyMeasurement | None = None,
    ) -> None:
        self._now = now
        # RestoreSensor owns the latest raw values. A persisted composition pair
        # may predate a newer weight-only measurement and must not overwrite it.
        self._state = ScaleState(body_measurement=restored_measurement)
        self._callbacks: list[StateCallback] = []
        self._session_phase: MeasurementPhase | None = None
        self._session_weight: float | None = None
        self._session_impedance: float | None = None
        self._session_impedance_at: datetime | None = None
        self._session_time: datetime | None = None

    @property
    def state(self) -> ScaleState:
        return self._state

    def register_callback(self, callback: StateCallback) -> Callable[[], None]:
        self._callbacks.append(callback)
        removed = False

        def unsubscribe() -> None:
            nonlocal removed
            if removed:
                return
            removed = True
            with suppress(ValueError):
                self._callbacks.remove(callback)

        return unsubscribe

    def begin_session(self) -> None:
        self._session_phase = None
        self._session_weight = None
        self._session_impedance = None
        self._session_impedance_at = None
        self._session_time = None

    def process_event(self, event: MeasurementEvent) -> bool:
        previous = self._state
        has_measurement = event.weight_kg is not None or event.impedance_ohm is not None
        # Auxiliary values never start or end a weighing session.
        weight = previous.weight_kg
        impedance = previous.impedance_ohm
        timestamp = previous.last_measurement_at
        pair = previous.body_measurement
        status = previous.packet_status
        if has_measurement:
            status = event.status or event.phase.value
            if event.phase is MeasurementPhase.LIVE:
                if (
                    self._session_phase is not MeasurementPhase.LIVE
                    or self._weight_changed(event)
                ):
                    self.begin_session()
                if event.impedance_ohm is not None:
                    # Only carry this reading into a lock for the same weight.
                    self._session_weight = event.weight_kg
                    self._session_impedance = event.impedance_ohm
                    self._session_impedance_at = self._now()
            else:
                complete = self._accept_final(event)
                if event.weight_kg is not None:
                    weight = event.weight_kg
                    timestamp = self._session_time
                if event.impedance_ohm is not None:
                    impedance = event.impedance_ohm
                if complete is not None:
                    pair = complete
                    impedance = complete.impedance_ohm
            self._session_phase = event.phase

        updated = ScaleState(
            real_time_weight_kg=event.weight_kg
            if event.weight_kg is not None
            else previous.real_time_weight_kg,
            weight_kg=weight,
            impedance_ohm=impedance,
            heart_rate_bpm=event.heart_rate_bpm
            if event.heart_rate_bpm is not None
            else previous.heart_rate_bpm,
            battery_percent=event.battery_percent
            if event.battery_percent is not None
            else previous.battery_percent,
            last_measurement_at=timestamp,
            packet_status=status,
            sequence=event.sequence
            if has_measurement and event.sequence is not None
            else previous.sequence,
            body_measurement=pair,
        )
        if updated == previous:
            return False
        self._state = updated
        for callback in tuple(self._callbacks):
            callback(updated)
        return True

    def _weight_changed(self, event: MeasurementEvent) -> bool:
        return (
            self._session_weight is not None
            and event.weight_kg is not None
            and event.weight_kg != self._session_weight
        )

    def _accept_final(self, event: MeasurementEvent) -> BodyMeasurement | None:
        """Track an end weight or impedance, returning only a fresh matching pair."""
        now = self._now()
        if (
            self._weight_changed(event)
            or (
                self._session_time is not None
                and not (
                    timedelta() <= now - self._session_time <= _SAME_SESSION_WINDOW
                )
            )
            or (
                event.phase is MeasurementPhase.LOCKED
                and self._session_phase is MeasurementPhase.COMPLETE
            )
        ):
            self.begin_session()
        if event.weight_kg is not None:
            self._session_weight = event.weight_kg
            if self._session_time is None:
                self._session_time = now
        if event.impedance_ohm is not None:
            self._session_impedance = event.impedance_ohm
            self._session_impedance_at = now
        if (
            self._session_weight is None
            or self._session_impedance is None
            or self._session_impedance_at is None
            or self._session_time is None
            or abs(self._session_impedance_at - self._session_time)
            > _SAME_SESSION_WINDOW
        ):
            return None
        return BodyMeasurement(
            self._session_weight, self._session_impedance, self._session_time
        )
