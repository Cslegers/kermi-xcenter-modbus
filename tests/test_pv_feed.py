"""The photovoltaic surplus feed-in register.

Undocumented by the manufacturer and enabled per installation, so these tests
pin the behaviour that was actually observed rather than anything published.
"""

from __future__ import annotations

import pytest
from modbus_connection.mock import MockModbusUnit

from kermi_xcenter_modbus import datapoint_metadata
from kermi_xcenter_modbus.devices.pv_feed import UNIT_ID, PvFeed


def test_lives_at_device_address_two() -> None:
    assert UNIT_ID == 2


def test_serves_exactly_one_register() -> None:
    """The controller refuses address 0 and anything from 2 up."""
    assert PvFeed.register_ranges == ((1, 1),)


async def test_reads_the_current_surplus(pv_feed_unit: MockModbusUnit) -> None:
    component = PvFeed(pv_feed_unit)
    await component.async_update()

    assert component.surplus_power == pytest.approx(0.0)


async def test_writes_surplus_as_whole_watts(pv_feed_unit: MockModbusUnit) -> None:
    """3500 means 3500 W: the register is whole watts, not tenths."""
    component = PvFeed(pv_feed_unit)
    await component.async_update()

    await component.async_set_surplus(3500)

    assert pv_feed_unit.holding[1] == 3500

    await component.async_update()
    assert component.surplus_power == 3500


async def test_rejects_a_negative_surplus(pv_feed_unit: MockModbusUnit) -> None:
    component = PvFeed(pv_feed_unit)
    await component.async_update()

    with pytest.raises(ValueError, match="below the documented minimum"):
        await component.async_set_surplus(-1)


async def test_accepts_a_surplus_a_tenths_scale_would_have_rejected(
    pv_feed_unit: MockModbusUnit,
) -> None:
    """A 10 kW surplus fits: whole watts reach 65535, tenths would stop at 6553.5."""
    component = PvFeed(pv_feed_unit)
    await component.async_update()

    await component.async_set_surplus(10_000)

    assert pv_feed_unit.holding[1] == 10_000


async def test_rejects_a_surplus_beyond_the_register(
    pv_feed_unit: MockModbusUnit,
) -> None:
    """An unsigned word tops out at 65535 W."""
    component = PvFeed(pv_feed_unit)
    await component.async_update()

    with pytest.raises(ValueError, match="above the documented maximum"):
        await component.async_set_surplus(70_000)


def test_is_flagged_as_undocumented() -> None:
    """Consumers should be able to tell this apart from published datapoints."""
    metadata = datapoint_metadata(PvFeed.__dict__["surplus_power"])

    assert metadata is not None
    assert metadata.documented is False
    assert metadata.writable is True


def test_every_other_datapoint_is_documented() -> None:
    """Only the feed-in register is undocumented; nothing else should claim it."""
    from kermi_xcenter_modbus.devices import heat_pump, heating_circuit, storage

    for module in (heat_pump, heating_circuit, storage):
        for name in dir(module):
            component = getattr(module, name)
            if not isinstance(component, type):
                continue
            for field_name in getattr(component, "declared_fields", ()):
                metadata = datapoint_metadata(component.__dict__.get(field_name))
                if metadata is not None:
                    assert metadata.documented, f"{name}.{field_name}"
