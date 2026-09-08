#!/usr/bin/env python3

"""Query a Kermi x-center over Modbus and print every value.

Connects over Modbus TCP (the interface module's Ethernet port) or a serial
line, probes the installation for the modules it has, reads each of them once,
and dumps every sub-system to the terminal. Handy for checking a real
controller, and for capturing values to compare against the documentation.

The library only needs the protocol; this script picks a concrete backend, so
install the ``cli`` extra first:

    pip install "kermi-xcenter-modbus[cli]"
    python script/query.py 192.168.1.50

Reads only — it never writes to the controller.
"""

from __future__ import annotations

import argparse
import asyncio
import sys
import time

from modbus_connection import ModbusError
from modbus_connection.cli_helper import (
    CountingUnit,
    add_connection_args,
    connect_from_args,
    print_component,
)

from kermi_xcenter_modbus import DEFAULT_UNIT_IDS, KermiXCenter
from kermi_xcenter_modbus.devices.pv_feed import PvFeed

# (module attribute, printed heading) in the order sections are printed.
SECTIONS: list[tuple[str, str]] = [
    ("heat_pump", "Heat pump"),
    ("storage_heating", "Storage system module - heating"),
    ("storage_hot_water", "Storage system module - hot water"),
    ("universal_module", "Heating circuit / universal module"),
    ("pv_feed", "Photovoltaic surplus feed-in"),
]


def build_parser() -> argparse.ArgumentParser:
    """Return the argument parser for this script."""
    parser = argparse.ArgumentParser(
        description=__doc__,
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    add_connection_args(
        parser,
        connections=(("tcp", "socket"), ("tcp", "rtu"), ("serial", "rtu")),
    )
    parser.add_argument(
        "--unit-id",
        action="append",
        metavar="MODULE=ID",
        default=[],
        help=(
            "override a module's device address, e.g. --unit-id heat_pump=41. "
            f"Modules: {', '.join(DEFAULT_UNIT_IDS)}"
        ),
    )
    parser.add_argument(
        "--raw",
        action="store_true",
        help="also print the undecoded register words",
    )
    return parser


def resolve_unit_ids(overrides: list[str]) -> dict[str, int]:
    """Apply ``MODULE=ID`` overrides on top of the shipped device addresses."""
    unit_ids = dict(DEFAULT_UNIT_IDS)
    for override in overrides:
        module, _, value = override.partition("=")
        if module not in unit_ids or not value.isdigit():
            raise SystemExit(
                f"bad --unit-id {override!r}; expected one of "
                f"{', '.join(unit_ids)} followed by =<number>"
            )
        unit_ids[module] = int(value)
    return unit_ids


async def run(args: argparse.Namespace) -> int:
    """Read the installation once and print it."""
    unit_ids = resolve_unit_ids(args.unit_id)
    connection = await connect_from_args(args)
    try:
        counters = {
            uid: CountingUnit(connection.for_unit(uid)) for uid in unit_ids.values()
        }
        xcenter = KermiXCenter(counters, unit_ids=unit_ids)  # type: ignore[arg-type]

        started = time.monotonic()
        modules = await xcenter.async_setup()
        report = await xcenter.async_update()
        elapsed = time.monotonic() - started

        print(f"Modules found: {', '.join(modules) if modules else 'none'}")
        absent = [name for name in unit_ids if name not in modules]
        if absent:
            print(f"Not fitted:    {', '.join(absent)}")
        print()

        for attribute, heading in SECTIONS:
            module = getattr(xcenter, attribute, None)
            if module is None:
                continue
            rule = "=" * 78
            address = unit_ids[attribute]
            print(f"{rule}\n{heading}  (device address {address})\n{rule}")
            if isinstance(module, PvFeed):
                print_component(module, title="Feed-in")
            else:
                for name in (*module.READINGS, *module.SLOW):
                    print_component(getattr(module, name), title=name)
            print()

        if args.raw:
            print(f"{'=' * 78}\nRaw registers\n{'=' * 78}")
            for label, values in sorted((await xcenter.async_read_raw()).items()):
                print(f"{label}:")
                for address, value in sorted(values.items()):
                    print(f"  {address:>5} = {value}")
            print()

        reads = sum(counter.reads for counter in counters.values())
        print(f"{reads} block reads in {elapsed:.2f}s")
        if report.failed:
            print("\nSub-systems that did not answer:")
            for label, error in report.failed.items():
                print(f"  {label}: {type(error).__name__}: {error}")
            return 1
    finally:
        await connection.close()
    return 0


def main() -> int:
    """Entry point."""
    args = build_parser().parse_args()
    try:
        return asyncio.run(run(args))
    except ModbusError as err:
        print(f"Modbus error: {type(err).__name__}: {err}", file=sys.stderr)
        return 2
    except KeyboardInterrupt:
        return 130


if __name__ == "__main__":
    raise SystemExit(main())
