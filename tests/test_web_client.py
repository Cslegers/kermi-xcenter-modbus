"""Tests for the web client, against a fake aiohttp session.

No password used here is real; "pw-test" exists only in this file.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass, field, replace
from datetime import UTC, datetime, timedelta
from typing import Any

import pytest

from kermi_xcenter_modbus import web_client, web_extras
from kermi_xcenter_modbus.web_client import (
    DP_CHARGING_CIRCUIT_PRESSURE,
    DP_COMPRESSOR_BLOCK_STATE,
    DP_COOLING_CURVE,
    DP_ELECTRICAL_POWER,
    DP_ELECTRICAL_POWER_HOT_WATER,
    DP_ERROR_SETPOINT_HEATING,
    DP_FIXED_SETPOINT_COOLING,
    DP_FIXED_SETPOINT_HEATING,
    DP_GLOBAL_ALARM,
    DP_HEATING_CURVE,
    DP_HEATING_MODE,
    DP_MIXER_POSITION,
    DP_SEASON_OUTDOOR_TEMPERATURE,
    DP_THERMAL_POWER,
    FORBIDDEN_DATAPOINTS,
    HEATING_CURVE_OUTDOOR,
    NULL_DEVICE_ID,
    AlarmLevel,
    CompressorBlockState,
    CurvePoint,
    HeatingMode,
    ReadOnlyViolation,
    WebAuthError,
    WebControlError,
    WebError,
    XCenterWeb,
    XCenterWebClient,
)
from kermi_xcenter_modbus.web_controls import WEB_CONTROLS, ControlKind
from kermi_xcenter_modbus.web_extras import BLOCK_FLAGS

PASSWORD = "pw-test"
HOST = "192.0.2.21"
HEAT_PUMP_ID = "id-40"
CIRCUIT_ID = "id-50"

DEVICES = [
    {"DeviceId": NULL_DEVICE_ID, "Address": None, "Name": "x-center"},
    {
        "DeviceId": HEAT_PUMP_ID,
        "Address": 40,
        "Name": "x-change dynamic pro",
        "DeviceType": 97,
    },
    {
        "DeviceId": CIRCUIT_ID,
        "Address": "50",
        "Name": "Speichersystemmodul",
        "DeviceType": 95,
    },
    {
        "DeviceId": "id-51",
        "Address": 51,
        "Name": "Speichersystemmodul",
        "DeviceType": 95,
    },
]


def _config(config_id: str, wkn: str | None, name: str, **extra: Any) -> dict[str, Any]:
    return {
        "DatapointConfigId": config_id,
        "WellKnownName": wkn,
        "DisplayName": name,
        "Unit": "",
        "UserLevelRead": 10,
        "Hidden": False,
        **extra,
    }


DEFROST = "dp-defrost"
CONFIGS: dict[int, list[dict[str, Any]]] = {
    0: [
        _config(DP_GLOBAL_ALARM, "GlobalAlarmFlag", "Alarmzustand"),
        _config("dp-ip", "HomeIPAddress", "IP-Adresse"),
        _config("dp-update", "System_SoftwareUpdateState", "Status"),
        _config(sorted(FORBIDDEN_DATAPOINTS)[0], None, "Harmlos"),
    ],
    95: [_config(DP_MIXER_POSITION, "HeatingCircuit_MixerPosition", "Mischer")],
    97: [
        _config(DEFROST.upper(), "Rubin_IsDefrostingState", "Abtauen"),
        _config(DP_THERMAL_POWER, "Rubin_CurrentOutputCapacity", "Leistung", Unit="kW"),
        _config("dp-serial", None, "Seriennummer"),
        _config("dp-starts", "", "Anzahl der Verdichterstarts", UserLevelRead="30"),
        {"DisplayName": "no config id"},
    ],
}


def _curve(xs, ys) -> dict[str, Any]:
    return {
        "CurveValues": [
            {"XValue": x, "YValue": y} for x, y in zip(xs, ys, strict=True)
        ],
        "Info": 0,
    }


# Shaped on Cor's read-only probe of 21 Dec 2026 where it has values: heating
# mode 0, fixed setpoint 0.0, mixer at 61 %, 0.97 kW electrical, 4.65 kW
# thermal. The curve and the rest are made up.
HEATING_CURVE = _curve(HEATING_CURVE_OUTDOOR, (38, 36, 34, 32, 30.5, 29, 27, 25, 23))
VALUES: dict[tuple[str, str], Any] = {
    (CIRCUIT_ID, DP_HEATING_MODE): 0,
    (CIRCUIT_ID, DP_FIXED_SETPOINT_HEATING): 0.0,
    (CIRCUIT_ID, DP_FIXED_SETPOINT_COOLING): "NaN",
    (CIRCUIT_ID, DP_HEATING_CURVE): HEATING_CURVE,
    (CIRCUIT_ID, DP_COOLING_CURVE): _curve((15, 25, 30, 35, 40), (18,) * 5),
    (CIRCUIT_ID, DP_MIXER_POSITION): 61.0,
    (CIRCUIT_ID, DP_SEASON_OUTDOOR_TEMPERATURE): 4.716547,
    # A datapoint locked at the user's access level.
    (CIRCUIT_ID, DP_ERROR_SETPOINT_HEATING): "Lesen nicht erlaubt",
    (HEAT_PUMP_ID, DP_COMPRESSOR_BLOCK_STATE): 9,
    (HEAT_PUMP_ID, DP_CHARGING_CIRCUIT_PRESSURE): 1.4,
    (HEAT_PUMP_ID, DP_THERMAL_POWER): 4.65,
    (HEAT_PUMP_ID, DP_ELECTRICAL_POWER): 0.97,
    (HEAT_PUMP_ID, DP_ELECTRICAL_POWER_HOT_WATER): "NaN",
    (NULL_DEVICE_ID, DP_GLOBAL_ALARM): 2,
}


@dataclass
class FakeCookie:
    value: str


@dataclass
class FakeResponse:
    body: Any
    status: int = 200
    content_type: str = "application/json"
    cookies: dict[str, FakeCookie] = field(default_factory=dict)

    @property
    def ok(self) -> bool:
        return self.status < 400

    def raise_for_status(self) -> None:
        if not self.ok:
            raise web_client.aiohttp.ClientResponseError(
                None,  # type: ignore[arg-type]
                (),
                status=self.status,
            )

    async def json(self, content_type: str | None = "application/json") -> Any:
        if content_type is not None and self.content_type != content_type:
            raise web_client.aiohttp.ContentTypeError(None, ())  # type: ignore[arg-type]
        if isinstance(self.body, str):
            return json.loads(self.body)
        return self.body

    async def __aenter__(self) -> FakeResponse:
        return self

    async def __aexit__(self, *args: object) -> None:
        return None


class FakeController:
    """An x-center web interface that records every request it is sent."""

    def __init__(self) -> None:
        self.password = PASSWORD
        self.values = dict(VALUES)
        self.configs = dict(CONFIGS)
        self.sessions_issued = 0
        self.valid_cookies: set[str] = set()
        self.calls: list[tuple[str, str, Any, dict[str, str]]] = []
        self.types: dict[str, str] = {}
        self.self_clearing: set[str] = set()
        self.user_level: Any = 20
        self.level_failures = 0
        self.write_error: str | None = None
        self.ignores_writes = False

    def post(self, url: str, *, json: Any = None, **kwargs: Any) -> FakeResponse:
        return self.request("POST", url, json=json, **kwargs)

    def request(
        self,
        method: str,
        url: str,
        *,
        json: Any = None,
        headers: dict[str, str] | None = None,
        timeout: Any = None,
    ) -> FakeResponse:
        path = url.removeprefix(f"http://{HOST}/api/")
        self.calls.append((method, path, json, dict(headers or {})))
        if path == "Security/Login":
            if json.get("Password") != self.password:
                return FakeResponse({"isValid": False})
            self.sessions_issued += 1
            cookie = f"session-{self.sessions_issued}"
            self.valid_cookies.add(cookie)
            return FakeResponse(
                {"isValid": True}, cookies={"XCenter": FakeCookie(cookie)}
            )
        cookie = (headers or {}).get("Cookie", "").removeprefix("XCenter=")
        if cookie not in self.valid_cookies:
            # An expired session gets the login page, not JSON.
            return FakeResponse("<html></html>", content_type="text/html")
        if path == f"Device/GetAllDevices/{NULL_DEVICE_ID}":
            return FakeResponse({"StatusCode": 0, "ResponseData": DEVICES})
        if path == f"Datapoint/GetConfigsByDeviceType/{NULL_DEVICE_ID}":
            if json["DeviceType"] not in self.configs:
                return FakeResponse({"StatusCode": 1, "DisplayText": "no such type"})
            return FakeResponse(
                {"StatusCode": 0, "ResponseData": self.configs[json["DeviceType"]]}
            )
        if path == f"Datapoint/ReadValues/{NULL_DEVICE_ID}":
            assert json["IgnoreErrors"] is True
            out = []
            for item in json["DatapointValues"]:
                key = (item["DeviceId"], item["DatapointConfigId"])
                if key in self.values:
                    out.append(
                        {
                            "DatapointConfigId": item["DatapointConfigId"],
                            "DeviceId": item["DeviceId"],
                            "Value": self.values[key],
                            "$type": self.types.get(key[1], ""),
                        }
                    )
            return FakeResponse({"StatusCode": 0, "ResponseData": out})
        if path == f"User/GetUserLevel/{NULL_DEVICE_ID}":
            if self.level_failures:
                self.level_failures -= 1
                return FakeResponse({"StatusCode": 5, "DisplayText": "busy"})
            return FakeResponse({"StatusCode": 0, "ResponseData": self.user_level})
        if path == f"Datapoint/WriteValues/{NULL_DEVICE_ID}":
            if self.write_error:
                return FakeResponse({"StatusCode": 5, "DisplayText": self.write_error})
            for item in json["DatapointValues"]:
                key = (item["DeviceId"], item["DatapointConfigId"])
                assert item["$type"] == self.types[key[1]]
                if not self.ignores_writes:
                    self.values[key] = (
                        False if key[1] in self.self_clearing else item["Value"]
                    )
            return FakeResponse({"StatusCode": 0, "ResponseData": None})
        if path == f"Statistic/GetStatisticEx/{NULL_DEVICE_ID}":
            return FakeResponse(
                {"StatusCode": 0, "ResponseData": self.statistics(json)}
            )
        return FakeResponse({"StatusCode": 404, "DisplayText": "unknown"}, status=404)

    def statistics(self, query: dict[str, Any]) -> list[dict[str, Any]]:
        """Serve 0.5 kWh per hour from 5 Nov 2026 on, like the real one does."""
        start = datetime.fromisoformat(query["FromUtc"])
        end = datetime.fromisoformat(query["ToUtc"])
        first = datetime(2026, 11, 5)
        if query["Period"] == 4:
            months = {datetime(2026, 9, 1): None, datetime(2026, 10, 1): 0.0}
            months |= {datetime(2026, 11, 1): 312.0}
            rows = list(months.items())
        else:
            count = int((end - start) / timedelta(hours=1)) + 1
            hours = [start + timedelta(hours=i) for i in range(count)]
            rows = [(hour, 0.5 if hour >= first else None) for hour in hours]
        return [{"TimeStampUtc": f"{t.isoformat()}Z", "Sum": v} for t, v in rows]

    def expire_sessions(self) -> None:
        self.valid_cookies.clear()

    @property
    def paths(self) -> list[tuple[str, str]]:
        return [(method, path.split("/0000")[0]) for method, path, *_ in self.calls]


@pytest.fixture
def controller() -> FakeController:
    return FakeController()


@pytest.fixture
def client(controller: FakeController) -> XCenterWebClient:
    return XCenterWebClient(controller, HOST, PASSWORD)  # type: ignore[arg-type]


# -- the client ----------------------------------------------------------------


async def test_login_then_read_sends_cookie_by_hand(
    controller: FakeController, client: XCenterWebClient
) -> None:
    values = await client.async_read_values(HEAT_PUMP_ID, [DP_ELECTRICAL_POWER])
    assert values == {DP_ELECTRICAL_POWER: 0.97}
    login, read = controller.calls
    assert login[1] == "Security/Login"
    assert read[3]["Cookie"] == "XCenter=session-1"
    assert read[2]["IgnoreErrors"] is True


async def test_expired_session_logs_in_again_once(
    controller: FakeController, client: XCenterWebClient
) -> None:
    await client.async_get_devices()
    controller.expire_sessions()
    assert len(await client.async_get_devices()) == 4
    assert controller.sessions_issued == 2


async def test_wrong_password_raises_auth_error_without_the_password(
    controller: FakeController,
) -> None:
    client = XCenterWebClient(controller, HOST, "not-the-password")  # type: ignore[arg-type]
    with pytest.raises(WebAuthError) as caught:
        await client.async_get_devices()
    assert "not-the-password" not in str(caught.value)
    assert "not-the-password" not in repr(client)


async def test_unreachable_web_raises_web_error() -> None:
    class Unreachable:
        def post(self, *args: Any, **kwargs: Any) -> Any:
            raise web_client.aiohttp.ClientConnectionError("no route to host")

    client = XCenterWebClient(Unreachable(), HOST, PASSWORD)  # type: ignore[arg-type]
    with pytest.raises(WebError) as caught:
        await client.async_login()
    assert PASSWORD not in str(caught.value)


@pytest.mark.parametrize(
    ("method", "path"),
    [
        ("POST", "Datapoint/WriteValues"),
        ("POST", "System/InitiateApplicationUpdate"),
        ("POST", "Scene/ExecuteScene"),
        ("POST", "Alarm/ClearCurrentAlarms"),
        ("GET", "Datapoint/ReadValues"),
    ],
)
async def test_refuses_every_request_but_the_reads(
    controller: FakeController, client: XCenterWebClient, method: str, path: str
) -> None:
    with pytest.raises(ReadOnlyViolation):
        await client._request(method, path, {})
    assert controller.calls == []


@pytest.mark.parametrize("config_id", sorted(FORBIDDEN_DATAPOINTS))
async def test_refuses_update_page_datapoints(
    controller: FakeController, client: XCenterWebClient, config_id: str
) -> None:
    with pytest.raises(ReadOnlyViolation):
        await client.async_read_values(NULL_DEVICE_ID, [DP_GLOBAL_ALARM, config_id])
    assert controller.calls == []


def test_the_only_write_method_takes_listed_controls() -> None:
    names = {name.lower() for name in dir(XCenterWebClient) + dir(XCenterWeb)}
    found = {name for name in names if "write" in name or "update_firmware" in name}
    assert found == {"async_write_control"}


def test_host_with_scheme_is_accepted(controller: FakeController) -> None:
    client = XCenterWebClient(controller, f"http://{HOST}/", PASSWORD)  # type: ignore[arg-type]
    assert repr(client) == f"XCenterWebClient('http://{HOST}/api')"


# -- the installation view ---------------------------------------------------


async def test_full_update_decodes_every_value(
    controller: FakeController, client: XCenterWebClient
) -> None:
    reading = await XCenterWeb(client).async_update()

    assert reading.heating_mode is HeatingMode.CURVE
    assert reading.fixed_setpoint_heating == 0.0
    assert reading.fixed_setpoint_cooling is None  # "NaN"
    assert reading.heating_curve is not None
    assert len(reading.heating_curve) == 9
    assert reading.heating_curve[0] == CurvePoint(-20.0, 38.0)
    assert reading.curve_point(0) == 30.5
    assert reading.curve_point(30, cooling=True) == 18.0
    assert reading.curve_point(7) is None
    assert reading.mixer_position == 61.0
    assert reading.season_outdoor_temperature == pytest.approx(4.716547)
    assert reading.error_setpoint_heating is None  # locked: error string
    assert reading.compressor_block_state is CompressorBlockState.LOW_FLOW
    assert reading.charging_circuit_pressure == 1.4
    assert reading.thermal_power == 4.65
    assert reading.electrical_power == 0.97
    assert reading.electrical_power_hot_water is None
    assert reading.thermal_power_cooling is None  # not served at all
    assert reading.alarm_level is AlarmLevel.WARNING


async def test_update_sends_only_allowed_reads(
    controller: FakeController, client: XCenterWebClient
) -> None:
    web = XCenterWeb(client)
    await web.async_update()
    await web.async_update()
    assert set(controller.paths) == {
        ("POST", "Security/Login"),
        ("GET", "Device/GetAllDevices"),
        ("POST", "Datapoint/GetConfigsByDeviceType"),
        ("POST", "Datapoint/ReadValues"),
    }
    # Devices and datapoints are resolved once, then per update three reads and
    # one for the heat pump's extra values.
    assert controller.paths.count(("GET", "Device/GetAllDevices")) == 1
    assert controller.paths.count(("POST", "Datapoint/GetConfigsByDeviceType")) == 3
    assert controller.paths.count(("POST", "Datapoint/ReadValues")) == 8
    requested = {
        item["DatapointConfigId"]
        for method, path, payload, _ in controller.calls
        if path.startswith("Datapoint/ReadValues")
        for item in payload["DatapointValues"]
    }
    assert not requested & FORBIDDEN_DATAPOINTS


async def test_reads_each_group_from_its_own_device(
    controller: FakeController, client: XCenterWebClient
) -> None:
    await XCenterWeb(client).async_update()
    devices = {
        item["DatapointConfigId"]: item["DeviceId"]
        for _, path, payload, _ in controller.calls
        if path.startswith("Datapoint/ReadValues")
        for item in payload["DatapointValues"]
    }
    assert devices[DP_HEATING_CURVE] == CIRCUIT_ID
    assert devices[DP_ELECTRICAL_POWER] == HEAT_PUMP_ID
    assert devices[DP_GLOBAL_ALARM] == NULL_DEVICE_ID


async def test_missing_module_on_the_web_is_an_error(
    client: XCenterWebClient,
) -> None:
    with pytest.raises(WebError, match="address 52"):
        await XCenterWeb(client, circuit_address=52).async_update()


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        (0, HeatingMode.CURVE),
        (1, HeatingMode.FIXED),
        (2, HeatingMode.OFF),
        ("1", HeatingMode.FIXED),
        (7, None),
        (1.5, None),
        ("NaN", None),
        (None, None),
        (True, None),
        ("Lesen nicht erlaubt", None),
    ],
)
def test_heating_mode_decoding(raw: Any, expected: HeatingMode | None) -> None:
    assert XCenterWeb.decode({DP_HEATING_MODE: raw}).heating_mode is expected


@pytest.mark.parametrize(
    "raw",
    [None, "NaN", [], {"CurveValues": []}, {"CurveValues": [{"XValue": "NaN"}]}],
)
def test_unreadable_curve_is_none(raw: Any) -> None:
    assert XCenterWeb.decode({DP_HEATING_CURVE: raw}).heating_curve is None


def test_curve_is_sorted_by_outdoor_temperature() -> None:
    curve = _curve((20, -20, 0), (23, 38, 30))
    reading = XCenterWeb.decode({DP_HEATING_CURVE: curve})
    assert [point.outdoor for point in reading.heating_curve or ()] == [-20, 0, 20]


def test_power_fields_match_the_modbus_component() -> None:
    from kermi_xcenter_modbus.devices.heat_pump import PowerEfficiency

    modbus = set(PowerEfficiency.declared_fields)
    assert set(web_client.WebReading.POWER_FIELDS) <= modbus


# -- v1.1: compressor block, pressure, COP -----------------------------------


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        (0, CompressorBlockState.NONE),
        ("0", CompressorBlockState.NONE),
        (0.0, CompressorBlockState.NONE),
        (9, CompressorBlockState.LOW_FLOW),
        ("LOW_FLOW", CompressorBlockState.LOW_FLOW),
        ("ODU_Compressor_Block_None", CompressorBlockState.NONE),
        (None, None),
        ("NaN", None),
        (12, None),
        ("Lesen nicht erlaubt", None),
    ],
)
def test_compressor_block_decoding(
    raw: Any, expected: CompressorBlockState | None
) -> None:
    reading = XCenterWeb.decode({DP_COMPRESSOR_BLOCK_STATE: raw})
    assert reading.compressor_block_state is expected


def test_undecodable_enum_is_logged_once(caplog: pytest.LogCaptureFixture) -> None:
    web_client._LOGGED_UNDECODABLE.clear()
    with caplog.at_level("INFO", logger=web_client.__name__):
        XCenterWeb.decode({DP_COMPRESSOR_BLOCK_STATE: 12})
        XCenterWeb.decode({DP_COMPRESSOR_BLOCK_STATE: 13})
    messages = [r.getMessage() for r in caplog.records]
    assert len(messages) == 1
    assert "CompressorBlockState value 12" in messages[0]


@pytest.mark.parametrize(
    ("raw", "expected"),
    [(1.4, 1.4), ("1.6", 1.6), (0, None), (0.0, None), ("0", None), ("NaN", None)],
)
def test_pressure_zero_is_no_reading(raw: Any, expected: float | None) -> None:
    reading = XCenterWeb.decode({DP_CHARGING_CIRCUIT_PRESSURE: raw})
    assert reading.charging_circuit_pressure == expected


@pytest.mark.parametrize(
    ("thermal", "electrical", "expected"),
    [
        (4.65, 0.97, 4.65 / 0.97),
        (1.0, 0.2, 5.0),
        (1.0, 0.19, None),
        (0.0, 0.0, None),
        ("NaN", 0.97, None),
        (4.65, None, None),
    ],
)
def test_cop_from_web_power(
    thermal: Any, electrical: Any, expected: float | None
) -> None:
    reading = XCenterWeb.decode(
        {DP_THERMAL_POWER: thermal, DP_ELECTRICAL_POWER: electrical}
    )
    assert reading.cop == (None if expected is None else pytest.approx(expected))


# -- discovery ---------------------------------------------------------------


def _read_ids(controller: FakeController) -> list[list[str]]:
    return [
        [item["DatapointConfigId"] for item in payload["DatapointValues"]]
        for _, path, payload, _ in controller.calls
        if path.startswith("Datapoint/ReadValues")
    ]


async def test_discover_lists_every_device_with_values(
    controller: FakeController, client: XCenterWebClient
) -> None:
    controller.values[(HEAT_PUMP_ID, DEFROST)] = True
    devices = await XCenterWeb(client).async_discover()

    assert [(d.address, d.device_type) for d in devices] == [
        (None, 0),
        (40, 97),
        (50, 95),
        (51, 95),
    ]
    heat_pump = devices[1]
    assert len(heat_pump.datapoints) == 4  # the entry without an ID is dropped
    assert heat_pump.values == {DEFROST: True, DP_THERMAL_POWER: 4.65}
    # Both storage modules share a catalogue but not their values.
    assert devices[2].datapoints == devices[3].datapoints
    assert devices[2].values == {DP_MIXER_POSITION: 61.0}
    assert devices[3].values == {}
    asked = [p for p in controller.paths if "GetConfigsByDeviceType" in p[1]]
    assert len(asked) == 3


async def test_datapoint_description(client: XCenterWebClient) -> None:
    defrost, power, _, starts = await client.async_get_datapoints(97)
    assert defrost.config_id == DEFROST  # lower-cased
    assert defrost.family == "Rubin"
    assert defrost.unit is None
    assert power.unit == "kW"
    assert starts.well_known_name is None
    assert starts.family is None
    assert starts.user_level == 30


async def test_discover_never_reads_update_page_or_private_datapoints(
    controller: FakeController, client: XCenterWebClient
) -> None:
    await XCenterWeb(client).async_discover()
    requested = {config_id for ids in _read_ids(controller) for config_id in ids}
    assert not requested & (FORBIDDEN_DATAPOINTS | {"dp-update", "dp-ip", "dp-serial"})
    assert DP_GLOBAL_ALARM in requested


@pytest.mark.parametrize(
    ("wkn", "name", "readable"),
    [
        ("Rubin_IsDefrostingState", "Abtauen", True),
        ("Rubin_StateSinceUtc", "Status seit", True),
        ("Rubin_SWVersion_Major", "Version SW: Major", True),
        ("BufferSystem_StateDigitalInput1", "DI1 (X8) Status", True),
        ("InitiateApplicationUpdate", "Ausführen", False),
        (None, "Softwareupdate Status", False),
        ("System_DownloadProgress", "Fortschritt", False),
        (None, "Produktionsnummer", False),
        ("SystemHostName", "", False),
        ("HardwareKey", "", False),
        ("Wifi_Password", "", False),
        ("WiFiClientSSID", "WiFi-Client SSID", False),
        ("SmtpUser", "SMTP User", False),
        (None, "PIN", False),
    ],
)
def test_readable(wkn: str | None, name: str, readable: bool) -> None:
    assert web_client.WebDatapoint("dp", wkn, name).readable is readable


async def test_discover_reads_in_chunks(
    controller: FakeController, client: XCenterWebClient
) -> None:
    controller.configs = {97: [_config(f"dp-{i}", None, f"P {i}") for i in range(90)]}
    await XCenterWeb(client).async_discover()
    assert [len(ids) for ids in _read_ids(controller)] == [40, 40, 10]


async def test_discover_survives_a_type_that_cannot_be_listed(
    controller: FakeController, client: XCenterWebClient
) -> None:
    del controller.configs[95]
    devices = await XCenterWeb(client).async_discover()
    assert [len(device.datapoints) for device in devices] == [4, 4, 0, 0]


async def test_discover_reports_a_wrong_password(controller: FakeController) -> None:
    client = XCenterWebClient(controller, HOST, "wrong")  # type: ignore[arg-type]
    with pytest.raises(WebAuthError):
        await XCenterWeb(client).async_discover()


def test_find_ignores_the_firmware_family() -> None:
    rubin = web_client.WebDatapoint("a", "Rubin_CurrentCOP", "Aktueller COP")
    starts = web_client.WebDatapoint("b", None, "Anzahl der Verdichterstarts")
    device = web_client.DiscoveredDevice("id", 40, 97, "", (rubin, starts))
    assert device.find("CurrentCOP") is rubin
    assert device.find("Rubin_CurrentCOP") is rubin
    assert device.find("Anzahl der Verdichterstarts") is starts
    assert device.find("EcoODU_CurrentCOP") is None
    assert device.find("") is None


# -- values looked up by name ------------------------------------------------

FRESH_WATER_ID = "id-1"
# Names and values as an x-change dynamic pro sent them on 22 Dec 2026.
EXTRA_LISTING: dict[int, list[tuple[str | None, str, Any]]] = {
    0: [("DH_SmartGridState", "SmartGrid State", 2), ("DH_SGReady1", "EVU", False)],
    95: [
        ("BufferSystem_HeaterRequestedElectricalPower", "aktuelle elektr. Leistung", 0),
        (
            "BufferSystem_HeaterRequestedElectricalPowerPV",
            "Aktuelle elektr. Leistung PV",
            0,
        ),
    ],
    97: [
        ("Rubin_IsDefrostingState", "Abtauen", False),
        ("Rubin_StateSinceUtc", "Status seit", "2026-12-22T19:39:38.2970232Z"),
        ("Rubin_RequestedPowerHeating", "Leistungsanforderung Heizen", 2.9),
        (None, "B12 - Heißgastemperatur", 61.600002),
        (None, "P11 - Niederdruck", 7.17),
        (None, "Anzahl der Verdichterstarts", 2689),
        (None, "Verddichterstarts in den letzten 24h", 8),
        ("Rubin_CompressorBlockLowTemperaturePrimary", "geringe EQ (Heizen)", False),
        ("Rubin_CompressorBlockLowTemperaturePrimaryCooling", "geringe EQ", True),
        (None, "Blockierung nach Abtauung", False),
    ],
    104: [
        (None, "Wärmemenge", 7745),
        (None, "Isttemperatur Warmwassertemperatur", -3276.7),
        (None, "Status Zirkulationspumpe", 0),
    ],
}


@pytest.fixture
def rubin(controller: FakeController, monkeypatch: pytest.MonkeyPatch):
    """Make the controller list and serve the datapoints above."""
    monkeypatch.setattr(
        "tests.test_web_client.DEVICES",
        [
            *DEVICES,
            {"DeviceId": FRESH_WATER_ID, "Address": 1, "DeviceType": 104},
        ],
    )
    ids = {0: [NULL_DEVICE_ID], 95: [CIRCUIT_ID, "id-51"], 97: [HEAT_PUMP_ID]}
    ids[104] = [FRESH_WATER_ID]
    controller.configs = {}
    controller.values.pop((HEAT_PUMP_ID, DP_COMPRESSOR_BLOCK_STATE))
    for kind, listing in EXTRA_LISTING.items():
        controller.configs[kind] = [
            _config(f"dp-{name}".lower(), wkn, name) for wkn, name, _ in listing
        ]
        for _, name, value in listing:
            for device_id in ids[kind]:
                controller.values[(device_id, f"dp-{name}".lower())] = value
    return controller


def _set(controller: FakeController, name: str, value: Any) -> None:
    controller.values[(HEAT_PUMP_ID, f"dp-{name}".lower())] = value


async def test_extra_values_are_found_by_name(
    rubin: FakeController, client: XCenterWebClient
) -> None:
    extra = (await XCenterWeb(client).async_update()).extra
    assert extra["defrosting"] is False
    assert extra["state_since"].isoformat() == "2026-12-22T19:39:38.297023+00:00"
    assert extra["requested_power_heating"] == 2.9
    assert extra["hot_gas_temperature"] == pytest.approx(61.6)
    assert extra["low_pressure"] == 7.17
    assert extra["compressor_starts"] == 2689
    assert extra["compressor_starts_24h"] == 8
    assert extra["smart_grid_state"] == 2
    assert extra["utility_lock"] is False
    assert extra["storage_heating_heater_power"] == 0
    assert extra["storage_hot_water_heater_pv_power"] == 0
    assert extra["fresh_water_heat"] == 7745
    assert extra["fresh_water_temperature"] is None  # an unfitted sensor
    assert extra["fresh_water_circulation_pump"] is False


async def test_values_not_listed_are_absent(
    rubin: FakeController, client: XCenterWebClient
) -> None:
    extra = (await XCenterWeb(client).async_update()).extra
    assert "suction_temperature" not in extra
    assert "s0_power" not in extra


async def test_block_reason_from_flags(
    rubin: FakeController, client: XCenterWebClient
) -> None:
    web = XCenterWeb(client)
    # The flag for cooling is set, which says nothing in winter.
    assert (await web.async_update()).compressor_block_state is (
        CompressorBlockState.NONE
    )
    _set(rubin, "Blockierung nach Abtauung", True)
    assert (await web.async_update()).compressor_block_state is (
        CompressorBlockState.AFTER_DEFROST
    )
    _set(rubin, "geringe EQ (Heizen)", True)
    assert (await web.async_update()).compressor_block_state is (
        CompressorBlockState.SOURCE_LOW_HEATING
    )


async def test_block_reason_unknown_without_any_flag_value(
    rubin: FakeController, client: XCenterWebClient
) -> None:
    _set(rubin, "Blockierung nach Abtauung", "Lesen nicht erlaubt")
    _set(rubin, "geringe EQ (Heizen)", None)
    reading = await XCenterWeb(client).async_update()
    assert reading.compressor_block_state is None


async def test_the_block_state_a_controller_sends_itself_wins(
    rubin: FakeController, client: XCenterWebClient
) -> None:
    rubin.values[(HEAT_PUMP_ID, DP_COMPRESSOR_BLOCK_STATE)] = 9
    _set(rubin, "Blockierung nach Abtauung", True)
    reading = await XCenterWeb(client).async_update()
    assert reading.compressor_block_state is CompressorBlockState.LOW_FLOW


async def test_failed_listing_costs_only_the_extra_values(
    rubin: FakeController, client: XCenterWebClient
) -> None:
    configs, rubin.configs = rubin.configs, {}
    web = XCenterWeb(client)
    reading = await web.async_update()
    assert reading.extra == {}
    assert reading.electrical_power == 0.97
    rubin.configs = configs
    assert (await web.async_update()).extra["compressor_starts"] == 2689


async def test_listing_is_given_up_after_three_attempts(
    rubin: FakeController, client: XCenterWebClient
) -> None:
    rubin.configs = {}
    web = XCenterWeb(client)
    for _ in range(5):
        await web.async_update()
    asked = [path for _, path in rubin.paths if "GetConfigs" in path]
    assert len(asked) == 3


def test_extra_keys_and_block_reasons_are_valid() -> None:
    keys = [extra.key for extra in web_extras.WEB_EXTRAS]
    assert len(keys) == len(set(keys))
    assert all(reason in CompressorBlockState.__members__ for reason, _ in BLOCK_FLAGS)


@pytest.mark.parametrize("raw", ["0001-01-01T00:00:00", "soon", 5, None])
def test_no_timestamp(raw: Any) -> None:
    assert web_client._timestamp(raw) is None


async def test_extra_values_match_whatever_the_case_of_the_id(
    rubin: FakeController,
    client: XCenterWebClient,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A list with upper-case IDs still matches the values that come back."""
    listed = client.async_get_datapoints

    async def upper(device_type: int) -> list[web_client.WebDatapoint]:
        return [
            replace(item, config_id=item.config_id.upper())
            for item in await listed(device_type)
        ]

    read = client.async_read_values

    async def lower(device_id: str, config_ids: Any) -> dict[str, Any]:
        return await read(device_id, [item.lower() for item in config_ids])

    monkeypatch.setattr(client, "async_get_datapoints", upper)
    monkeypatch.setattr(client, "async_read_values", lower)
    _set(rubin, "Blockierung nach Abtauung", True)
    reading = await XCenterWeb(client).async_update()
    assert reading.extra["compressor_starts"] == 2689
    assert reading.compressor_block_state is CompressorBlockState.AFTER_DEFROST


def test_nothing_is_found_by_display_name_alone() -> None:
    """Display names follow the language of the user, so none may be needed."""
    config_id = re.compile(r"[0-9a-f]{8}(-[0-9a-f]{4}){3}-[0-9a-f]{12}")
    names = [extra.names for extra in web_extras.WEB_EXTRAS]
    for candidates in [*names, *(names for _, names in BLOCK_FLAGS)]:
        assert config_id.fullmatch(candidates[0]) or re.fullmatch(
            r"[A-Za-z0-9_]+", candidates[0]
        ), candidates


# -- stored energy -----------------------------------------------------------


async def test_energy_starts_with_the_first_month_above_zero(
    client: XCenterWebClient,
) -> None:
    since = await XCenterWeb(client).async_energy_since(DP_ELECTRICAL_POWER)
    assert since == datetime(2026, 11, 1, tzinfo=UTC)


async def test_hourly_energy_is_read_in_parts_without_gap_or_overlap(
    controller: FakeController, client: XCenterWebClient
) -> None:
    start = datetime(2026, 10, 1, tzinfo=UTC)
    end = datetime(2026, 12, 22, 21, tzinfo=UTC)
    energy = await XCenterWeb(client).async_hourly_energy(
        DP_ELECTRICAL_POWER, start, end
    )
    hours = sorted(energy)
    assert hours[0] == datetime(2026, 11, 5, tzinfo=UTC)
    assert hours[-1] == end - timedelta(hours=1)  # the running hour is left out
    assert len(hours) == (end - hours[0]) / timedelta(hours=1)
    assert controller.paths.count(("POST", "Statistic/GetStatisticEx")) == 2


async def test_statistics_without_a_usable_value_are_left_out(
    controller: FakeController,
    client: XCenterWebClient,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    rows = [
        {"TimeStampUtc": "2026-12-22T01:00:00Z", "Sum": "NaN"},
        {"TimeStampUtc": "2026-12-22T02:00:00Z", "Sum": -1},
        {"TimeStampUtc": "soon", "Sum": 1},
        "junk",
        {"TimeStampUtc": "2026-12-22T03:00:00Z", "Sum": 1.25},
    ]
    monkeypatch.setattr(controller, "statistics", lambda _query: rows)
    day = datetime(2026, 12, 22, tzinfo=UTC)
    energy = await XCenterWeb(client).async_hourly_energy(
        DP_ELECTRICAL_POWER, day, day + timedelta(days=1)
    )
    assert energy == {day + timedelta(hours=3): 1.25}


# -- controls ------------------------------------------------------------------

CONTROL_VALUES = {
    "present": True,
    "whisper_mode": False,
    "fresh_water_setpoint": 45.0,
    "circulation_mode": 4,
    "circulation_minimum_temperature": 35.0,
    "heating_mode": 0,
    "offset_eco": -2.0,
    "offset_comfort": 2.0,
    "offset_normal": 0.0,
    "offset_custom": -5.0,
    "cooling_offset_eco": 2.0,
    "cooling_offset_normal": 0.0,
    "cooling_offset_comfort": -2.0,
    "cooling_offset_custom": 5.0,
    "fixed_heating_setpoint": 0.0,
    "fixed_cooling_setpoint": 20.0,
    "heating_enabled": True,
    "cooling_enabled": True,
    "hot_water_enabled": True,
    "heating_fault_setpoint": 27.0,
    "hot_water_fault_setpoint": 35.0,
    "heating_generator_comfort": False,
    "hot_water_generator_comfort": False,
    "heating_generator_on_fault": True,
    "hot_water_generator_on_fault": True,
    "heating_generator_pv": True,
    "hot_water_generator_pv": True,
    "heating_generator_pv_setpoint": 60.0,
    "hot_water_generator_pv_setpoint": 60.0,
    "pv_modulation": True,
    "pv_turn_on_power": 2500.0,
    "circulation_hysteresis": 3.0,
    "tapping_support": 1,
    "storage_layering": 1,
    "alarm_reset": False,
    "warning_reset": False,
}
CONTROLS = {control.key: control for control in WEB_CONTROLS}
MODULE_IDS = {
    "controller": NULL_DEVICE_ID,
    "heat_pump": HEAT_PUMP_ID,
    "storage_heating": CIRCUIT_ID,
    "storage_hot_water": "id-51",
    "fresh_water": FRESH_WATER_ID,
}
MODULE_TYPES = {
    "controller": 0,
    "heat_pump": 97,
    "storage_heating": 95,
    "storage_hot_water": 95,
    "fresh_water": 104,
}


@pytest.fixture
def controllable(rubin: FakeController, monkeypatch: pytest.MonkeyPatch):
    """Make the controller list and serve every control."""
    monkeypatch.setattr(web_client, "_CONFIRM_DELAYS", (0, 0, 0))
    for key, control in CONTROLS.items():
        level = 20 if key == "whisper_mode" else 10
        rubin.configs[MODULE_TYPES[control.module]].append(
            _config(control.config_id, None, key, UserLevelWrite=level)
        )
        rubin.values[(MODULE_IDS[control.module], control.config_id)] = CONTROL_VALUES[
            key
        ]
        rubin.types[control.config_id] = (
            "BMS.Shared.DatapointCore.DatapointValue`1"
            f"[[{control.kind.value}, mscorlib]], BMS.Shared"
        )
    return rubin


@pytest.fixture
def writer(controllable: FakeController) -> XCenterWeb:
    return XCenterWeb(
        XCenterWebClient(controllable, HOST, PASSWORD, allow_writes=True)  # type: ignore[arg-type]
    )


def _writes(controller: FakeController) -> list[Any]:
    return [
        payload["DatapointValues"]
        for _, path, payload, _ in controller.calls
        if "WriteValues" in path
    ]


async def test_nothing_is_written_or_offered_unless_allowed(
    controllable: FakeController, client: XCenterWebClient
) -> None:
    web = XCenterWeb(client)
    assert (await web.async_update()).controls == {}
    with pytest.raises(WebError):
        await web.async_write_control("whisper_mode", True)
    with pytest.raises(ReadOnlyViolation):
        await client.async_write_control(HEAT_PUMP_ID, CONTROLS["whisper_mode"], True)
    with pytest.raises(ReadOnlyViolation):
        await client._request("POST", "Datapoint/WriteValues", {})
    assert _writes(controllable) == []
    assert not any("GetUserLevel" in path for _, path, *_ in controllable.calls)


async def test_only_listed_controls_can_be_written(
    controllable: FakeController,
) -> None:
    client = XCenterWebClient(controllable, HOST, PASSWORD, allow_writes=True)  # type: ignore[arg-type]
    restart = replace(CONTROLS["whisper_mode"], key="restart", config_id="dp-restart")
    with pytest.raises(ReadOnlyViolation):
        await client.async_write_control(NULL_DEVICE_ID, restart, True)
    for method, path in (("POST", "System/Restart"), ("POST", "Scene/RemoveScene")):
        with pytest.raises(ReadOnlyViolation):
            await client._request(method, path)
    assert controllable.calls == []


async def test_reading_offers_what_the_login_may_change(
    controllable: FakeController, writer: XCenterWeb
) -> None:
    assert (await writer.async_update()).controls == CONTROL_VALUES


@pytest.mark.parametrize(("level", "missing"), [(10, {"whisper_mode"}), (None, None)])
async def test_controls_above_the_access_level_are_left_out(
    controllable: FakeController,
    writer: XCenterWeb,
    level: int | None,
    missing: set[str] | None,
) -> None:
    controllable.user_level = level
    controls = (await writer.async_update()).controls
    expected = set() if missing is None else set(CONTROLS) - missing
    assert set(controls) == expected


@pytest.mark.parametrize(
    ("key", "value", "sent"),
    [
        ("present", False, False),
        ("whisper_mode", True, True),
        ("fresh_water_setpoint", 48.2, 48.0),
        ("circulation_mode", 1, 1),
        ("circulation_minimum_temperature", 40, 40.0),
        ("heating_mode", 2, 2),
        ("offset_eco", -3.5, -3.5),
        ("offset_comfort", 0, 0.0),
        ("cooling_offset_custom", 1, 1.0),
        ("hot_water_enabled", False, False),
        ("hot_water_generator_pv", False, False),
        ("heating_generator_pv", False, False),
        ("heating_generator_pv_setpoint", 45, 45.0),
        ("pv_turn_on_power", 1840, 1800.0),
        ("tapping_support", 0, 0),
    ],
)
async def test_each_control_is_written_with_its_type(
    controllable: FakeController,
    writer: XCenterWeb,
    key: str,
    value: Any,
    sent: Any,
) -> None:
    await writer.async_update()
    await writer.async_write_control(key, value)
    control = CONTROLS[key]
    assert _writes(controllable) == [
        [
            {
                "$type": controllable.types[control.config_id],
                "DatapointConfigId": control.config_id,
                "DeviceId": MODULE_IDS[control.module],
                "Value": sent,
            }
        ]
    ]
    assert type(_writes(controllable)[0][0]["Value"]) is type(sent)
    assert (await writer.async_update()).controls == {**CONTROL_VALUES, key: sent}


@pytest.mark.parametrize(
    ("key", "value"),
    [
        ("present", 1),
        ("fresh_water_setpoint", 60.5),
        ("fresh_water_setpoint", 29),
        ("fresh_water_setpoint", float("nan")),
        ("fresh_water_setpoint", True),
        ("circulation_mode", 2),
        ("heating_mode", 3),
        ("offset_eco", -11),
        ("fixed_heating_setpoint", 0),
        ("fixed_heating_setpoint", 56),
        ("fixed_cooling_setpoint", 14),
        ("heating_generator_pv_setpoint", 61),
        ("pv_turn_on_power", 0),
        ("circulation_hysteresis", 0),
        ("tapping_support", 2),
    ],
)
async def test_values_outside_the_limits_are_never_sent(
    controllable: FakeController, writer: XCenterWeb, key: str, value: Any
) -> None:
    await writer.async_update()
    with pytest.raises(ValueError, match=key):
        await writer.async_write_control(key, value)
    assert _writes(controllable) == []


async def test_fixed_mode_needs_a_setpoint(
    controllable: FakeController, writer: XCenterWeb
) -> None:
    fixed = (CIRCUIT_ID, web_client.DP_FIXED_SETPOINT_HEATING)
    controllable.values[fixed] = 0
    await writer.async_update()
    with pytest.raises(WebControlError):
        await writer.async_write_control("heating_mode", 1)
    assert _writes(controllable) == []
    controllable.values[fixed] = 32
    await writer.async_write_control("heating_mode", 1)
    assert len(_writes(controllable)) == 1


async def test_a_refused_write_is_an_error(
    controllable: FakeController, writer: XCenterWeb
) -> None:
    await writer.async_update()
    controllable.write_error = "Schreiben nicht erlaubt"
    with pytest.raises(WebError, match="Schreiben nicht erlaubt"):
        await writer.async_write_control("whisper_mode", True)


async def test_a_write_that_does_not_stick_is_an_error(
    controllable: FakeController, writer: XCenterWeb
) -> None:
    await writer.async_update()
    controllable.ignores_writes = True
    with pytest.raises(WebError, match="still reports False"):
        await writer.async_write_control("whisper_mode", True)
    assert len(_writes(controllable)) == 1  # sent once, not over and over


@pytest.mark.parametrize("change", ["type", "missing"])
async def test_a_datapoint_that_is_not_what_was_expected_is_not_written(
    controllable: FakeController, writer: XCenterWeb, change: str
) -> None:
    await writer.async_update()
    control = CONTROLS["whisper_mode"]
    if change == "type":
        other = CONTROLS["circulation_mode"].config_id
        controllable.types[control.config_id] = controllable.types[other]
    else:
        del controllable.values[(HEAT_PUMP_ID, control.config_id)]
    with pytest.raises(WebError):
        await writer.async_write_control("whisper_mode", True)
    assert _writes(controllable) == []


async def test_a_write_survives_an_expired_session(
    controllable: FakeController, writer: XCenterWeb
) -> None:
    await writer.async_update()
    controllable.expire_sessions()
    await writer.async_write_control("whisper_mode", True)
    assert controllable.values[(HEAT_PUMP_ID, CONTROLS["whisper_mode"].config_id)]


async def test_a_failed_access_level_is_asked_for_again(
    controllable: FakeController, writer: XCenterWeb
) -> None:
    controllable.level_failures = 1
    assert (await writer.async_update()).controls == {}
    assert (await writer.async_update()).controls == CONTROL_VALUES


async def test_without_an_access_level_only_the_controls_are_missing(
    controllable: FakeController, writer: XCenterWeb
) -> None:
    controllable.level_failures = 99
    for _ in range(3):
        reading = await writer.async_update()
    assert reading.controls == {}
    assert reading.extra


@pytest.mark.parametrize("clears_itself", [True, False])
async def test_a_reset_is_never_left_on(
    controllable: FakeController, writer: XCenterWeb, *, clears_itself: bool
) -> None:
    await writer.async_update()
    if clears_itself:
        controllable.self_clearing.add(CONTROLS["alarm_reset"].config_id)
    await writer.async_write_control("alarm_reset", True)
    sent = [values[0]["Value"] for values in _writes(controllable)]
    assert sent == ([True] if clears_itself else [True, False])
    assert (await writer.async_update()).controls["alarm_reset"] is False


@pytest.fixture
def clock(monkeypatch: pytest.MonkeyPatch) -> list[float]:
    """Let a test set the time the reading intervals go by."""
    now = [1000.0]
    monkeypatch.setattr(web_client.time, "monotonic", lambda: now[0])
    return now


def _spaced(controller: FakeController) -> XCenterWeb:
    return XCenterWeb(
        XCenterWebClient(controller, HOST, PASSWORD, allow_writes=True),  # type: ignore[arg-type]
        extra_interval=300,
        station_interval=600,
    )


def _devices_read(controller: FakeController) -> list[str]:
    """Return which device each read since the last call was for."""
    read = [
        payload["DatapointValues"][0]["DeviceId"]
        for _, path, payload, _ in controller.calls
        if "ReadValues" in path
    ]
    controller.calls.clear()
    return read


BASE_READS = [CIRCUIT_ID, HEAT_PUMP_ID, NULL_DEVICE_ID]


async def test_extra_values_are_read_seldom_and_one_device_at_a_time(
    controllable: FakeController, clock: list[float]
) -> None:
    web = _spaced(controllable)
    first = await web.async_update()
    assert FRESH_WATER_ID in _devices_read(controllable)
    extras: list[tuple[float, str]] = []
    for _ in range(40):  # 20 minutes
        clock[0] += 30
        reading = await web.async_update()
        read = _devices_read(controllable)
        assert read[:3] == BASE_READS
        assert len(set(read[3:])) <= 1
        extras += [(clock[0], device_id) for device_id in dict.fromkeys(read[3:])]
        assert (reading.extra, reading.controls) == (first.extra, first.controls)
    station = [at for at, device_id in extras if device_id == FRESH_WATER_ID]
    pump = [at for at, device_id in extras if device_id == HEAT_PUMP_ID]
    assert len(station) == 1 + (station[-1] - station[0] >= 600)
    assert 3 <= len(pump) <= 4
    assert all(b - a >= 300 for a, b in zip(pump, pump[1:], strict=False))


@pytest.mark.parametrize("answer", ["NaN", None])
async def test_a_failed_reading_keeps_the_last_value_for_a_while(
    controllable: FakeController, clock: list[float], answer: str | None
) -> None:
    web = _spaced(controllable)
    await web.async_update()
    config_id = CONTROLS["fresh_water_setpoint"].config_id
    controllable.values[(FRESH_WATER_ID, config_id)] = answer
    before = CONTROL_VALUES["fresh_water_setpoint"]
    for minutes, expected in ((11, before), (11, before), (11, None)):
        clock[0] += minutes * 60
        for _ in range(5):  # one device each
            reading = await web.async_update()
        assert reading.controls["fresh_water_setpoint"] == expected


async def test_a_written_value_shows_without_waiting_for_the_next_reading(
    controllable: FakeController, clock: list[float]
) -> None:
    web = _spaced(controllable)
    await web.async_update()
    await web.async_write_control("fresh_water_setpoint", 47)
    controllable.calls.clear()
    clock[0] += 1
    assert (await web.async_update()).controls["fresh_water_setpoint"] == 47
    assert _devices_read(controllable) == BASE_READS


async def test_unused_values_are_offered_but_not_read(
    controllable: FakeController, writer: XCenterWeb
) -> None:
    writer.skip_extras = {"hot_gas_temperature"}
    writer.skip_controls = {"heating_mode", "alarm_reset"}
    reading = await writer.async_update()
    assert reading.extra["hot_gas_temperature"] is None
    assert reading.extra["low_pressure"] == 7.17
    assert reading.controls["heating_mode"] is None
    read = {
        item["DatapointConfigId"]
        for _, path, payload, _ in controllable.calls
        if "ReadValues" in path
        for item in payload["DatapointValues"]
    }
    assert CONTROLS["alarm_reset"].config_id not in read
    assert "dp-b12 - heißgastemperatur" not in read


async def test_the_fresh_water_station_can_be_left_alone(
    controllable: FakeController,
) -> None:
    web = XCenterWeb(
        XCenterWebClient(controllable, HOST, PASSWORD, allow_writes=True),  # type: ignore[arg-type]
        read_station=False,
    )
    for _ in range(3):
        reading = await web.async_update()
    station = {key for key, item in CONTROLS.items() if item.module == "fresh_water"}
    assert set(reading.controls) == set(CONTROLS) - station
    assert not any(key.startswith("fresh_water") for key in reading.extra)
    assert reading.extra["compressor_starts"] == 2689
    with pytest.raises(WebError):
        await web.async_write_control("fresh_water_setpoint", 47)
    listed = {device.device_id: device for device in await web.async_discover()}
    assert listed[FRESH_WATER_ID].datapoints
    assert not listed[FRESH_WATER_ID].values
    assert FRESH_WATER_ID not in _devices_read(controllable)


def test_control_keys_are_unique_and_numbers_have_limits() -> None:
    assert len(CONTROLS) == len(WEB_CONTROLS)
    for control in WEB_CONTROLS:
        if control.kind is ControlKind.NUMBER:
            assert control.minimum < control.maximum
            assert control.step > 0
