"""A ROS 2 adapter scaffold. `RobotBackend` is what a real ROS 2 node (rclpy publishing /cmd_vel, reading /odom) would implement. Here the only backend is a
simulator, so everything is testable with no robot. The adapter is OFF by default; every motion is clamped to small limits, needs the strictest
confirmation, and an emergency stop always works."""

import math
from dataclasses import dataclass
from typing import Protocol

MAX_LINEAR = 0.3          # metres per second
MAX_ANGULAR = 0.8         # radians per second
MAX_SECONDS = 5.0


class RobotError(Exception):
    """A motion was refused."""


class RobotBackend(Protocol):
    def pose(self) -> tuple[float, float, float]: ...
    def drive(self, linear: float, angular: float, seconds: float) -> None: ...
    def stop(self) -> None: ...


@dataclass
class SimulatedRobot:
    x: float = 0.0
    y: float = 0.0
    heading: float = 0.0
    moving: bool = False
    commands: int = 0

    def pose(self):
        return self.x, self.y, self.heading

    def drive(self, linear, angular, seconds):
        self.commands += 1
        steps = max(1, int(seconds * 10))
        for _ in range(steps):
            self.heading += angular * 0.1
            self.x += linear * 0.1 * math.cos(self.heading)
            self.y += linear * 0.1 * math.sin(self.heading)
        self.moving = False

    def stop(self):
        self.moving = False


class RobotAdapter:
    def __init__(self, backend: RobotBackend, enabled: bool = False, audit=None):
        self.backend, self.enabled, self.audit, self.estopped = backend, enabled, audit, False

    def state(self) -> str:
        x, y, h = self.backend.pose()
        return f"Robot at x {x:.2f} m, y {y:.2f} m, heading {math.degrees(h) % 360:.0f} degrees." + (" EMERGENCY STOP is on." if self.estopped else "") + ("" if self.enabled else " (motion is disabled)")

    def plan(self, linear: float, angular: float, seconds: float) -> tuple[float, float, float, list[str]]:
        """The motion that would actually happen after clamping, and what was clamped."""
        notes = []
        l, a, s = (max(-MAX_LINEAR, min(MAX_LINEAR, float(linear))), max(-MAX_ANGULAR, min(MAX_ANGULAR, float(angular))), max(0.1, min(MAX_SECONDS, float(seconds))))
        if (l, a, s) != (float(linear), float(angular), float(seconds)):
            notes.append(f"limited to {MAX_LINEAR} m/s, {MAX_ANGULAR} rad/s and {MAX_SECONDS} s")
        return l, a, s, notes

    def move(self, linear: float, angular: float, seconds: float) -> str:
        if not self.enabled:
            raise RobotError("robot motion is switched off. Turn on robot_enabled in settings first")
        if self.estopped:
            raise RobotError("the emergency stop is on; release it first")
        l, a, s, notes = self.plan(linear, angular, seconds)
        if self.audit:
            self.audit.record("robot_move", linear=l, angular=a, seconds=s)
        self.backend.drive(l, a, s)
        return f"Moved at {l} m/s, {a} rad/s for {s} s." + (" (" + "; ".join(notes) + ")" if notes else "")

    def emergency_stop(self) -> None:
        self.estopped = True
        self.backend.stop()
        if self.audit:
            self.audit.record("robot_estop")

    def release(self) -> None:
        self.estopped = False
