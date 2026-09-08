"""Decoding the storage system modules against the captured controller."""

from __future__ import annotations

import pytest
from modbus_connection.mock import MockModbusUnit

from kermi_xcenter_modbus.devices.heating_circuit import HeatingCircuit
from kermi_xcenter_modbus.devices.storage import (
    HotWater,
    Sensors,
    StorageHours,
    StorageTemperatures,
)
from kermi_xcenter_modbus.enums import (
    EnergyMode,
    HeatingCircuitStatus,
    OperatingMode,
    OperatingType,
    SeasonSelection,
)


async def test_heating_store(storage_heating_unit: MockModbusUnit) -> None:
    component = StorageTemperatures(storage_heating_unit)
    await component.async_update()

    assert component.heating_temperature == pytest.approx(36.0)
    assert component.heating_setpoint == pytest.approx(25.8)


async def test_hot_water(storage_hot_water_unit: MockModbusUnit) -> None:
    component = HotWater(storage_hot_water_unit)
    await component.async_update()

    assert component.temperature_actual == pytest.approx(44.2)
    assert component.setpoint == pytest.approx(48.0)
    assert component.constant_setpoint == pytest.approx(48.0)
    assert component.boost_active is False
    assert component.boost_setpoint == pytest.approx(50.0)


async def test_documented_defaults_decode_exactly(
    storage_heating_unit: MockModbusUnit,
) -> None:
    """The thresholds sit at their documented defaults, which pins the scaling.

    18/16/22/20 °C are the manufacturer's defaults for these four registers,
    and the raw words are exactly ten times each. Reading them unscaled would
    give 180 °C.
    """
    component = HeatingCircuit(storage_heating_unit)
    await component.async_update()

    assert component.summer_threshold == pytest.approx(18.0)
    assert component.winter_threshold == pytest.approx(16.0)
    assert component.cooling_on_threshold == pytest.approx(22.0)
    assert component.cooling_off_threshold == pytest.approx(20.0)


async def test_heating_circuit_enums(storage_heating_unit: MockModbusUnit) -> None:
    component = HeatingCircuit(storage_heating_unit)
    await component.async_update()

    assert component.status is HeatingCircuitStatus.HEATING
    assert component.operating_mode is OperatingMode.HEATING
    assert component.operating_type is OperatingType.AUTO
    assert component.energy_mode is EnergyMode.NORMAL
    assert component.season_selection is SeasonSelection.HEATING


async def test_unfitted_sensor_decodes_to_none(
    storage_heating_unit: MockModbusUnit,
) -> None:
    """T2 and T4 are not fitted and report the -9999 sentinel."""
    component = Sensors(storage_heating_unit)
    await component.async_update()

    assert component.t1 == pytest.approx(36.0)
    assert component.t2 is None
    assert component.t3 == pytest.approx(46.0)
    assert component.t4 is None
    assert component.outdoor_temperature == pytest.approx(21.5)


async def test_outdoor_temperature_agrees_with_the_heat_pump(
    storage_heating_unit: MockModbusUnit,
    heat_pump_unit: MockModbusUnit,
) -> None:
    """Two modules, two register maps, one physical sensor."""
    from kermi_xcenter_modbus.devices.heat_pump import EnergySource

    sensors = Sensors(storage_heating_unit)
    energy_source = EnergySource(heat_pump_unit)
    await sensors.async_update()
    await energy_source.async_update()

    assert sensors.outdoor_temperature == energy_source.outdoor_temperature


async def test_run_time_counters(storage_heating_unit: MockModbusUnit) -> None:
    component = StorageHours(storage_heating_unit)
    await component.async_update()

    assert component.circuit_pump == pytest.approx(2333.9)
    assert component.external_heat_generator == pytest.approx(30.1)


async def test_curve_offset_is_signed(storage_heating_unit: MockModbusUnit) -> None:
    """The parallel shift is documented -5..+5 and must decode negatives."""
    storage_heating_unit.holding[156] = 0x10000 - 25  # -25 raw

    component = HeatingCircuit(storage_heating_unit)
    await component.async_update()

    assert component.curve_offset == pytest.approx(-2.5)


async def test_write_rejects_a_value_outside_the_documented_range(
    storage_hot_water_unit: MockModbusUnit,
) -> None:
    """Constant hot water setpoint is documented 0-85 °C."""
    component = HotWater(storage_hot_water_unit)
    await component.async_update()

    with pytest.raises(ValueError, match="above the documented maximum"):
        await component.write("constant_setpoint", 90)

    # unchanged on the device
    assert storage_hot_water_unit.holding[102] == 480


async def test_write_accepts_a_value_inside_the_range(
    storage_hot_water_unit: MockModbusUnit,
) -> None:
    component = HotWater(storage_hot_water_unit)
    await component.async_update()

    await component.write("constant_setpoint", 52)

    assert storage_hot_water_unit.holding[102] == 520


async def test_boost_writes_a_boolean(storage_hot_water_unit: MockModbusUnit) -> None:
    component = HotWater(storage_hot_water_unit)
    await component.async_update()

    await component.write("boost_active", True)

    assert storage_hot_water_unit.holding[103] == 1


async def test_reads_never_cross_a_documented_block(
    storage_heating_unit: MockModbusUnit,
) -> None:
    """No block read may reach into registers the controller does not serve."""
    served = set(range(1, 3)) | set(range(50, 52))
    component = StorageTemperatures(storage_heating_unit)
    await component.async_update()

    for event in storage_heating_unit.read_events:
        touched = set(range(event.address, event.address + event.count))
        assert touched <= served, f"read {event} strays outside the documented block"
