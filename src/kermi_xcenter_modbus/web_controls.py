"""The settings the web client may change, and nothing else.

The controller marks far more datapoints as writable than make sense to write,
including plain status values, valves and pumps. So what may be written is this
fixed list, each entry with its own limits, which can be narrower than the
controller's. Whether an installation has a control, and whether the login may
change it, is still looked up in the controller's own list.

Config IDs, types and limits were read from an x-change dynamic pro (x-center
1.6.5.44) on 22 Dec 2026. How a value is written, including the type each needs,
follows `tinkerius/kermixcenter-haintegration
<https://github.com/tinkerius/kermixcenter-haintegration>`_ (MIT License,
Copyright (c) 2026 tinkerius).
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from enum import Enum

__all__ = ["WEB_CONTROLS", "ControlKind", "WebControl"]


class ControlKind(Enum):
    """What a control takes; the value is the .NET type the controller expects."""

    FLAG = "System.Boolean"
    NUMBER = "System.Single"
    OPTION = "System.Int32"


@dataclass(frozen=True)
class WebControl:
    """One setting: where it is and which values it takes."""

    key: str
    module: str
    """As in :class:`~.web_extras.WebExtra`."""
    config_id: str
    kind: ControlKind
    minimum: float = 0
    maximum: float = 0
    step: float = 0
    options: tuple[int, ...] = ()

    def encode(self, value: bool | float) -> bool | int | float:
        """Return *value* as it is sent; raise ``ValueError`` if not allowed."""
        if self.kind is ControlKind.FLAG:
            if isinstance(value, bool):
                return value
        elif isinstance(value, bool):
            pass
        elif self.kind is ControlKind.OPTION:
            if value in self.options:
                return int(value)
        elif math.isfinite(value) and self.minimum <= value <= self.maximum:
            return round(round(value / self.step) * self.step, 3)
        raise ValueError(f"{self.key} does not take {value!r}")


WEB_CONTROLS: tuple[WebControl, ...] = (
    # System_IsPresent; absent is the condition of the scene "in absence".
    WebControl(
        "present",
        "controller",
        "55fe1ecb-47f1-4ebf-852f-d9d169042e49",
        ControlKind.FLAG,
    ),
    WebControl(
        "whisper_mode",
        "heat_pump",
        "1e869a28-5a50-4e30-bfed-acf8423dfe27",
        ControlKind.FLAG,
    ),
    # The controller takes up to 90 °C; 60 °C at the tap already scalds quickly.
    WebControl(
        "fresh_water_setpoint",
        "fresh_water",
        "3b08e2c8-918e-424e-8c80-5533ee8a90eb",
        ControlKind.NUMBER,
        minimum=30,
        maximum=60,
        step=0.5,
    ),
    # 0 on demand, 1 by temperature, 3 continuous, 4 off
    WebControl(
        "circulation_mode",
        "fresh_water",
        "fab778f8-694f-4f1a-a990-d2314fc027b6",
        ControlKind.OPTION,
        options=(0, 1, 3, 4),
    ),
    # The controller takes up to 70 °C; capped like the water itself.
    WebControl(
        "circulation_minimum_temperature",
        "fresh_water",
        "06702867-61b8-488e-8aa6-11a468316259",
        ControlKind.NUMBER,
        minimum=15,
        maximum=60,
        step=0.5,
    ),
    # HeatingMode: 0 curve, 1 fixed, 2 off
    WebControl(
        "heating_mode",
        "storage_heating",
        "a060dbf1-50cc-414c-afb2-89cfc6c086f6",
        ControlKind.OPTION,
        options=(0, 1, 2),
    ),
    WebControl(
        "offset_eco",
        "storage_heating",
        "e0ea8798-6505-49e0-aba8-daac9f85ded0",
        ControlKind.NUMBER,
        minimum=-10,
        maximum=10,
        step=0.5,
    ),
    WebControl(
        "offset_comfort",
        "storage_heating",
        "79f7dba8-91da-47d6-a70a-849f5df940b8",
        ControlKind.NUMBER,
        minimum=-10,
        maximum=10,
        step=0.5,
    ),
)
