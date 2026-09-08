"""Decoding the heat pump module against the captured controller."""

from __future__ import annotations

import pytest
from modbus_connection.mock import MockModbusUnit

from kermi_xcenter_modbus.devices.heat_pump import (
    ChargingCircuit,
    EnergySource,
    OperatingHours,
    PowerEfficiency,
    PvModulation,
    Status,
)
from kermi_xcenter_modbus.enums import HeatPumpStatus


async def test_energy_source_temperatures(heat_pump_unit: MockModbusUnit) -> None:
    component = EnergySource(heat_pump_unit)
    await component.async_update()

    assert component.exit_temperature == pytest.approx(23.7)
    assert component.inlet_temperature == pytest.approx(21.5)
    assert component.outdoor_temperature == pytest.approx(21.5)


async def test_charging_circuit(heat_pump_unit: MockModbusUnit) -> None:
    component = ChargingCircuit(heat_pump_unit)
    await component.async_update()

    assert component.flow_temperature == pytest.approx(23.5)
    assert component.return_temperature == pytest.approx(22.6)
    assert component.flow_rate == pytest.approx(0.0)


async def test_energy_source_reads_one_block(heat_pump_unit: MockModbusUnit) -> None:
    """Registers 1-3 are contiguous, so one read covers the component."""
    component = EnergySource(heat_pump_unit)
    await component.async_update()

    assert len(heat_pump_unit.read_events) == 1


async def test_status_splits_its_two_registers(heat_pump_unit: MockModbusUnit) -> None:
    """200 and 250 sit 50 apart, and the gap must not be read."""
    component = Status(heat_pump_unit)
    await component.async_update()

    blocks = {(event.address, event.count) for event in heat_pump_unit.read_events}
    assert blocks == {(200, 1), (250, 1)}


async def test_status_decodes_to_enum(heat_pump_unit: MockModbusUnit) -> None:
    component = Status(heat_pump_unit)
    await component.async_update()

    assert component.state is HeatPumpStatus.STANDBY
    assert component.alarm is False


async def test_status_maps_every_documented_state(
    heat_pump_unit: MockModbusUnit,
) -> None:
    for value, expected in enumerate(HeatPumpStatus):
        heat_pump_unit.holding[200] = value
        component = Status(heat_pump_unit)
        await component.async_update()
        assert component.state is expected


async def test_power_block_is_idle(heat_pump_unit: MockModbusUnit) -> None:
    """The capture was taken in standby, so everything here reads zero."""
    component = PowerEfficiency(heat_pump_unit)
    await component.async_update()

    assert component.cop == pytest.approx(0.0)
    assert component.thermal_power == pytest.approx(0.0)
    assert component.electrical_power == pytest.approx(0.0)


async def test_power_scales_by_a_tenth(heat_pump_unit: MockModbusUnit) -> None:
    heat_pump_unit.holding[100] = 43  # COP 4.3
    heat_pump_unit.holding[104] = 55  # 5.5 kW thermal
    heat_pump_unit.holding[108] = 13  # 1.3 kW electrical

    component = PowerEfficiency(heat_pump_unit)
    await component.async_update()

    assert component.cop == pytest.approx(4.3)
    assert component.thermal_power == pytest.approx(5.5)
    assert component.electrical_power == pytest.approx(1.3)


async def test_operating_hours_scale_by_a_tenth(
    heat_pump_unit: MockModbusUnit,
) -> None:
    """The run time counters are tenths of an hour, not whole hours.

    Both manufacturer sources say otherwise, so this is pinned against what the
    controller's own web interface reported for the captured registers:

        register 150 = 50179  ->  "5018 h"     (fan)
        register 151 = 59748  ->  "5974.9 h"   (storage tank charging pump)
        register 152 = 49898  ->  "4989.8 h"   (compressor)
    """
    component = OperatingHours(heat_pump_unit)
    await component.async_update()

    assert component.fan == pytest.approx(5017.9)
    assert component.storage_loading_pump == pytest.approx(5974.8)
    assert component.compressor == pytest.approx(4989.8)


async def test_operating_hours_are_unsigned(heat_pump_unit: MockModbusUnit) -> None:
    """All three raw counters exceed 32767; read as signed they would go negative."""
    component = OperatingHours(heat_pump_unit)
    await component.async_update()

    assert all(
        value > 0
        for value in (
            component.fan,
            component.storage_loading_pump,
            component.compressor,
        )
    )


async def test_pv_setpoints_scale_by_a_tenth(heat_pump_unit: MockModbusUnit) -> None:
    """Raw 400/550 are 40.0 °C and 55.0 °C, not 400 °C and 550 °C."""
    component = PvModulation(heat_pump_unit)
    await component.async_update()

    assert component.active is False
    assert component.heating_setpoint == pytest.approx(40.0)
    assert component.hot_water_setpoint == pytest.approx(55.0)


async def test_pv_power_is_whole_watts(heat_pump_unit: MockModbusUnit) -> None:
    """Watts are whole numbers here, while the setpoints beside them are tenths."""
    heat_pump_unit.holding[301] = 3500

    component = PvModulation(heat_pump_unit)
    await component.async_update()

    assert component.power == 3500
    assert component.heating_setpoint == pytest.approx(40.0)


async def test_pv_setpoint_is_writable(heat_pump_unit: MockModbusUnit) -> None:
    component = PvModulation(heat_pump_unit)
    await component.async_update()

    await component.write("hot_water_setpoint", 52.5)

    assert heat_pump_unit.holding[303] == 525
