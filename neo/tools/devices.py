"""Tools for devices, home and robots. Enrolling and revoking ask first; reading is low; any robot motion needs "I confirm"."""

from dataclasses import dataclass

from neo.devices.home import HomeAssistantReader, HomeError, MqttReader
from neo.devices.registry import DeviceError, DeviceRegistry
from neo.devices.robot import RobotAdapter, RobotError
from neo.response import Response
from neo.tools import Tool, ToolError


@dataclass
class DeviceEnv:
    registry: DeviceRegistry
    home: HomeAssistantReader | None
    mqtt: MqttReader | None
    robot: RobotAdapter


def build_device_tools(env: DeviceEnv) -> list[Tool]:
    def guard(fn, *a):
        try:
            return fn(*a)
        except (DeviceError, HomeError, RobotError) as exc:
            raise ToolError(str(exc)) from exc

    def device_list() -> Response:
        items = env.registry.devices()
        if not items:
            return Response.of("No devices are enrolled.")
        return Response("\n".join(f"{d['name']} ({d['kind']}): {'REVOKED' if d['revoked'] else ', '.join(d['scopes'])}" for d in items), f"{len(items)} devices are enrolled.")

    def device_enrol(name: str, kind: str = "sensor") -> Response:
        code = guard(env.registry.begin, name, kind)
        return Response(f"Pairing code for {name}: {code}\nEnter it on the device within 5 minutes. It starts with read-only rights.",
                        f"Your pairing code for {name} is on the screen. It works for five minutes.")

    def device_revoke(name: str) -> Response:
        d = guard(env.registry.revoke, name)
        return Response.of(f"Revoked {d['name']}. Its key no longer works.")

    def ha_summary() -> Response:
        if env.home is None:
            raise ToolError("Home Assistant is not set up (ha_url in settings)")
        text = guard(env.home.summary)
        return Response(text, text)

    def ha_state(name: str) -> Response:
        if env.home is None:
            raise ToolError("Home Assistant is not set up (ha_url in settings)")
        return Response.of(guard(env.home.entity, name))

    def mqtt_listen(topic: str, seconds: float = 5) -> Response:
        if env.mqtt is None:
            raise ToolError("MQTT is not set up (mqtt_host in settings)")
        msgs = guard(env.mqtt.listen, topic, float(seconds))
        if not msgs:
            return Response.of("Nothing was published on that topic while I listened.")
        return Response("\n".join(f"{t}: {p}" for t, p in msgs), f"I heard {len(msgs)} messages. The first is {msgs[0][1][:80]}.")

    def robot_state() -> Response:
        return Response.of(env.robot.state())

    def robot_move(linear: float = 0.0, angular: float = 0.0, seconds: float = 1.0) -> Response:
        return Response.of(guard(env.robot.move, linear, angular, seconds))

    def robot_stop() -> Response:
        env.robot.emergency_stop()
        return Response.of("Emergency stop is on. Nothing will move until you say release the robot.")

    def robot_release() -> Response:
        env.robot.release()
        return Response.of("Emergency stop released.")

    return [
        Tool("device_list", "List enrolled devices.", {}, "low", device_list),
        Tool("device_enrol", "Start enrolling a device and show its pairing code.", {"name": "device name", "kind": "sensor"}, "medium", device_enrol,
             ask=lambda a: f"Start enrolling {a.get('name')}? It will get read-only rights."),
        Tool("device_revoke", "Revoke an enrolled device.", {"name": "device name"}, "medium", device_revoke, ask=lambda a: f"Revoke {a.get('name')}?"),
        Tool("ha_summary", "Summarise Home Assistant (read-only).", {}, "low", ha_summary),
        Tool("ha_state", "Read one Home Assistant entity.", {"name": "entity or friendly name"}, "low", ha_state),
        Tool("mqtt_listen", "Listen to an MQTT topic for a few seconds (cannot publish).", {"topic": "topic filter", "seconds": "1 to 30"}, "low", mqtt_listen),
        Tool("robot_state", "Say where the robot is.", {}, "low", robot_state),
        Tool("robot_move", "Move the robot a little (limited speed and time).", {"linear": "m/s", "angular": "rad/s", "seconds": "time"}, "high", robot_move,
             ask=lambda a: f"Move the robot ({a.get('linear')} m/s, {a.get('angular')} rad/s for {a.get('seconds')} s)?"),
        Tool("robot_stop", "Emergency stop the robot.", {}, "low", robot_stop),
        Tool("robot_release", "Release the robot's emergency stop.", {}, "medium", robot_release, ask=lambda a: "Release the emergency stop?"),
    ]
