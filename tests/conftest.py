"""Fixtures built from a capture of a real controller.

``CAPTURE`` holds raw register values read from an x-center IFM driving an
x-change dynamic pro. Testing the decode path against real words rather than
invented ones means a scaling or address mistake shows up as a wrong
temperature, not as a passing test. The controller was idle (heat pump in
standby) when the capture was taken, which is why the power and efficiency
block reads zero.

See ``docs/register-verification.md`` for what the capture established.
"""

from __future__ import annotations

import pytest
from modbus_connection import ModbusProtocolError
from modbus_connection.mock import MockModbusConnection, MockModbusUnit

from kermi_xcenter_modbus import DEFAULT_UNIT_IDS, KermiXCenter

#: Raw holding register values, keyed by device address.
CAPTURE: dict[int, dict[int, int]] = {
    2: {
        1: 0,  # nothing was feeding surplus at capture time
    },
    40: {
        1: 237,  # energy source outlet   23.7 °C
        2: 215,  # energy source inlet    21.5 °C
        3: 215,  # outdoor               21.5 °C
        50: 235,  # flow                  23.5 °C
        51: 226,  # return                22.6 °C
        52: 0,  # flow rate              0 l/min (pump idle)
        100: 0,
        101: 0,
        102: 0,
        103: 0,
        104: 0,
        105: 0,
        106: 0,
        107: 0,
        108: 0,
        109: 0,
        110: 0,
        111: 0,
        150: 50179,  # fan hours
        151: 59748,  # storage loading pump hours
        152: 49898,  # compressor hours
        200: 0,  # standby
        250: 0,  # no alarm
        300: 0,  # PV modulation inactive
        301: 0,
        302: 400,  # PV heating setpoint    40.0 °C
        303: 550,  # PV hot water setpoint  55.0 °C
    },
    50: {
        1: 360,  # heating store          36.0 °C
        2: 258,  # heating store setpoint 25.8 °C
        50: 0,
        51: 0,
        100: 0,
        101: 0,
        102: 480,
        103: 0,
        104: 500,
        150: 1,  # heating
        151: 460,  # 46.0 °C
        152: 259,  # 25.9 °C
        153: 1,  # heating
        154: 0,  # auto
        155: 2,  # normal
        156: 0,  # no curve offset
        157: 1,  # season: heating
        158: 180,  # 18.0 °C
        159: 160,  # 16.0 °C
        160: 220,  # 22.0 °C
        161: 200,  # 20.0 °C
        162: 0,
        163: 0,
        200: 0,
        201: 0,
        202: 0,
        203: 0,
        250: 360,  # T1 36.0 °C
        251: 0xD8F1,  # T2 not fitted
        252: 460,  # T3 46.0 °C
        253: 0xD8F1,  # T4 not fitted
        254: 215,  # outdoor 21.5 °C
        255: 180,  # averaged outdoor 18.0 °C
        300: 23339,
        301: 301,
    },
    51: {
        1: 0,
        2: 0,
        50: 0,
        51: 0,
        100: 442,  # hot water          44.2 °C
        101: 480,  # setpoint           48.0 °C
        102: 480,  # constant setpoint  48.0 °C
        103: 0,  # no one-shot charge
        104: 500,  # one-shot setpoint  50.0 °C
        150: 9,
        151: 0,
        152: 350,
        153: 0,
        154: 0,
        155: 2,
        156: 0,
        157: 0,
        158: 180,
        159: 160,
        160: 220,
        161: 200,
        162: 0,
        163: 0,
        200: 0,
        201: 0,
        202: 0,
        203: 0,
        250: 444,  # T1 44.4 °C
        251: 0xD8F1,
        252: 0xD8F1,
        253: 0xD8F1,
        254: 0,
        255: 0,
        300: 0,
        301: 577,
    },
}

#: The captured installation has no heating circuit / universal module.
ABSENT_UNIT_IDS = (30,)


def seed(unit: MockModbusUnit, registers: dict[int, int]) -> MockModbusUnit:
    """Load *registers* into *unit*'s holding store."""
    for address, value in registers.items():
        unit.holding[address] = value
    return unit


def make_absent(unit: MockModbusUnit, *addresses: int) -> MockModbusUnit:
    """Make *unit* answer *addresses* the way an absent module does.

    A real controller returns a truncated frame rather than a Modbus exception,
    which a client surfaces as a protocol error. Reproducing that here keeps
    the absent-module path honest.
    """
    for address in addresses:
        unit.fail_read(
            address,
            ModbusProtocolError("Invalid response PDU length: expected 4, got 2"),
        )
    return unit


@pytest.fixture
def connection() -> MockModbusConnection:
    """A mock connection carrying the captured installation."""
    conn = MockModbusConnection()
    for unit_id, registers in CAPTURE.items():
        seed(conn.for_unit(unit_id), registers)
    # The captured installation has no universal module.
    make_absent(conn.for_unit(30), 150, 250, 300)
    return conn


@pytest.fixture
def units(connection: MockModbusConnection) -> dict[int, MockModbusUnit]:
    """Every device address the library knows, on the mock connection."""
    return {uid: connection.for_unit(uid) for uid in DEFAULT_UNIT_IDS.values()}


@pytest.fixture
def heat_pump_unit(connection: MockModbusConnection) -> MockModbusUnit:
    """Just the heat pump's unit."""
    return connection.for_unit(40)


@pytest.fixture
def storage_heating_unit(connection: MockModbusConnection) -> MockModbusUnit:
    """Just the heating storage module's unit."""
    return connection.for_unit(50)


@pytest.fixture
def storage_hot_water_unit(connection: MockModbusConnection) -> MockModbusUnit:
    """Just the hot water storage module's unit."""
    return connection.for_unit(51)


@pytest.fixture
def pv_feed_unit(connection: MockModbusConnection) -> MockModbusUnit:
    """Just the photovoltaic feed-in module's unit."""
    return connection.for_unit(2)


@pytest.fixture
def xcenter(units: dict[int, MockModbusUnit]) -> KermiXCenter:
    """The captured installation as a device object."""
    return KermiXCenter(units)
