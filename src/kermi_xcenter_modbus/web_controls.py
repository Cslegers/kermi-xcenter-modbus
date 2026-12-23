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
    momentary: bool = False
    """A flag that triggers something, such as a reset, rather than a state."""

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
            return float(round(round(value / self.step) * self.step, 3))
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
    WebControl(
        "offset_normal",
        "storage_heating",
        "0ae9f6aa-5316-4cc3-bd6a-54e8b6048502",
        ControlKind.NUMBER,
        minimum=-10,
        maximum=10,
        step=0.5,
    ),
    WebControl(
        "offset_custom",
        "storage_heating",
        "502a117c-5c2c-4afc-91e5-fe30db3f264a",
        ControlKind.NUMBER,
        minimum=-10,
        maximum=10,
        step=0.5,
    ),
    WebControl(
        "cooling_offset_eco",
        "storage_heating",
        "957eda40-2ca2-4e9d-b46e-084b5f36556d",
        ControlKind.NUMBER,
        minimum=-10,
        maximum=10,
        step=0.5,
    ),
    WebControl(
        "cooling_offset_normal",
        "storage_heating",
        "a09e92d4-3a01-42b6-8179-fdf210726ff0",
        ControlKind.NUMBER,
        minimum=-10,
        maximum=10,
        step=0.5,
    ),
    WebControl(
        "cooling_offset_comfort",
        "storage_heating",
        "ace0e742-46c0-47ff-8aa3-78a807ef4818",
        ControlKind.NUMBER,
        minimum=-10,
        maximum=10,
        step=0.5,
    ),
    WebControl(
        "cooling_offset_custom",
        "storage_heating",
        "26bc6b4c-f0be-4479-b3f8-c0e81fe994f5",
        ControlKind.NUMBER,
        minimum=-10,
        maximum=10,
        step=0.5,
    ),
    # The controller takes 0 to 100 °C: too cold stops the heating, too hot harms
    # underfloor heating.
    WebControl(
        "fixed_heating_setpoint",
        "storage_heating",
        "588070eb-458c-4fa0-ab40-df3fa4f29887",
        ControlKind.NUMBER,
        minimum=15,
        maximum=55,
        step=0.5,
    ),
    # The controller takes 5 °C and up, where water condenses on the floor.
    WebControl(
        "fixed_cooling_setpoint",
        "storage_heating",
        "61ef070e-aa66-4803-9fed-8facaeef76b1",
        ControlKind.NUMBER,
        minimum=15,
        maximum=30,
        step=0.5,
    ),
    WebControl(
        "heating_enabled",
        "storage_heating",
        "2dc0e795-ee59-4504-89e1-d7b5402a9831",
        ControlKind.FLAG,
    ),
    WebControl(
        "cooling_enabled",
        "storage_heating",
        "ea6395c4-e70d-4943-8167-224fe00510b1",
        ControlKind.FLAG,
    ),
    WebControl(
        "hot_water_enabled",
        "storage_hot_water",
        "547451f0-b02e-4ccb-bc73-8a9a1082b96e",
        ControlKind.FLAG,
    ),
    # What the store is kept at during a fault; the controller takes 0 to 85 °C.
    WebControl(
        "heating_fault_setpoint",
        "storage_heating",
        "10ee5405-c612-416f-a5a0-a5501d2891e5",
        ControlKind.NUMBER,
        minimum=10,
        maximum=55,
        step=0.5,
    ),
    WebControl(
        "hot_water_fault_setpoint",
        "storage_hot_water",
        "680851ed-38af-4d84-80a3-dcc26db9f888",
        ControlKind.NUMBER,
        minimum=10,
        maximum=60,
        step=0.5,
    ),
    # External heat generator: comfort mode, and use during a fault
    WebControl(
        "heating_generator_comfort",
        "storage_heating",
        "b3d8b2a3-03ec-468b-8005-ddacff5f3e75",
        ControlKind.FLAG,
    ),
    WebControl(
        "hot_water_generator_comfort",
        "storage_hot_water",
        "121205ae-7d15-45d2-bdfb-a7162133f849",
        ControlKind.FLAG,
    ),
    WebControl(
        "heating_generator_on_fault",
        "storage_heating",
        "4adcf295-1ebb-4bd3-af30-8b7a8cfe7d9c",
        ControlKind.FLAG,
    ),
    WebControl(
        "hot_water_generator_on_fault",
        "storage_hot_water",
        "e17dd68f-2cba-43f4-b98b-ab96d8811fb6",
        ControlKind.FLAG,
    ),
    # The same setting on each storage module, for its own heat generator
    WebControl(
        "heating_generator_pv",
        "storage_heating",
        "e6deae7f-0b93-4fd1-ad7a-22350c05bf6e",
        ControlKind.FLAG,
    ),
    WebControl(
        "hot_water_generator_pv",
        "storage_hot_water",
        "e6deae7f-0b93-4fd1-ad7a-22350c05bf6e",
        ControlKind.FLAG,
    ),
    # The controller declares up to 20000 °C.
    WebControl(
        "heating_generator_pv_setpoint",
        "storage_heating",
        "8af283ce-47a8-4a9b-9ad4-fd3d0d3f822e",
        ControlKind.NUMBER,
        minimum=20,
        maximum=60,
        step=0.5,
    ),
    WebControl(
        "hot_water_generator_pv_setpoint",
        "storage_hot_water",
        "c4d53a6d-02ce-4973-9f4a-a8355ef22907",
        ControlKind.NUMBER,
        minimum=30,
        maximum=60,
        step=0.5,
    ),
    WebControl(
        "pv_modulation",
        "heat_pump",
        "9bbdc37a-e605-4569-9956-cb7ed354466d",
        ControlKind.FLAG,
    ),
    # Watts of surplus. The controller takes 0 to 50000; near 0 it would always run.
    WebControl(
        "pv_turn_on_power",
        "heat_pump",
        "ab412cb5-37c5-45dc-ab0a-e3cce1c93c1c",
        ControlKind.NUMBER,
        minimum=500,
        maximum=20000,
        step=100,
    ),
    # The controller takes 0, which would switch the pump all the time.
    WebControl(
        "circulation_hysteresis",
        "fresh_water",
        "ada8cc7f-4609-4307-bc81-8bede12e190d",
        ControlKind.NUMBER,
        minimum=1,
        maximum=15,
        step=0.5,
    ),
    # 0 off, 1 on
    WebControl(
        "tapping_support",
        "fresh_water",
        "d0b211b4-5e18-4443-8acd-92f801d37315",
        ControlKind.OPTION,
        options=(0, 1),
    ),
    WebControl(
        "storage_layering",
        "fresh_water",
        "00860fc7-3913-45bf-b344-d23576829245",
        ControlKind.OPTION,
        options=(0, 1),
    ),
    WebControl(
        "alarm_reset",
        "heat_pump",
        "5abea169-3b72-4d14-add6-ac8f6aaed9eb",
        ControlKind.FLAG,
        momentary=True,
    ),
    WebControl(
        "warning_reset",
        "heat_pump",
        "7660364f-20a7-474f-a87c-cd69b2893579",
        ControlKind.FLAG,
        momentary=True,
    ),
)
