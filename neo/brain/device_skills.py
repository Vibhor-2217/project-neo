"""Voice commands for devices, home and robots."""

import re

from neo.brain import Action, Decision, Reply
from neo.brain.text import clean_sentence
from neo.tools import Tool

I = re.IGNORECASE
LIST = re.compile(r"^(?:list|show) (?:my |the )?(?:enrolled )?devices$|^what devices are (?:enrolled|paired)$", I)
ENROL = re.compile(r"^(?:enrol|enroll|pair|add) (?:a |the )?(?:new )?device(?: called| named)? (?P<n>[\w .\-]{2,40})$|^(?:enrol|enroll|pair) (?P<n2>[\w .\-]{2,40})$", I)
REVOKE = re.compile(r"^(?:revoke|remove|unpair|unenrol|unenroll) (?:the )?device (?P<n>[\w .\-]{2,40})$", I)
HA = re.compile(r"^(?:summari[sz]e|show|what(?:'s| is) in) (?:my |the )?(?:home assistant|smart home)$|^what(?:'s| is) connected (?:in|to) my (?:home|smart home)$", I)
HA_STATE = re.compile(r"^(?:what(?:'s| is) the state of|is|how (?:warm|hot|cold) is|what(?:'s| is) the (?:temperature|status) of) (?:the )?(?P<n>[\w .\-]{3,40}?) (?:in home assistant|on home assistant)$|^home assistant (?:state of|status of) (?P<n2>[\w .\-]{3,40})$", I)
MQTT = re.compile(r"^listen to (?:the )?(?:mqtt )?topic (?P<t>[\w/#+.\-]{1,100})(?: for (?P<s>\d+) seconds?)?$", I)
ROBOT_STATE = re.compile(r"^where is the robot$|^robot (?:state|status|position)$", I)
ROBOT_MOVE = re.compile(r"^(?:move|drive) the robot (?P<d>forward|backward|back)(?: for (?P<s>\d+(?:\.\d+)?) seconds?)?$|^turn the robot (?P<t>left|right)(?: for (?P<s2>\d+(?:\.\d+)?) seconds?)?$", I)
ROBOT_STOP = re.compile(r"^(?:emergency stop|stop the robot|e-?stop)$", I)
ROBOT_RELEASE = re.compile(r"^release the (?:robot|emergency stop)$", I)


class DeviceSkills:
    def match(self, text: str, tools: list[Tool] | None = None) -> Decision | None:
        s = clean_sentence(text)
        if not s:
            return None
        if ROBOT_STOP.match(s):
            return Action("robot_stop")
        if ROBOT_RELEASE.match(s):
            return Action("robot_release")
        if ROBOT_STATE.match(s):
            return Action("robot_state")
        f = ROBOT_MOVE.match(s)
        if f:
            if f.group("d"):
                return Action("robot_move", {"linear": 0.2 if f.group("d").lower() == "forward" else -0.2, "angular": 0.0, "seconds": float(f.group("s") or 1)})
            return Action("robot_move", {"linear": 0.0, "angular": 0.5 if f.group("t").lower() == "left" else -0.5, "seconds": float(f.group("s2") or 1)})
        if LIST.match(s):
            return Action("device_list")
        f = ENROL.match(s)
        if f:
            return Action("device_enrol", {"name": (f.group("n") or f.group("n2")).strip()})
        f = REVOKE.match(s)
        if f:
            return Action("device_revoke", {"name": f.group("n").strip()})
        if HA.match(s):
            return Action("ha_summary")
        f = HA_STATE.match(s)
        if f:
            return Action("ha_state", {"name": (f.group("n") or f.group("n2")).strip()})
        f = MQTT.match(s)
        if f:
            return Action("mqtt_listen", {"topic": f.group("t"), "seconds": float(f.group("s") or 5)})
        return None

    def decide(self, text: str, tools: list[Tool], history=None) -> Decision:
        return self.match(text, tools) or Reply("I don't understand that yet.")
