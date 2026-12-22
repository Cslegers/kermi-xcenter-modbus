#!/usr/bin/env python3

"""List every datapoint a Kermi x-center's web interface offers.

Asks for the web interface password, then prints each device with its
datapoints and their current values. Names the datapoints this library reads
that the controller does not list.

    pip install "kermi-xcenter-modbus[web]"
    python script/web_discover.py 192.168.1.50

Reads only. The firmware update page is not read, and serial numbers, network
settings and the like are listed without a value.
"""

from __future__ import annotations

import argparse
import asyncio
import getpass
import sys

import aiohttp

from kermi_xcenter_modbus import web_client
from kermi_xcenter_modbus.web_client import WebError, XCenterWeb, XCenterWebClient


async def run(host: str, password: str) -> None:
    """Discover once and print it."""
    async with aiohttp.ClientSession() as session:
        web = XCenterWeb(XCenterWebClient(session, host, password))
        devices = await web.async_discover()

    listed = set()
    for device in devices:
        print(
            f"\n{device.name or 'unnamed'} (address {device.address}, "
            f"type {device.device_type}): {len(device.datapoints)} datapoints"
        )
        for datapoint in device.datapoints:
            listed.add(datapoint.config_id)
            value = device.values.get(datapoint.config_id, "-")
            print(
                f"  {datapoint.well_known_name or '-'} | {datapoint.display_name} | "
                f"{value} {datapoint.unit or ''}".rstrip()
            )
    missing = sorted(
        name
        for name, value in vars(web_client).items()
        if name.startswith("DP_") and value not in listed
    )
    print(f"\nRead by this library but not listed: {', '.join(missing) or 'none'}")


def main() -> int:
    """Entry point."""
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    parser.add_argument("host", help="address of the x-center interface module")
    args = parser.parse_args()
    try:
        asyncio.run(run(args.host, getpass.getpass("Web interface password: ")))
    except WebError as err:
        print(f"Web interface error: {err}", file=sys.stderr)
        return 2
    except KeyboardInterrupt:
        return 130
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
