"""Client for the x-center's web interface, read-only unless told otherwise.

The controller's web interface serves values Modbus does not: the heating
circuit's mode and curve, the mixer position, the reason for a compressor
block, the system pressure, the alarm level, and the power figures at 0.01 kW
where Modbus truncates them to 0.1 kW.

**It only reads unless writing is switched on**, and then it writes only the
settings in :mod:`~.web_controls`, each within its limits. It knows six reading
endpoints — log in, list devices, list datapoints, read values, read statistics,
read the access level — and one writing one, and refuses any other. It refuses to
read the datapoints of the firmware update page: the web UI starts a firmware
update when that page is opened with an update pending, and nothing here should
come near that.

The protocol and the datapoint config IDs come from
`makerwolf/homeassistant-boesch <https://github.com/makerwolf/homeassistant-boesch>`_
(MIT License, Copyright (c) 2026 Wolfgang Lienbacher; see ``NOTICE.md``),
worked out there from a capture of the web UI on firmware IFM 1.6.5.x. The
config IDs are firmware constants, so they can change with a firmware update,
and not every heat pump has every one of them. :meth:`XCenterWeb.async_discover`
asks the controller which datapoints it does have. See
``docs/register-verification.md`` for which ones are confirmed on the
development installation.

Needs ``aiohttp`` (``pip install kermi-xcenter-modbus[web]``). Nothing else in
the library imports this module.
"""

from __future__ import annotations

import asyncio
import logging
import math
import re
import time
from collections.abc import Callable, Collection, Iterable, Mapping
from dataclasses import dataclass, field, replace
from datetime import UTC, datetime, timedelta
from enum import IntEnum
from functools import partial
from typing import Any

import aiohttp

from .web_controls import WEB_CONTROLS, ControlKind, WebControl
from .web_extras import (
    BLOCK_FLAGS,
    FRESH_WATER_TYPE,
    WEB_EXTRAS,
    ExtraKind,
    WebExtra,
)

__all__ = [
    "COOLING_CURVE_OUTDOOR",
    "FORBIDDEN_DATAPOINTS",
    "HEATING_CURVE_OUTDOOR",
    "NULL_DEVICE_ID",
    "AlarmLevel",
    "CompressorBlockState",
    "CurvePoint",
    "DiscoveredDevice",
    "HeatingMode",
    "ReadOnlyViolation",
    "WebAuthError",
    "WebControlError",
    "WebDatapoint",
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
DP_ELECTRICAL_POWER_PV = "63fd7bb0-c0eb-4559-a896-e6b76073721f"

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

#: Discovery never reads a datapoint with one of these words in its name. The
#: update page's IDs above come from one firmware; the names catch it on others.
_UPDATE_NAME = re.compile(r"update|download", re.IGNORECASE)
#: Nor one that identifies the installation or gives access to it: credentials,
#: serial numbers, network settings, names given by the owner.
_PRIVATE_NAME = re.compile(
    r"passwor|kennwort|(?:\b|_)pin(?:\b|_)|token|key|serial|serien|produktionsnummer"
    r"|production|referen|address|adresse|netmask|gateway|dns|host|(?:\b|_)mac(?:\b|_)"
    r"|mail|smtp|ssid|latitude|longitude|roompanel|name",
    re.IGNORECASE,
)
#: Datapoints per request during discovery. Another project found larger
#: requests answered with an empty list.
_READ_CHUNK = 40

#: The only requests this client sends. Everything else is refused.
_ALLOWED = frozenset(
    {
        ("POST", "Security/Login"),
        ("GET", "Device/GetAllDevices"),
        ("POST", "Datapoint/GetConfigsByDeviceType"),
        ("POST", "Datapoint/ReadValues"),
        ("POST", "Statistic/GetStatisticEx"),
        ("GET", "User/GetUserLevel"),
    }
)
#: The one request that changes something, for :data:`~.web_controls.WEB_CONTROLS`.
_WRITE = ("POST", "Datapoint/WriteValues")
#: Seconds to wait before each look at whether a written value was taken.
_CONFIRM_DELAYS = (0.5, 1.0, 2.0)
#: A fixed heating setpoint below this is not one; unset it is 0 °C.
_LOWEST_FIXED_SETPOINT = 15.0

#: Interval lengths of ``Statistic/GetStatisticEx``.
_HOURLY = 1
_MONTHLY = 4
#: Hours asked for at once, to keep the answers small.
_STATISTIC_SPAN = timedelta(days=60)
#: No x-center is older than this.
_STATISTIC_EPOCH = datetime(2015, 1, 1, tzinfo=UTC)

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
    # From here on not values the controller sends, but reasons it reports as
    # flags of their own (see ``web_extras.BLOCK_FLAGS``).
    MOTOR_OVERLOAD = 100
    OPERATING_LIMITS = 101
    OIL_TOO_COLD = 102
    DEFROST_TEMPERATURE = 103
    AFTER_DEFROST = 104
    MIN_TIME_BETWEEN_STARTS = 105
    MIN_STANDSTILL = 106
    CONTROLLER = 107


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


@dataclass(frozen=True)
class WebDatapoint:
    """One datapoint the controller lists for a type of device."""

    config_id: str
    well_known_name: str | None
    """The controller's own name, such as ``Rubin_IsDefrostingState``.

    Many datapoints have none and are known by their display name only.
    """
    display_name: str
    """Name shown in the web interface, in the language it is set to."""
    unit: str | None = None
    user_level: int | None = None
    """Access level needed to read it; the owner's login has level 10."""
    hidden: bool = False
    user_level_write: int | None = None
    """Access level needed to change it."""

    @property
    def family(self) -> str | None:
        """Prefix of the well-known name, such as ``Rubin`` or ``EcoODU``."""
        prefix, separator, _ = (self.well_known_name or "").partition("_")
        return prefix if separator else None

    @property
    def readable(self) -> bool:
        """Whether discovery may read it: no update page, nothing private."""
        names = f"{self.well_known_name or ''} {self.display_name}"
        return (
            self.config_id not in FORBIDDEN_DATAPOINTS
            and not _UPDATE_NAME.search(names)
            and not _PRIVATE_NAME.search(names)
        )


@dataclass(frozen=True)
class DiscoveredDevice:
    """A device on the web interface, with every datapoint it offers."""

    device_id: str
    address: int | None
    """Modbus device address; ``None`` for the controller itself."""
    device_type: int | None
    name: str
    datapoints: tuple[WebDatapoint, ...] = ()
    values: Mapping[str, Any] = field(default_factory=dict, repr=False)
    """Current values as sent, by config ID. One not answered is absent."""

    def find(self, name: str) -> WebDatapoint | None:
        """Return the datapoint with this name or config ID, whatever the family.

        *name* is a well-known name with or without its family prefix, so
        ``IsDefrostingState`` finds ``Rubin_IsDefrostingState`` as well as
        ``EcoODU_IsDefrostingState``; or else an exact display name. A full
        match wins over one that ignores the prefix.
        """
        if not name:
            return None
        for datapoint in self.datapoints:
            if name in (
                datapoint.config_id,
                datapoint.well_known_name,
                datapoint.display_name,
            ):
                return datapoint
        for datapoint in self.datapoints:
            if (datapoint.well_known_name or "").partition("_")[2] == name:
                return datapoint
        return None


class WebError(Exception):
    """The web interface could not be read."""


class WebAuthError(WebError):
    """The web interface rejected the password."""


class WebControlError(WebError):
    """A setting was not changed, because the value makes no sense here."""


class ReadOnlyViolation(RuntimeError):
    """A request this client must not send was attempted."""


class XCenterWebClient:
    """Session-based access to the web interface's API.

    Read-only unless created with ``allow_writes``.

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
        allow_writes: bool = False,
    ) -> None:
        """Bind to the web interface at *host* (an IP address or hostname)."""
        host = host.removeprefix("http://").removeprefix("https://").rstrip("/")
        self._session = session
        self._base = f"http://{host}/api"
        self._password = password
        self._timeout = aiohttp.ClientTimeout(total=timeout)
        self.allow_writes = allow_writes
        self._cookie: str | None = None
        self._lock = asyncio.Lock()

    def __repr__(self) -> str:
        """Describe the client without its password."""
        return f"{type(self).__name__}({self._base!r})"

    def _check_allowed(self, method: str, path: str) -> None:
        if (method, path) == _WRITE and self.allow_writes:
            return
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

    async def async_get_datapoints(self, device_type: int) -> list[WebDatapoint]:
        """Return every datapoint the controller lists for a type of device.

        Descriptions only: this reads no values, and works for the update page's
        datapoints too without going near them.
        """
        configs = await self._request(
            "POST", "Datapoint/GetConfigsByDeviceType", {"DeviceType": device_type}
        )
        found: dict[str, WebDatapoint] = {}
        for config in configs if isinstance(configs, list) else ():
            if not isinstance(config, Mapping) or not config.get("DatapointConfigId"):
                continue
            config_id = str(config["DatapointConfigId"]).lower()
            found[config_id] = WebDatapoint(
                config_id=config_id,
                well_known_name=config.get("WellKnownName") or None,
                display_name=str(config.get("DisplayName") or "").strip(),
                unit=str(config.get("Unit") or "").strip() or None,
                user_level=_integer(config.get("UserLevelRead")),
                hidden=config.get("Hidden") is True,
                user_level_write=_integer(config.get("UserLevelWrite")),
            )
        return list(found.values())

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

    async def async_get_user_level(self) -> int | None:
        """Return the access level of the login, or None if it is not a number."""
        return _integer(await self._request("GET", "User/GetUserLevel"))

    async def async_write_control(
        self, device_id: str, control: WebControl, value: bool | float
    ) -> None:
        """Change one of :data:`~.web_controls.WEB_CONTROLS` on a device.

        Raises ``ValueError`` for a value outside the control's limits. The type
        the controller gives the datapoint is checked first, so a firmware that
        uses the ID for something else is not written to.
        """
        if not self.allow_writes or control not in WEB_CONTROLS:
            raise ReadOnlyViolation(f"refusing to write {control.key}")
        encoded = control.encode(value)
        target = {"DatapointConfigId": control.config_id, "DeviceId": device_id}
        current = await self._request(
            "POST",
            "Datapoint/ReadValues",
            {"DatapointValues": [target], "IgnoreErrors": True},
        )
        found = next(
            (item for item in current or [] if isinstance(item, Mapping)), None
        )
        if found is None:
            raise WebError(f"{control.key} cannot be read, so it is not written")
        kind = str(found.get("$type") or "")
        if f"[{control.kind.value}," not in kind:
            raise WebError(f"{control.key} is of an unexpected type: {kind!r}")
        await self._request(
            *_WRITE, {"DatapointValues": [{"$type": kind, **target, "Value": encoded}]}
        )

    async def async_read_statistics(
        self,
        device_id: str,
        config_id: str,
        start: datetime,
        end: datetime,
        period: int,
    ) -> dict[datetime, float]:
        """Read the stored sum per interval, keyed by the interval's start.

        For a power in kW the sum is energy in kWh. Intervals without data, and
        values that make no sense as energy, are left out.
        """
        rows = await self._request(
            "POST",
            "Statistic/GetStatisticEx",
            {
                "DeviceId": device_id,
                "ConfigId": config_id,
                "FromUtc": start.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%S"),
                "ToUtc": end.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%S"),
                "Period": period,
            },
        )
        found: dict[datetime, float] = {}
        for row in rows if isinstance(rows, list) else ():
            if not isinstance(row, Mapping):
                continue
            moment, value = _timestamp(row.get("TimeStampUtc")), _number(row.get("Sum"))
            if moment is not None and value is not None and value >= 0:
                found[moment] = value
        return found


# -- decoding ----------------------------------------------------------------


def _integer(value: Any) -> int | None:
    """Decode a whole number, such as an address or a device type."""
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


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


def _flag(value: Any) -> bool | None:
    """Decode a flag sent as a boolean or as 0 or 1."""
    if isinstance(value, bool):
        return value
    return {0.0: False, 1.0: True}.get(_number(value))  # type: ignore[arg-type]


def _timestamp(value: Any) -> datetime | None:
    """Decode a UTC time, sent with or without a time zone."""
    if not isinstance(value, str):
        return None
    try:
        moment = datetime.fromisoformat(value)
    except ValueError:
        return None
    if moment.year == 1:  # .NET's "never"
        return None
    return moment.replace(tzinfo=UTC) if moment.tzinfo is None else moment


def _extra(value: Any, kind: ExtraKind) -> Any:
    """Decode one of the values looked up by name."""
    if kind is ExtraKind.FLAG:
        return _flag(value)
    if kind is ExtraKind.TIMESTAMP:
        return _timestamp(value)
    number = _number(value)
    if kind is ExtraKind.TEMPERATURE and number is not None and number < -273.15:
        return None  # an unfitted sensor: -999.9 or -3276.7
    return number


def _control(value: Any, control: WebControl) -> bool | int | float | None:
    """Decode the current value of a control."""
    if control.kind is ControlKind.FLAG:
        return _flag(value)
    number = _number(value)
    if number is not None and control.kind is ControlKind.OPTION:
        return int(number)
    return number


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

    extra: Mapping[str, Any] = field(default_factory=dict)
    """Values of :data:`~.web_extras.WEB_EXTRAS` by key.

    Holds only what this controller lists; ``None`` means no current value.
    """

    controls: Mapping[str, bool | int | float | None] = field(default_factory=dict)
    """Current values of :data:`~.web_controls.WEB_CONTROLS` by key.

    Holds only what this controller lists and the login may change, and nothing
    on a read-only client.
    """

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


#: How often listing the datapoints is tried before doing without them.
_LISTING_ATTEMPTS = 3
#: For how many intervals a value is kept when reading it again fails.
_KEEP_INTERVALS = 3


@dataclass(frozen=True)
class _Resolved:
    """Where the values looked up by name are on this installation."""

    extras: tuple[tuple[WebExtra, str, str], ...] = ()
    """Each value the controller lists, with its device and config ID."""
    block_flags: tuple[tuple[CompressorBlockState, str], ...] = ()
    """Block reasons the heat pump lists, with their config IDs."""
    heat_pump_id: str = ""
    controls: tuple[tuple[WebControl, str], ...] = ()
    """Each control on offer, with its device."""

    def reads(
        self, skip_extras: Collection[str] = (), skip_controls: Collection[str] = ()
    ) -> dict[str, list[str]]:
        """Return the config IDs to read, by device."""
        reads: dict[str, list[str]] = {}
        for extra, device_id, config_id in self.extras:
            if extra.key not in skip_extras:
                reads.setdefault(device_id, []).append(config_id)
        if self.block_flags:
            reads.setdefault(self.heat_pump_id, []).extend(
                config_id for _, config_id in self.block_flags
            )
        for control, device_id in self.controls:
            if control.key not in skip_controls:
                reads.setdefault(device_id, []).append(control.config_id)
        return {key: list(dict.fromkeys(ids)) for key, ids in reads.items()}


class XCenterWeb:
    """The web-only values of one installation.

    Resolves which web device is which Modbus module once, by the ``Address``
    each device reports, then reads three groups per update: the heating
    circuit, the heat pump and the controller itself. On top of those it reads
    the :data:`~.web_extras.WEB_EXTRAS` this controller lists. Failing to list or
    read them costs only those values.

    Reading those extra values and the settings on every update appears to be too
    much for the controller: on the development installation it lost its outdoor
    sensor and its fresh water station for moments at a time. So give
    *extra_interval*, and *station_interval* for the fresh water station, in
    seconds. Each device is then read only that often, no more than one of them
    per update after the first, and a value that fails to come is kept for
    :data:`_KEEP_INTERVALS` intervals. Without them everything is read every time.

    Even once every ten minutes, reading the fresh water station was followed by
    such an alarm now and then. With *read_station* off nothing is read from it.
    """

    def __init__(
        self,
        client: XCenterWebClient,
        *,
        heat_pump_address: int = 40,
        circuit_address: int = 50,
        hot_water_address: int = 51,
        extra_interval: float = 0,
        station_interval: float | None = None,
        read_station: bool = True,
    ) -> None:
        """Read through *client* for the modules at the given Modbus addresses."""
        self.skip_extras: Collection[str] = ()
        """Keys of extra values not worth reading, because nobody uses them."""
        self.skip_controls: Collection[str] = ()
        """Keys of settings whose current value is not worth reading."""
        self._extra_interval = extra_interval
        self._station_interval = (
            extra_interval if station_interval is None else station_interval
        )
        self._read_station = read_station
        self._read_at: dict[str, float] = {}
        self._raw: dict[tuple[str, str], tuple[Any, float]] = {}
        self._good: dict[str, tuple[Any, float]] = {}
        self._client = client
        self._heat_pump_address = heat_pump_address
        self._circuit_address = circuit_address
        self._hot_water_address = hot_water_address
        self._device_ids: dict[int, str] | None = None
        self._devices: list[dict[str, Any]] = []
        self._resolved: _Resolved | None = None
        self._listing_attempts = 0

    async def _async_device_ids(self) -> dict[int, str]:
        if self._device_ids is None:
            found: dict[int, str] = {}
            self._devices = await self._client.async_get_devices()
            for device in self._devices:
                address = _integer(device.get("Address"))
                if address is not None and device.get("DeviceId"):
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
        reading = self.decode(raw)
        resolved = await self._async_resolve(ids)
        return reading if not resolved else await self._async_add(reading, resolved)

    async def _async_resolve(self, ids: Mapping[int, str]) -> _Resolved | None:
        """Look the extra values up in the controller's list, once."""
        if self._resolved is not None or self._listing_attempts >= _LISTING_ATTEMPTS:
            return self._resolved
        self._listing_attempts += 1
        types = {
            str(device.get("DeviceId")): _integer(device.get("DeviceType"))
            for device in self._devices
        }
        types[NULL_DEVICE_ID] = 0
        modules = {
            "heat_pump": ids[self._heat_pump_address],
            "storage_heating": ids[self._circuit_address],
            "storage_hot_water": ids.get(self._hot_water_address),
            "controller": NULL_DEVICE_ID,
            "fresh_water": next(
                (
                    key
                    for key, kind in types.items()
                    if kind == FRESH_WATER_TYPE and self._read_station
                ),
                None,
            ),
        }
        level: int | None = None
        listed: dict[int, tuple[WebDatapoint, ...]] = {}
        devices: dict[str, DiscoveredDevice] = {}
        try:
            for module, device_id in modules.items():
                if device_id is None or (kind := types.get(device_id)) is None:
                    continue
                if kind not in listed:
                    listed[kind] = tuple(await self._client.async_get_datapoints(kind))
                devices[module] = DiscoveredDevice(
                    device_id, None, kind, "", listed[kind]
                )
        except WebAuthError:
            raise
        except WebError as err:
            _LOGGER.debug("Cannot list the web interface's datapoints: %s", err)
            return None

        if self._client.allow_writes:
            try:
                level = await self._client.async_get_user_level()
            except WebAuthError:
                raise
            except WebError as err:
                if self._listing_attempts < _LISTING_ATTEMPTS:
                    return None  # everything is looked up again next time
                _LOGGER.warning(
                    "No web controls: cannot read the login's access level: %s", err
                )

        def find(module: str, names: Iterable[str]) -> WebDatapoint | None:
            if (device := devices.get(module)) is None:
                return None
            found = (device.find(name) for name in names)
            return next((item for item in found if item and item.readable), None)

        extras = [
            (extra, devices[extra.module].device_id, datapoint.config_id)
            for extra in WEB_EXTRAS
            if (datapoint := find(extra.module, extra.names)) is not None
        ]
        flags = [
            (CompressorBlockState[reason], datapoint.config_id)
            for reason, names in BLOCK_FLAGS
            if (datapoint := find("heat_pump", names)) is not None
        ]
        controls = [
            (control, devices[control.module].device_id)
            for control in WEB_CONTROLS
            if level is not None
            and control.module in devices
            and any(
                datapoint.config_id == control.config_id
                and datapoint.user_level_write is not None
                and datapoint.user_level_write <= level
                for datapoint in devices[control.module].datapoints
            )
        ]
        self._resolved = _Resolved(
            tuple(extras), tuple(flags), modules["heat_pump"] or "", tuple(controls)
        )
        return self._resolved

    async def _async_add(self, reading: WebReading, resolved: _Resolved) -> WebReading:
        """Read the extra values that are due and add all of them to *reading*."""
        reads = resolved.reads(self.skip_extras, self.skip_controls)
        for device_id in self._due(reads):
            await self._async_read_extra(device_id, reads[device_id])
        extra = {
            item.key: self._last(
                f"extra {item.key}",
                device_id,
                config_id,
                partial(_extra, kind=item.kind),
            )
            for item, device_id, config_id in resolved.extras
        }
        controls = {
            control.key: self._last(
                f"control {control.key}",
                device_id,
                control.config_id,
                partial(_control, control=control),
            )
            for control, device_id in resolved.controls
        }
        block = reading.compressor_block_state
        if block is None and resolved.block_flags:
            flags = [
                (
                    reason,
                    self._last(
                        f"block {reason.name}", resolved.heat_pump_id, config_id, _flag
                    ),
                )
                for reason, config_id in resolved.block_flags
            ]
            if any(is_set is not None for _, is_set in flags):
                block = next(
                    (reason for reason, is_set in flags if is_set),
                    CompressorBlockState.NONE,
                )
        return replace(
            reading, extra=extra, controls=controls, compressor_block_state=block
        )

    def _interval(self, device_id: str) -> float:
        """Return how many seconds to leave between reads of a device's extras."""
        station = any(
            str(device.get("DeviceId")) == device_id
            and _integer(device.get("DeviceType")) == FRESH_WATER_TYPE
            for device in self._devices
        )
        return self._station_interval if station else self._extra_interval

    def _due(self, device_ids: Iterable[str]) -> list[str]:
        """Return the devices to read now: all at first, then one at a time."""
        now = time.monotonic()
        overdue = {
            device_id: now - self._read_at[device_id] - self._interval(device_id)
            for device_id in device_ids
            if device_id in self._read_at
        }
        new = [device_id for device_id in device_ids if device_id not in overdue]
        always = [key for key in overdue if not self._interval(key)]
        spaced = [
            key
            for key, by in sorted(overdue.items(), key=lambda item: -item[1])
            if by >= 0 and key not in always
        ]
        return new + always + ([] if new else spaced[:1])

    async def _async_read_extra(self, device_id: str, config_ids: list[str]) -> None:
        """Read values of one device and remember those that came."""
        self._read_at[device_id] = time.monotonic()
        try:
            for start in range(0, len(config_ids), _READ_CHUNK):
                self._remember(
                    device_id,
                    await self._client.async_read_values(
                        device_id, config_ids[start : start + _READ_CHUNK]
                    ),
                )
        except WebAuthError:
            raise
        except WebError as err:
            _LOGGER.debug("Cannot read the extra web values: %s", err)

    def _remember(self, device_id: str, read: Mapping[str, Any]) -> None:
        now = time.monotonic()
        for config_id, value in read.items():
            self._raw[(device_id, config_id.lower())] = (value, now)

    def _last(
        self, slot: str, device_id: str, config_id: str, decode: Callable[[Any], Any]
    ) -> Any:
        """Return a value as last read, or None if there is none or it is too old.

        A read that brings no usable value leaves the previous one in place for a
        while: the controller now and then answers without values.
        """
        raw, read_at = self._raw.get((device_id, config_id.lower()), (None, 0.0))
        if (value := decode(raw)) is not None:
            self._good[slot] = (value, read_at)
        value, read_at = self._good.get(slot, (None, 0.0))
        if read_at >= self._read_at.get(device_id, 0.0):
            return value
        age = time.monotonic() - read_at
        return value if age <= _KEEP_INTERVALS * self._interval(device_id) else None

    async def async_write_control(self, key: str, value: bool | float) -> None:
        """Change a setting that :attr:`WebReading.controls` offers, and check it.

        Raises :class:`WebError` if the controller refuses it or does not report
        the new value within a few seconds, :class:`WebControlError` if the value
        makes no sense on this installation, and ``ValueError`` if it is outside
        the control's limits.
        """
        control, device_id = next(
            (
                item
                for item in (self._resolved.controls if self._resolved else ())
                if item[0].key == key
            ),
            (None, ""),
        )
        if control is None:
            raise WebError(f"this controller does not offer {key}")
        wanted = control.encode(value)
        if key == "heating_mode" and wanted == HeatingMode.FIXED:
            await self._async_check_fixed_setpoint(device_id)
        await self._client.async_write_control(device_id, control, wanted)
        if control.momentary:
            await self._async_release(device_id, control)
            return
        for delay in _CONFIRM_DELAYS:
            await asyncio.sleep(delay)
            read = await self._client.async_read_values(device_id, [control.config_id])
            self._remember(device_id, read)
            now = next((_control(item, control) for item in read.values()), None)
            if now is not None and math.isclose(now, wanted, abs_tol=0.01):
                return
        raise WebError(f"{key} was sent but the controller still reports {now}")

    async def _async_release(self, device_id: str, control: WebControl) -> None:
        """Clear a trigger the controller does not clear itself.

        A reset left on could clear every later alarm before anyone sees it.
        """
        for delay in _CONFIRM_DELAYS:
            await asyncio.sleep(delay)
            try:
                read = await self._client.async_read_values(
                    device_id, [control.config_id]
                )
            except WebAuthError:
                raise
            except WebError:
                continue
            self._remember(device_id, read)
            if any(_control(item, control) is False for item in read.values()):
                return
        await self._client.async_write_control(device_id, control, False)
        self._remember(device_id, {control.config_id: False})

    async def _async_check_fixed_setpoint(self, device_id: str) -> None:
        """Refuse the fixed mode without a setpoint: it would stop the heating."""
        read = await self._client.async_read_values(
            device_id, [DP_FIXED_SETPOINT_HEATING]
        )
        setpoint = _number(read.get(DP_FIXED_SETPOINT_HEATING))
        if setpoint is None or setpoint < _LOWEST_FIXED_SETPOINT:
            raise WebControlError(f"the fixed heating setpoint is {setpoint} °C")

    async def async_energy_since(self, config_id: str) -> datetime | None:
        """Return the month a heat pump power was first above zero, or None.

        *config_id* is one of the power datapoints, such as
        :data:`DP_ELECTRICAL_POWER`.
        """
        ids = await self._async_device_ids()
        months = await self._client.async_read_statistics(
            ids[self._heat_pump_address],
            config_id,
            _STATISTIC_EPOCH,
            datetime.now(UTC),
            _MONTHLY,
        )
        return min((month for month, energy in months.items() if energy), default=None)

    async def async_hourly_energy(
        self, config_id: str, start: datetime, end: datetime
    ) -> dict[datetime, float]:
        """Return the energy in kWh of each full hour from *start* to *end*.

        The controller has kept these since it was commissioned. Leave out the
        current hour, which is not complete yet.
        """
        ids = await self._async_device_ids()
        energy: dict[datetime, float] = {}
        while start < end:
            until = min(start + _STATISTIC_SPAN, end)
            read = await self._client.async_read_statistics(
                ids[self._heat_pump_address], config_id, start, until, _HOURLY
            )
            energy.update(
                {hour: value for hour, value in read.items() if start <= hour < until}
            )
            start = until
        return energy

    async def async_discover(self) -> list[DiscoveredDevice]:
        """List every device with all its datapoints and their current values.

        For finding out what an installation offers, not for polling: it sends
        a dozen or so requests. Datapoints that are not
        :attr:`~WebDatapoint.readable` are listed but not read. A device whose
        datapoints cannot be listed or read is returned with what there is.
        """
        by_type: dict[int | None, list[WebDatapoint]] = {}
        discovered = []
        for device in await self._client.async_get_devices():
            if not device.get("DeviceId"):
                continue
            device_id = str(device["DeviceId"])
            device_type = _integer(device.get("DeviceType"))
            if device_type is None and device_id == NULL_DEVICE_ID:
                device_type = 0
            values: dict[str, Any] = {}
            try:
                if device_type is not None and device_type not in by_type:
                    by_type[device_type] = await self._client.async_get_datapoints(
                        device_type
                    )
                ids = [
                    datapoint.config_id
                    for datapoint in by_type.get(device_type, ())
                    if datapoint.readable
                    and (self._read_station or device_type != FRESH_WATER_TYPE)
                ]
                for start in range(0, len(ids), _READ_CHUNK):
                    values.update(
                        await self._client.async_read_values(
                            device_id, ids[start : start + _READ_CHUNK]
                        )
                    )
            except WebAuthError:
                raise
            except WebError as err:
                _LOGGER.debug("Discovery of device type %s: %s", device_type, err)
            discovered.append(
                DiscoveredDevice(
                    device_id=device_id,
                    address=_integer(device.get("Address")),
                    device_type=device_type,
                    name=str(device.get("Name") or ""),
                    datapoints=tuple(by_type.get(device_type, ())),
                    values=values,
                )
            )
        return discovered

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
