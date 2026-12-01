"""Closed-loop control helpers: PID gain sets and loop state.

The studio can drive a motor in three ways:

``current``   send the slider value straight to the motor (open loop);
``speed``     one PID loop: rpm error -> current / voltage command;
``position``  cascade: angle error -> speed command -> current / voltage.

All loops work in the actuator unit of the model (A for C620/C610, mV for
GM6020) so tuned gains stay readable when you compare them with a scope.
"""

from __future__ import annotations

from dataclasses import dataclass, field

CONTROL_MODES = ("current", "speed", "position")

MODE_LABELS = {
    "current": "直控",
    "speed": "速度环",
    "position": "位置环",
}

UNIT_LABELS = {
    "current": "电流 / 电压",
    "speed": "转速",
    "position": "角度",
}


def clamp(value: float, low: float, high: float) -> float:
    return low if value < low else high if value > high else value


@dataclass
class PidGains:
    """One PID triple; the unit of ``kp``/``ki``/``kd`` is up to the loop."""

    kp: float = 0.0
    ki: float = 0.0
    kd: float = 0.0

    def as_list(self) -> list[float]:
        return [float(self.kp), float(self.ki), float(self.kd)]

    @staticmethod
    def from_any(value: object, default: "PidGains | None" = None) -> "PidGains":
        base = default or PidGains()
        if isinstance(value, PidGains):
            return PidGains(value.kp, value.ki, value.kd)
        if isinstance(value, dict):
            return PidGains(
                float(value.get("kp", base.kp)),
                float(value.get("ki", base.ki)),
                float(value.get("kd", base.kd)),
            )
        if isinstance(value, (list, tuple)) and len(value) >= 3:
            return PidGains(float(value[0]), float(value[1]), float(value[2]))
        return PidGains(base.kp, base.ki, base.kd)


@dataclass
class PidLoop:
    """Stateful controller: one instance per device and per loop."""

    gains: PidGains = field(default_factory=PidGains)
    integral: float = 0.0
    _prev_error: float | None = None

    def reset(self) -> None:
        self.integral = 0.0
        self._prev_error = None

    def update(
        self, error: float, dt: float, out_limit: float, deadband: float = 0.0
    ) -> float:
        """Return the clamped output for ``error`` over ``dt`` seconds.

        ``deadband`` stops the loop from chasing encoder noise around the
        setpoint; the integrator is decayed instead of frozen.
        """
        if dt <= 0.0:
            return 0.0
        if deadband > 0.0 and abs(error) <= deadband:
            self.integral *= 0.85
            self._prev_error = error
            return 0.0
        gains = self.gains
        proportional = gains.kp * error
        derivative = 0.0
        if self._prev_error is not None:
            derivative = gains.kd * (error - self._prev_error) / dt
        self._prev_error = error

        # Conditional integration keeps the integrator from winding up while
        # the actuator is already saturated in the same direction.
        candidate = proportional + gains.ki * self.integral + derivative
        if gains.ki:
            pushing = abs(candidate) >= out_limit and proportional * error > 0.0
            if not pushing:
                self.integral += error * dt
                if out_limit > 0:
                    bound = abs(out_limit / gains.ki)
                    self.integral = clamp(self.integral, -bound, bound)
        output = proportional + gains.ki * self.integral + derivative
        return clamp(output, -out_limit, out_limit)


def default_speed_gains(actuator_max: float, speed_max: float) -> PidGains:
    """Starting point: ~1.5× the actuator for a full-scale speed error."""
    if speed_max <= 0 or actuator_max <= 0:
        return PidGains(0.0, 0.0, 0.0)
    kp = actuator_max / speed_max * 1.5
    return PidGains(kp, kp * 2.5, 0.0)


def default_position_gains(speed_max: float, angle_span: float = 180.0) -> PidGains:
    """Position loop output is a speed command, so kp is rpm per degree.

    ``kp`` is rpm per degree and ``kd`` (rpm per deg/s) damps the overshoot
    that a 20 ms control period would otherwise produce.
    """
    if speed_max <= 0 or angle_span <= 0:
        return PidGains(0.0, 0.0, 0.0)
    return PidGains(1.5, 0.0, 0.06)


def wrap_degrees(previous: float, current: float) -> float:
    """Shortest signed delta between two 0..360 angle readings."""
    delta = (current - previous + 180.0) % 360.0 - 180.0
    if delta == -180.0:
        return 180.0
    return delta
