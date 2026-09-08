"""Assembling an installation and polling it."""

from __future__ import annotations

import pytest
from modbus_connection import ModbusConnectionError, ModbusProtocolError
from modbus_connection.mock import MockModbusConnection, MockModbusUnit

from kermi_xcenter_modbus import DEFAULT_UNIT_IDS, KermiXCenter
from kermi_xcenter_modbus.probe import async_module_present


def test_default_unit_ids_match_the_documentation() -> None:
    assert DEFAULT_UNIT_IDS == {
        "pv_feed": 2,
        "universal_module": 30,
        "heat_pump": 40,
        "storage_heating": 50,
        "storage_hot_water": 51,
    }


async def test_absent_module_is_detected_despite_the_malformed_reply(
    connection: MockModbusConnection,
) -> None:
    """The controller answers with a truncated frame, not a Modbus exception."""
    assert await async_module_present(connection.for_unit(40), 3) is True
    assert await async_module_present(connection.for_unit(30), 150) is False


async def test_probe_propagates_a_link_failure(
    heat_pump_unit: MockModbusUnit,
) -> None:
    """A dead link says nothing about whether a module exists."""
    heat_pump_unit.fail_read(3, ModbusConnectionError("link down"))

    with pytest.raises(ModbusConnectionError):
        await async_module_present(heat_pump_unit, 3)


async def test_setup_finds_the_fitted_modules(xcenter: KermiXCenter) -> None:
    modules = await xcenter.async_setup()

    assert set(modules) == {
        "pv_feed",
        "heat_pump",
        "storage_heating",
        "storage_hot_water",
    }
    assert xcenter.universal_module is None
    assert xcenter.heat_pump is not None
    assert xcenter.pv_feed is not None


async def test_update_reads_every_fitted_module(xcenter: KermiXCenter) -> None:
    report = await xcenter.async_update()

    assert report.ok, report.failed
    assert xcenter.heat_pump is not None
    assert xcenter.heat_pump.energy_source.outdoor_temperature == pytest.approx(21.5)
    assert xcenter.storage_hot_water is not None
    assert xcenter.storage_hot_water.hot_water.temperature_actual == pytest.approx(44.2)


async def test_update_never_touches_an_absent_module(
    xcenter: KermiXCenter, connection: MockModbusConnection
) -> None:
    universal = connection.for_unit(30)
    await xcenter.async_update()

    # Only the single probe read, never a component poll.
    assert len(universal.read_events) == 1


async def test_one_failing_subsystem_does_not_sink_the_poll(
    xcenter: KermiXCenter, heat_pump_unit: MockModbusUnit
) -> None:
    await xcenter.async_setup()
    heat_pump_unit.fail_read(100, ModbusProtocolError("truncated"))

    report = await xcenter.async_update()

    assert "heat_pump.power" in report.failed
    assert "heat_pump.energy_source" in report.updated
    assert not report.ok


async def test_connection_failure_aborts_the_poll(
    xcenter: KermiXCenter, heat_pump_unit: MockModbusUnit
) -> None:
    await xcenter.async_setup()
    heat_pump_unit.fail_requests(ModbusConnectionError("link down"))

    with pytest.raises(ModbusConnectionError):
        await xcenter.async_update()


async def test_installation_without_the_feed_in_module(
    connection: MockModbusConnection,
) -> None:
    """Most installations do not have address 2 enabled."""
    connection.for_unit(2).fail_read(1, ModbusProtocolError("truncated"))
    units = {uid: connection.for_unit(uid) for uid in DEFAULT_UNIT_IDS.values()}

    xcenter = KermiXCenter(units)
    modules = await xcenter.async_setup()

    assert "pv_feed" not in modules
    assert xcenter.pv_feed is None
    assert xcenter.heat_pump is not None


async def test_custom_unit_ids(connection: MockModbusConnection) -> None:
    """An installer may have moved a module off its shipped address."""
    unit = connection.for_unit(41)
    for address, value in ((1, 237), (2, 215), (3, 215)):
        unit.holding[address] = value

    xcenter = KermiXCenter(
        {41: unit},
        unit_ids={"heat_pump": 41},
    )
    modules = await xcenter.async_setup()

    assert modules == ("heat_pump",)


async def test_read_raw_returns_undecoded_words(xcenter: KermiXCenter) -> None:
    raw = await xcenter.async_read_raw()

    energy_source = raw["heat_pump.energy_source:holding"]
    assert energy_source[3] == 215  # raw, not 21.5
