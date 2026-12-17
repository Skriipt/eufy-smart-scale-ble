"""Generic weighing-session state for all supported Eufy scales."""

from __future__ import annotations

from collections.abc import Callable
from contextlib import suppress
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

from .body_composition import BodyMeasurement
from .models import ScaleState
from .protocols.base import MeasurementEvent, MeasurementPhase

StateCallback = Callable[[ScaleState], None]
Clock = Callable[[], datetime]
_SAME_SESSION_WINDOW = timedelta(seconds=30)


def _utcnow() -> datetime:
    return datetime.now(UTC)


@dataclass(slots=True, repr=False)
class WeighingSession:
    """Short-lived pairing inputs independent of sensor and callback lifetimes."""

    phase: MeasurementPhase | None = None
    weight: float | None = None
    impedance: float | None = None
    impedance_at: datetime | None = None
    locked_at: datetime | None = None
    live_at: datetime | None = None

    def clear(self) -> None:
        self.phase = None
        self.weight = self.impedance = None
        self.locked_at = self.impedance_at = self.live_at = None

    def expire(self, now: datetime) -> None:
        since = self.locked_at or self.live_at or self.impedance_at
        if since is not None and not timedelta() <= now - since <= _SAME_SESSION_WINDOW:
            self.clear()


class EufyScaleDevice:
    def __init__(
        self,
        *,
        now: Clock = _utcnow,
        restored_measurement: BodyMeasurement | None = None,
        session: WeighingSession | None = None,
    ) -> None:
        self._now = now
        # RestoreSensor owns the latest raw values. A persisted composition pair
        # may predate a newer weight-only measurement and must not overwrite it.
        self._state = ScaleState(body_measurement=restored_measurement)
        self._callbacks: list[StateCallback] = []
        self._session = session if session is not None else WeighingSession()
        self._session.expire(self._now())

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
            now = self._now()
            self._session.expire(now)
            status = event.status or event.phase.value
            if event.phase is MeasurementPhase.LIVE:
                if (
                    self._session.phase is not MeasurementPhase.LIVE
                    or self._weight_changed(event)
                ):
                    self._session.clear()
                if event.weight_kg is not None:
                    # The next frame may contain only impedance. Remember which
                    # live weight it belongs to until the final weight arrives.
                    self._session.weight = event.weight_kg
                    self._session.live_at = now
                if event.impedance_ohm is not None:
                    self._session.impedance = event.impedance_ohm
                    self._session.impedance_at = now
            else:
                complete = self._accept_final(event, now)
                if event.weight_kg is not None:
                    weight = event.weight_kg
                    timestamp = self._session.locked_at
                if event.impedance_ohm is not None:
                    impedance = event.impedance_ohm
                if complete is not None:
                    pair = complete
                    impedance = complete.impedance_ohm
            self._session.phase = event.phase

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
            self._session.weight is not None
            and event.weight_kg is not None
            and event.weight_kg != self._session.weight
        )

    def _accept_final(
        self, event: MeasurementEvent, now: datetime
    ) -> BodyMeasurement | None:
        """Track an end weight or impedance, returning only a fresh matching pair."""
        if self._weight_changed(event) or self._new_lock_after_analysis(event):
            self._session.clear()
        if event.weight_kg is not None:
            self._session.weight = event.weight_kg
            if self._session.locked_at is None:
                self._session.locked_at = now
        if event.impedance_ohm is not None:
            self._session.impedance = event.impedance_ohm
            self._session.impedance_at = now
        if (
            self._session.weight is None
            or self._session.impedance is None
            or self._session.impedance_at is None
            or self._session.locked_at is None
            or abs(self._session.impedance_at - self._session.locked_at)
            > _SAME_SESSION_WINDOW
        ):
            return None
        return BodyMeasurement(
            self._session.weight, self._session.impedance, self._session.locked_at
        )

    def _new_lock_after_analysis(self, event: MeasurementEvent) -> bool:
        """A progressing P3 counter can start a new lock at the same weight."""
        return (
            event.phase is MeasurementPhase.LOCKED
            and self._session.locked_at is not None
            and (
                self._session.phase is MeasurementPhase.COMPLETE
                or (
                    self._session.phase is MeasurementPhase.IMPEDANCE
                    and event.sequence is not None
                )
            )
        )
