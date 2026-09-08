"""The datasheet carried alongside the register map.

These guard the property that makes the model usable as documentation: every
datapoint names itself the way the manufacturer names it, and every writable
one states the range it will accept.
"""

from __future__ import annotations

import pkgutil
from importlib import import_module

import pytest

from kermi_xcenter_modbus import (
    KermiComponent,
    datapoint_metadata,
    devices as devices_package,
)


def all_components() -> list[type[KermiComponent]]:
    """Every component class the library defines."""
    found: list[type[KermiComponent]] = []
    for info in pkgutil.iter_modules(devices_package.__path__):
        module = import_module(f"{devices_package.__name__}.{info.name}")
        for name in dir(module):
            obj = getattr(module, name)
            if (
                isinstance(obj, type)
                and issubclass(obj, KermiComponent)
                and obj is not KermiComponent
                and obj not in found
            ):
                found.append(obj)
    return found


def all_fields() -> list[tuple[type[KermiComponent], str]]:
    """Every (component, field name) pair."""
    return [
        (component, name)
        for component in all_components()
        for name in component.declared_fields
    ]


def test_there_are_components_to_check() -> None:
    assert len(all_components()) >= 10


@pytest.mark.parametrize(("component", "name"), all_fields())
def test_every_field_carries_metadata(
    component: type[KermiComponent], name: str
) -> None:
    metadata = datapoint_metadata(component.__dict__.get(name))

    assert metadata is not None, f"{component.__name__}.{name} has no metadata"
    assert metadata.maker_key, f"{component.__name__}.{name} has no manufacturer name"
    assert metadata.maker_category
    assert metadata.description


@pytest.mark.parametrize(("component", "name"), all_fields())
def test_metadata_address_matches_the_field(
    component: type[KermiComponent], name: str
) -> None:
    """The documented register number and the wire address are the same number."""
    field = component.__dict__[name]
    metadata = datapoint_metadata(field)

    assert metadata is not None
    assert metadata.maker_reference == field.address


@pytest.mark.parametrize(("component", "name"), all_fields())
def test_every_field_sits_inside_a_declared_range(
    component: type[KermiComponent], name: str
) -> None:
    """A field outside its component's ranges would never be read."""
    address = component.__dict__[name].address
    ranges = component.register_ranges or ()

    assert any(low <= address <= high for low, high in ranges), (
        f"{component.__name__}.{name} at {address} is outside {ranges}"
    )


def test_writable_numbers_state_their_range() -> None:
    """A writable setpoint without a range would accept anything."""
    missing = []
    for component, name in all_fields():
        metadata = datapoint_metadata(component.__dict__[name])
        if metadata is None or not metadata.writable or metadata.number is None:
            continue
        if metadata.number.min_value is None or metadata.number.max_value is None:
            missing.append(f"{component.__name__}.{name}")

    assert not missing, f"writable without a range: {missing}"


def test_derived_ranges_are_flagged_as_such() -> None:
    """Where the guide publishes no range, the bounds must not claim it does.

    The manufacturer gives no usable minimum/maximum for the photovoltaic
    registers, and the range it gives for the run time counters is the raw
    range rather than the scaled one, so those bounds are derived from the
    register width. They still apply, but they are marked.
    """
    derived = {
        f"{component.__name__}.{name}"
        for component, name in all_fields()
        if (metadata := datapoint_metadata(component.__dict__[name])) is not None
        and metadata.number is not None
        and not metadata.number.range_documented
    }

    assert derived == {
        "PvModulation.power",
        "PvModulation.heating_setpoint",
        "PvModulation.hot_water_setpoint",
        "PvFeed.surplus_power",
        "OperatingHours.fan",
        "OperatingHours.storage_loading_pump",
        "OperatingHours.compressor",
        "StorageHours.circuit_pump",
        "StorageHours.external_heat_generator",
        "UniversalHours.circuit_pump",
    }


def test_component_exposes_its_datapoints(heat_pump_unit: object) -> None:
    from kermi_xcenter_modbus.devices.heat_pump import EnergySource

    datapoints = EnergySource(heat_pump_unit).datapoints()  # type: ignore[arg-type]

    assert set(datapoints) == {
        "exit_temperature",
        "inlet_temperature",
        "outdoor_temperature",
    }
    assert datapoints["outdoor_temperature"].maker_key == "BOT - Außentemperaturfühler"


def test_no_two_fields_on_a_component_share_an_address() -> None:
    for component in all_components():
        addresses = [component.__dict__[n].address for n in component.declared_fields]
        assert len(addresses) == len(set(addresses)), component.__name__
