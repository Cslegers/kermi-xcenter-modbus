"""Tests for the read-only web client, against a fake aiohttp session.

No password used here is real; "pw-test" exists only in this file.
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from typing import Any

import pytest

from kermi_xcenter_modbus import web_client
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
    WebError,
    XCenterWeb,
    XCenterWebClient,
)

PASSWORD = "pw-test"
HOST = "192.0.2.21"
HEAT_PUMP_ID = "id-40"
CIRCUIT_ID = "id-50"

DEVICES = [
    {"DeviceId": NULL_DEVICE_ID, "Address": None, "Name": "x-center"},
    {"DeviceId": HEAT_PUMP_ID, "Address": 40, "Name": "x-change dynamic pro"},
    {"DeviceId": CIRCUIT_ID, "Address": "50", "Name": "Speichersystemmodul"},
    {"DeviceId": "id-51", "Address": 51, "Name": "Speichersystemmodul"},
]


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
        self.sessions_issued = 0
        self.valid_cookies: set[str] = set()
        self.calls: list[tuple[str, str, Any, dict[str, str]]] = []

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
                        }
                    )
            return FakeResponse({"StatusCode": 0, "ResponseData": out})
        return FakeResponse({"StatusCode": 404, "DisplayText": "unknown"}, status=404)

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
async def test_refuses_every_request_but_the_three_reads(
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


def test_client_has_no_write_method() -> None:
    names = {name.lower() for name in dir(XCenterWebClient) + dir(XCenterWeb)}
    assert not {name for name in names if "write" in name or "update_firmware" in name}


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
        ("POST", "Datapoint/ReadValues"),
    }
    # Devices are resolved once, then three reads per update.
    assert controller.paths.count(("GET", "Device/GetAllDevices")) == 1
    assert controller.paths.count(("POST", "Datapoint/ReadValues")) == 6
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
