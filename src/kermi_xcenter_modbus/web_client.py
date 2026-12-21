"""Read-only client for the x-center's web interface.

The controller's web interface serves values Modbus does not: the heating
circuit's mode and curve, the mixer position, the reason for a compressor
block, the system pressure, the alarm level, and the power figures at 0.01 kW
where Modbus truncates them to 0.1 kW.

**This module only reads.** It knows three endpoints — log in, list devices,
read values — and refuses any other, and it refuses to read the datapoints of
the firmware update page: the web UI starts a firmware update when that page is
opened with an update pending, and nothing here should come near that. There is
no write method.

The protocol and the datapoint config IDs come from
`makerwolf/homeassistant-boesch <https://github.com/makerwolf/homeassistant-boesch>`_
(MIT License, Copyright (c) 2026 Wolfgang Lienbacher; see ``NOTICE.md``),
worked out there from a capture of the web UI on firmware IFM 1.6.5.x. The
config IDs are firmware constants, not discovered at run time, so they can
change with a firmware update. See ``docs/register-verification.md`` for which
ones are confirmed on the development installation.

Needs ``aiohttp`` (``pip install kermi-xcenter-modbus[web]``). Nothing else in
the library imports this module.
"""

from __future__ import annotations

import asyncio
import logging
import math
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field
from enum import IntEnum
from typing import Any

import aiohttp

__all__ = [
    "COOLING_CURVE_OUTDOOR",
    "FORBIDDEN_DATAPOINTS",
    "HEATING_CURVE_OUTDOOR",
    "NULL_DEVICE_ID",
    "AlarmLevel",
    "CompressorBlockState",
    "CurvePoint",
    "HeatingMode",
    "ReadOnlyViolation",
    "WebAuthError",
    "WebError",
    "WebReading",
    "XCenterWeb",
    "XCenterWebClient",
]

_LOGGER = logging.getLogger(__name__)

#: Device ID the controller (interface module) itself answers to.
NULL_DEVICE_ID = "00000000-0000-0000-0000-000000000000"
_COOKIE = "XCenter"

# -- datapoint config IDs ----------------------------------------------------
#
# Firmware constants from makerwolf/homeassistant-boesch web_client.py. The
# well-known names are the controller's own.

# Heating circuit (on the storage module that carries it; address 50 here).
DP_HEATING_MODE = (
    "a060dbf1-50cc-414c-afb2-89cfc6c086f6"  # HeatingCircuit_HeatingWaterMode
)
DP_FIXED_SETPOINT_HEATING = (
    "588070eb-458c-4fa0-ab40-df3fa4f29887"  # …FixedSetpointHeating
)
DP_FIXED_SETPOINT_COOLING = (
    "61ef070e-aa66-4803-9fed-8facaeef76b1"  # …FixedSetpointCooling
)
DP_HEATING_CURVE = "3f89c8ba-bc2e-4889-bd73-daba9afc164c"  # HeatingCircuit_HeatingCurve
DP_COOLING_CURVE = "b8555de8-2a45-4d7a-bbf4-005104c8c798"  # HeatingCircuit_CoolingCurve
DP_MIXER_POSITION = (
    "8589b3a8-716c-484b-ba07-6039544b795f"  # HeatingCircuit_MixerPosition
)
DP_SEASON_OUTDOOR_TEMPERATURE = (
    "e0ed80e9-ec5a-4c5e-941e-f4430448cb27"  # HP_Aussentemperatur_Saison
)
DP_ERROR_SETPOINT_HEATING = (
    "10ee5405-c612-416f-a5a0-a5501d2891e5"  # EcoIDU_ErrorSetpointHeating
)

# Heat pump (address 40).
DP_COMPRESSOR_BLOCK_STATE = (
    "6d312721-a1f0-46a7-9cee-8dbeb0fb77f3"  # …CompressorBlockState
)
DP_CHARGING_CIRCUIT_PRESSURE = (
    "e34c9944-a1f9-43b2-90f9-38a1c1c82b75"  # …Druck_Flowmeter_Ladekreis
)
DP_THERMAL_POWER = "51a1db3b-59cc-4ff8-85b9-2cb596c89f82"  # …CurrentOutputCapacity
DP_THERMAL_POWER_HEATING = "122849bf-342c-495c-a430-b422ff7ecf1b"
DP_THERMAL_POWER_HOT_WATER = "56f7839a-24e5-4674-862c-eceda2babffe"
DP_THERMAL_POWER_COOLING = "2fb83845-661e-4c70-9446-cc29161ba555"
DP_ELECTRICAL_POWER = "45111410-984c-4dcf-beab-acc8a81b376e"  # …CurrentPowerInverter
DP_ELECTRICAL_POWER_HEATING = "db8a9dc7-d764-417c-acac-a9997ac49140"
DP_ELECTRICAL_POWER_HOT_WATER = "54a9e57b-7739-42cd-bd5d-477d650488ba"
DP_ELECTRICAL_POWER_COOLING = "756bd7b5-7871-43a3-9bab-6c26c1d88b5c"

# The controller itself.
DP_GLOBAL_ALARM = "13ac9828-9ceb-418c-a084-2ac24a5e7866"  # GlobalAlarmFlag

#: Datapoints this client will never request: the firmware update page.
#: The web UI writes ``InitiateApplicationUpdate`` when that page is opened
#: with an update pending, which starts the update. Reading is harmless in
#: itself, but there is no reason to go near it.
FORBIDDEN_DATAPOINTS: frozenset[str] = frozenset(
    {
        "61afe142-5709-47f3-9624-511f6c96ec00",  # System_SoftwareUpdateState
        "11280ea1-c02d-434e-9ed0-b17be8a5e4b6",  # System_DownloadProgress
        "a32c3a02-704b-46b0-bac3-7d54202646d1",  # System_SoftwareUpdateInfo
    }
)

#: The only requests this client sends. Everything else is refused.
_ALLOWED = frozenset(
    {
        ("POST", "Security/Login"),
        ("GET", "Device/GetAllDevices"),
        ("POST", "Datapoint/ReadValues"),
    }
)

#: Outdoor temperatures of the heating curve's points, -20…+20 °C in 5 K steps.
HEATING_CURVE_OUTDOOR: tuple[int, ...] = (-20, -15, -10, -5, 0, 5, 10, 15, 20)
#: Outdoor temperatures of the cooling curve's points.
COOLING_CURVE_OUTDOOR: tuple[int, ...] = (15, 25, 30, 35, 40)


class HeatingMode(IntEnum):
    """How the heating circuit derives its flow setpoint."""

    CURVE = 0  # Heizkurve
    FIXED = 1  # Festwert
    OFF = 2  # Aus


class CompressorBlockState(IntEnum):
    """Why the compressor is blocked (``ODU_Compressor_Block``).

    The heat pump's Modbus state only says "blocked"; this says why. "Source"
    is the energy source (outdoor air), "return" the charging circuit return.
    """

    NONE = 0
    SOURCE_HIGH_HEATING = 1
    SOURCE_LOW_HEATING = 2
    RETURN_HIGH_HEATING = 3
    RETURN_LOW_HEATING = 4
    SOURCE_HIGH_COOLING = 5
    SOURCE_LOW_COOLING = 6
    RETURN_HIGH_COOLING = 7
    RETURN_LOW_COOLING = 8
    LOW_FLOW = 9


class AlarmLevel(IntEnum):
    """The controller's overall alarm level (``GlobalAlarmFlag``)."""

    NONE = 0
    INFO = 1
    WARNING = 2
    ERROR = 3


@dataclass(frozen=True)
class CurvePoint:
    """One point of a heating or cooling curve."""

    outdoor: float
    """Outdoor temperature in °C."""
    flow: float
    """Flow setpoint at that outdoor temperature in °C."""


class WebError(Exception):
    """The web interface could not be read."""


class WebAuthError(WebError):
    """The web interface rejected the password."""


class ReadOnlyViolation(RuntimeError):
    """A request this read-only client must not send was attempted."""


class XCenterWebClient:
    """Session-based, read-only access to the web interface's API.

    Logs in with the password, then sends the ``XCenter`` session cookie by
    hand: aiohttp's cookie jar drops cookies set by a bare IP address. An
    expired session answers with an HTML page instead of JSON; the client then
    logs in once more and repeats the request.

    The password is held only to log in. It never appears in a log line or an
    exception message.
    """

    def __init__(
        self,
        session: aiohttp.ClientSession,
        host: str,
        password: str,
        *,
        timeout: float = 10.0,
    ) -> None:
        """Bind to the web interface at *host* (an IP address or hostname)."""
        host = host.removeprefix("http://").removeprefix("https://").rstrip("/")
        self._session = session
        self._base = f"http://{host}/api"
        self._password = password
        self._timeout = aiohttp.ClientTimeout(total=timeout)
        self._cookie: str | None = None
        self._lock = asyncio.Lock()

    def __repr__(self) -> str:
        """Describe the client without its password."""
        return f"{type(self).__name__}({self._base!r})"

    @staticmethod
    def _check_allowed(method: str, path: str) -> None:
        if (method, path) not in _ALLOWED:
            raise ReadOnlyViolation(f"{method} {path} is not a read this client sends")

    async def async_login(self) -> None:
        """Log in; raise :class:`WebAuthError` if the password is rejected."""
        self._check_allowed("POST", "Security/Login")
        try:
            async with self._session.post(
                f"{self._base}/Security/Login",
                json={"Password": self._password, "UserId": ""},
                timeout=self._timeout,
            ) as response:
                response.raise_for_status()
                data = await response.json(content_type=None)
                cookie = response.cookies.get(_COOKIE)
        except (aiohttp.ClientError, TimeoutError, ValueError) as err:
            raise WebError(f"login failed: {type(err).__name__}: {err}") from None
        if not isinstance(data, Mapping) or not data.get("isValid"):
            raise WebAuthError("the web interface rejected the password")
        if cookie is None or not cookie.value:
            raise WebError("login answered without a session cookie")
        self._cookie = cookie.value

    async def _request(self, method: str, path: str, payload: Any = None) -> Any:
        """Send an allowed request, logging in as needed; return ``ResponseData``."""
        self._check_allowed(method, path)
        async with self._lock:
            for attempt in (1, 2):
                if self._cookie is None:
                    await self.async_login()
                try:
                    async with self._session.request(
                        method,
                        f"{self._base}/{path}/{NULL_DEVICE_ID}",
                        json=payload,
                        headers={"Cookie": f"{_COOKIE}={self._cookie}"},
                        timeout=self._timeout,
                    ) as response:
                        is_json = response.content_type == "application/json"
                        if response.status in (401, 403) or (
                            response.ok and not is_json
                        ):
                            # The session expired: log in again, once.
                            self._cookie = None
                            if attempt == 1:
                                continue
                            raise WebError(f"{path}: no valid session after login")
                        response.raise_for_status()
                        data = await response.json()
                except (aiohttp.ClientError, TimeoutError, ValueError) as err:
                    raise WebError(f"{path}: {type(err).__name__}: {err}") from None
                if not isinstance(data, Mapping) or data.get("StatusCode") != 0:
                    detail = (
                        data.get("DisplayText") or data.get("StatusCode")
                        if isinstance(data, Mapping)
                        else type(data).__name__
                    )
                    raise WebError(f"{path}: {detail}")
                return data.get("ResponseData")
        raise WebError(f"{path}: no valid session")  # pragma: no cover

    async def async_get_devices(self) -> list[dict[str, Any]]:
        """Return every device the controller knows.

        Each has a ``DeviceId`` and, for the Modbus modules, an ``Address``
        equal to its Modbus device address. The controller itself answers to
        :data:`NULL_DEVICE_ID`.
        """
        devices = await self._request("GET", "Device/GetAllDevices")
        return [device for device in devices or [] if isinstance(device, dict)]

    async def async_read_values(
        self, device_id: str, config_ids: Iterable[str]
    ) -> dict[str, Any]:
        """Read datapoints of one device, keyed by config ID.

        Sent with ``IgnoreErrors``, as the web UI does: without it a single
        datapoint locked at the user's access level fails the whole request.
        A locked datapoint comes back missing or as an error string, and a
        value with no current reading as the string ``"NaN"``; both decode to
        ``None`` later, in :class:`XCenterWeb`.
        """
        ids = list(config_ids)
        if forbidden := FORBIDDEN_DATAPOINTS.intersection(ids):
            raise ReadOnlyViolation(
                f"refusing to read update-page datapoints: {sorted(forbidden)}"
            )
        values = await self._request(
            "POST",
            "Datapoint/ReadValues",
            {
                "DatapointValues": [
                    {"DatapointConfigId": config_id, "DeviceId": device_id}
                    for config_id in ids
                ],
                "IgnoreErrors": True,
            },
        )
        return {
            value["DatapointConfigId"]: value.get("Value")
            for value in values or []
            if isinstance(value, Mapping) and "DatapointConfigId" in value
        }


# -- decoding ----------------------------------------------------------------


def _number(value: Any) -> float | None:
    """Decode a numeric value; "NaN", error strings and the like become None."""
    if isinstance(value, bool) or value is None:
        return None
    if isinstance(value, int | float):
        number = float(value)
    elif isinstance(value, str):
        try:
            number = float(value)
        except ValueError:
            return None
    else:
        return None
    return None if math.isnan(number) or math.isinf(number) else number


#: Enum types whose undecodable values have been logged, so each is logged once.
_LOGGED_UNDECODABLE: set[str] = set()


def _enum[E: IntEnum](value: Any, enum_type: type[E]) -> E | None:
    """Decode an enum value sent as a number or as the member's name.

    A value that is present but fits neither is logged once per enum type, with
    the raw value, so an unexpected firmware encoding can be found in the log.
    """
    if value is None or value == "NaN":
        return None
    if isinstance(value, str) and not _is_numeric(value):
        # A member name, alone or as the suffix of a well-known name. Members
        # with value 0 are falsy, so look each candidate up explicitly.
        text = value.strip().replace(" ", "_").upper()
        for name in (text, text.rsplit("_", 1)[-1]):
            if name in enum_type.__members__:
                return enum_type.__members__[name]
        _log_undecodable(enum_type, value)
        return None
    number = _number(value)
    if number is not None and number.is_integer():
        try:
            return enum_type(int(number))
        except ValueError:
            pass
    _log_undecodable(enum_type, value)
    return None


def _is_numeric(value: str) -> bool:
    try:
        float(value)
    except ValueError:
        return False
    return True


def _log_undecodable(enum_type: type[IntEnum], value: Any) -> None:
    if enum_type.__name__ not in _LOGGED_UNDECODABLE:
        _LOGGED_UNDECODABLE.add(enum_type.__name__)
        _LOGGER.info(
            "Cannot decode %s value %r from the web interface; "
            "showing it as unknown (logged once)",
            enum_type.__name__,
            value,
        )


def _pressure(value: Any) -> float | None:
    """Decode the system pressure; 0 bar means no reading, not an empty system.

    A filled heating system is never at 0 bar, and a controller without the
    flow meter's pressure input reports exactly 0.
    """
    number = _number(value)
    return None if number is None or number <= 0 else number


def _curve(value: Any) -> tuple[CurvePoint, ...] | None:
    """Decode a ``Curve2d`` value into points ordered by outdoor temperature."""
    if not isinstance(value, Mapping):
        return None
    points = []
    for raw in value.get("CurveValues") or ():
        if not isinstance(raw, Mapping):
            continue
        outdoor = _number(raw.get("XValue"))
        flow = _number(raw.get("YValue"))
        if outdoor is not None and flow is not None:
            points.append(CurvePoint(outdoor, flow))
    return tuple(sorted(points, key=lambda point: point.outdoor)) or None


@dataclass(frozen=True)
class WebReading:
    """One read of the web-only values. ``None`` means no current value."""

    heating_mode: HeatingMode | None = None
    fixed_setpoint_heating: float | None = None
    fixed_setpoint_cooling: float | None = None
    heating_curve: tuple[CurvePoint, ...] | None = None
    cooling_curve: tuple[CurvePoint, ...] | None = None
    mixer_position: float | None = None
    """Mixer opening in percent."""
    season_outdoor_temperature: float | None = None
    """The outdoor temperature the season changeover decides on."""
    error_setpoint_heating: float | None = None
    """Heating store setpoint used while the heat pump is faulted."""

    compressor_block_state: CompressorBlockState | None = None
    charging_circuit_pressure: float | None = None
    """System pressure at the charging circuit's flow sensor, in bar.

    ``None`` when the controller reports 0 bar, which it does without a
    pressure input.
    """

    thermal_power: float | None = None
    thermal_power_heating: float | None = None
    thermal_power_hot_water: float | None = None
    thermal_power_cooling: float | None = None
    electrical_power: float | None = None
    electrical_power_heating: float | None = None
    electrical_power_hot_water: float | None = None
    electrical_power_cooling: float | None = None

    alarm_level: AlarmLevel | None = None

    raw: Mapping[str, Any] = field(default_factory=dict, repr=False)
    """Every value as the controller sent it, keyed by config ID."""

    #: Power fields, named as on the Modbus ``PowerEfficiency`` component.
    POWER_FIELDS = (
        "thermal_power",
        "thermal_power_heating",
        "thermal_power_hot_water",
        "thermal_power_cooling",
        "electrical_power",
        "electrical_power_heating",
        "electrical_power_hot_water",
        "electrical_power_cooling",
    )

    #: Below this electrical power (kW) a COP is noise, so none is given.
    COP_MIN_ELECTRICAL_POWER = 0.2

    @property
    def cop(self) -> float | None:
        """Thermal over electrical power, from the two-decimal web values.

        ``None`` while either is missing or the electrical power is below
        :attr:`COP_MIN_ELECTRICAL_POWER`, where the ratio means nothing.
        """
        if self.thermal_power is None or self.electrical_power is None:
            return None
        if self.electrical_power < self.COP_MIN_ELECTRICAL_POWER:
            return None
        return self.thermal_power / self.electrical_power

    def curve_point(self, outdoor: float, *, cooling: bool = False) -> float | None:
        """Return the curve's flow setpoint at exactly *outdoor*, if it has one."""
        curve = self.cooling_curve if cooling else self.heating_curve
        for point in curve or ():
            if point.outdoor == outdoor:
                return point.flow
        return None


_CIRCUIT_DATAPOINTS = (
    DP_HEATING_MODE,
    DP_FIXED_SETPOINT_HEATING,
    DP_FIXED_SETPOINT_COOLING,
    DP_HEATING_CURVE,
    DP_COOLING_CURVE,
    DP_MIXER_POSITION,
    DP_SEASON_OUTDOOR_TEMPERATURE,
    DP_ERROR_SETPOINT_HEATING,
)
_HEAT_PUMP_DATAPOINTS = (
    DP_COMPRESSOR_BLOCK_STATE,
    DP_CHARGING_CIRCUIT_PRESSURE,
    DP_THERMAL_POWER,
    DP_THERMAL_POWER_HEATING,
    DP_THERMAL_POWER_HOT_WATER,
    DP_THERMAL_POWER_COOLING,
    DP_ELECTRICAL_POWER,
    DP_ELECTRICAL_POWER_HEATING,
    DP_ELECTRICAL_POWER_HOT_WATER,
    DP_ELECTRICAL_POWER_COOLING,
)
_CONTROLLER_DATAPOINTS = (DP_GLOBAL_ALARM,)


class XCenterWeb:
    """The web-only values of one installation.

    Resolves which web device is which Modbus module once, by the ``Address``
    each device reports, then reads three groups per update: the heating
    circuit, the heat pump and the controller itself.
    """

    def __init__(
        self,
        client: XCenterWebClient,
        *,
        heat_pump_address: int = 40,
        circuit_address: int = 50,
    ) -> None:
        """Read through *client* for the modules at the given Modbus addresses."""
        self._client = client
        self._heat_pump_address = heat_pump_address
        self._circuit_address = circuit_address
        self._device_ids: dict[int, str] | None = None

    async def _async_device_ids(self) -> dict[int, str]:
        if self._device_ids is None:
            found: dict[int, str] = {}
            for device in await self._client.async_get_devices():
                try:
                    address = int(device.get("Address"))  # type: ignore[arg-type]
                except (TypeError, ValueError):
                    continue
                if device.get("DeviceId"):
                    found[address] = str(device["DeviceId"])
            for address in (self._heat_pump_address, self._circuit_address):
                if address not in found:
                    raise WebError(f"no device with address {address} on the web")
            self._device_ids = found
        return self._device_ids

    async def async_update(self) -> WebReading:
        """Read every web-only value once."""
        ids = await self._async_device_ids()
        raw: dict[str, Any] = {}
        raw.update(
            await self._client.async_read_values(
                ids[self._circuit_address], _CIRCUIT_DATAPOINTS
            )
        )
        raw.update(
            await self._client.async_read_values(
                ids[self._heat_pump_address], _HEAT_PUMP_DATAPOINTS
            )
        )
        raw.update(
            await self._client.async_read_values(NULL_DEVICE_ID, _CONTROLLER_DATAPOINTS)
        )
        return self.decode(raw)

    @staticmethod
    def decode(raw: Mapping[str, Any]) -> WebReading:
        """Turn raw values keyed by config ID into a :class:`WebReading`."""
        return WebReading(
            heating_mode=_enum(raw.get(DP_HEATING_MODE), HeatingMode),
            fixed_setpoint_heating=_number(raw.get(DP_FIXED_SETPOINT_HEATING)),
            fixed_setpoint_cooling=_number(raw.get(DP_FIXED_SETPOINT_COOLING)),
            heating_curve=_curve(raw.get(DP_HEATING_CURVE)),
            cooling_curve=_curve(raw.get(DP_COOLING_CURVE)),
            mixer_position=_number(raw.get(DP_MIXER_POSITION)),
            season_outdoor_temperature=_number(raw.get(DP_SEASON_OUTDOOR_TEMPERATURE)),
            error_setpoint_heating=_number(raw.get(DP_ERROR_SETPOINT_HEATING)),
            compressor_block_state=_enum(
                raw.get(DP_COMPRESSOR_BLOCK_STATE), CompressorBlockState
            ),
            charging_circuit_pressure=_pressure(raw.get(DP_CHARGING_CIRCUIT_PRESSURE)),
            thermal_power=_number(raw.get(DP_THERMAL_POWER)),
            thermal_power_heating=_number(raw.get(DP_THERMAL_POWER_HEATING)),
            thermal_power_hot_water=_number(raw.get(DP_THERMAL_POWER_HOT_WATER)),
            thermal_power_cooling=_number(raw.get(DP_THERMAL_POWER_COOLING)),
            electrical_power=_number(raw.get(DP_ELECTRICAL_POWER)),
            electrical_power_heating=_number(raw.get(DP_ELECTRICAL_POWER_HEATING)),
            electrical_power_hot_water=_number(raw.get(DP_ELECTRICAL_POWER_HOT_WATER)),
            electrical_power_cooling=_number(raw.get(DP_ELECTRICAL_POWER_COOLING)),
            alarm_level=_enum(raw.get(DP_GLOBAL_ALARM), AlarmLevel),
            raw=dict(raw),
        )
