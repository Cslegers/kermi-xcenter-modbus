# `kermi-xcenter-modbus` Python library

> **Not an official Kermi library.** Independent and community-built, **not
> affiliated with, endorsed by, or supported by Kermi GmbH**. It writes to a
> heat pump; use it at your own risk.

An async Python library for Kermi x-center heat pump controllers, speaking
Modbus TCP or RTU. It maps the controller's registers onto typed Python
attributes, reads a whole installation in a handful of block reads, and carries
the manufacturer's own datasheet — names, ranges, defaults, units — alongside
every value.

Built on [`modbus-connection`](https://github.com/home-assistant-libs/modbus-connection),
which supplies the protocol and the device-modelling framework. This library
adds the Kermi register map on top of it.

```python
import asyncio

from modbus_connection import ModbusTcpParams
from modbus_connection.tmodbus import ModbusConnection

from kermi_xcenter_modbus import DEFAULT_UNIT_IDS, KermiXCenter


async def main() -> None:
    connection = ModbusConnection(ModbusTcpParams(host="192.168.1.50", port=502))
    try:
        units = {uid: connection.for_unit(uid) for uid in DEFAULT_UNIT_IDS.values()}
        xcenter = KermiXCenter(units)
        await xcenter.async_update()

        print("Modules found:", xcenter.modules)
        print("Outdoor:", xcenter.heat_pump.energy_source.outdoor_temperature, "°C")
        print("State:", xcenter.heat_pump.status.state)
        print("COP:", xcenter.heat_pump.power.cop)

        if xcenter.storage_hot_water is not None:
            print("Hot water:", xcenter.storage_hot_water.hot_water.temperature_actual)
    finally:
        await connection.close()


asyncio.run(main())
```

## Purpose and scope

An x-center installation is not one Modbus device. It is several device
addresses sharing a single link, each serving its own register map: the heat
pump, one or two storage system modules, and optionally a heating circuit /
universal module. The register numbers restart from 1 on each of them, so an
address means nothing without the device address beside it.

This library's job is to make that structure explicit and typed:

- **One component per documented section.** The manufacturer's guide is
  organised into blocks ("Energiequelle", "Leistung und Effizienz",
  "Betriebsstunden", ...); each becomes a component that refreshes on its own.
- **The model is the datasheet.** Every field carries the manufacturer's German
  label, the section it came from, its documented range and default, and its
  unit. Nothing needs a second table to stay in sync.
- **Reads stay inside documented blocks.** Each component declares
  `register_ranges`, so a block read never reaches into registers the
  controller does not serve. This is not an optimisation — see
  [Testing and validation](#testing-and-validation).
- **Backend-neutral.** Components take a `ModbusUnit`, never a connection. The
  caller owns the link and closes it, over whichever backend they prefer.

It is a device library only. It does not own a connection, poll on a timer,
cache to disk, or depend on any home automation platform.

## Supported devices

Developed against an **x-change dynamic pro** with an **x-center IFM**
interface module. Other Kermi heat pumps using an x-center controller should
work, as should the Bösch-branded equivalents.

| Module | Device address | Component |
| --- | --- | --- |
| Heat pump | 40 | `HeatPump` |
| Storage system module, heating | 50 | `StorageModule` |
| Storage system module, hot water | 51 | `StorageModule` |
| Heating circuit / universal module | 30 | `UniversalModule` |
| Photovoltaic surplus feed-in | 2 | `PvFeed` |

Which modules exist varies per installation. `KermiXCenter` probes for each one
on its first update and leaves the absent ones as `None`; `xcenter.modules`
lists what answered.

### Enabling the interface

**The manufacturer has to switch two things on, and they are separate
requests.**

1. **The Modbus interface.** The integration guide is explicit that release and
   configuration of the interface is done by the manufacturer. Without it,
   nothing responds.
2. **The excess-solar / PV modulation function.** Enabling Modbus does not
   enable this. It is released separately per installation, and it is what makes
   the photovoltaic feed-in device address exist.

Requires interface module firmware v1.6.1.66 or later.

- **Modbus TCP** — port 502. A static address is worth setting; the interface
  module takes a DHCP lease by default and its address can move after a power
  cut.
- **Modbus RTU** — terminal X2 (A / B / GND), 38400 baud, 8 data bits, no
  parity, 1 stop bit.

### The photovoltaic feed-in module

Device address 2 is **not in the manufacturer's integration guide**. It exists
only where the manufacturer has released the excess-solar function for the
installation — a separate request from enabling Modbus — and carries a single
register: write the current solar surplus to it and the controller modulates the
heat pump against it. Where it has not been enabled, `xcenter.pv_feed` is simply
`None`.

Its value is **whole watts** — write 3500 to offer 3500 W. Note that the
controller's scaling is not uniform: temperatures, coefficients of performance
and kilowatt figures are tenths, while watt figures are whole numbers. See
[`docs/register-verification.md`](docs/register-verification.md).

## Data provided by the library

Per module, grouped as the manufacturer groups it:

**Heat pump (40)** — energy source inlet/outlet and outdoor temperatures; flow
and return temperature and volumetric flow; coefficient of performance overall
and per mode; thermal and electrical power overall and per mode; fan, storage
pump and compressor run times; run state and the global alarm flag;
photovoltaic modulation state, power and target temperatures.

**Storage system modules (50/51)** — heating and cooling store temperatures and
setpoints; hot water temperature, setpoint, constant setpoint and one-shot
charge; a full heating circuit (state, temperatures, operating type, energy
mode, curve offset, season override, summer/winter/cooling thresholds);
external heat generator state and operating type for heating and hot water;
four temperature inputs plus outdoor and averaged outdoor; pump and external
generator run times.

**Universal module (30)** — the same heating circuit block, four temperature
inputs, and the circuit pump run time.

**Photovoltaic feed-in (2)** — the surplus power register.

Writable datapoints are marked as such and validated against the documented
range before anything reaches the controller, so an out-of-range setpoint
raises rather than being silently clamped by the device.

Values that cannot currently be read come back as `None` rather than a
sentinel: an unfitted temperature input reports `0xD8F1` (-999.9 °C), which the
library decodes to `None`.

### The web interface (optional)

`kermi_xcenter_modbus.web_client` reads what Modbus does not serve from the
controller's web interface: heating mode (curve, fixed, off), fixed setpoints,
heating and cooling curve points, mixer position, compressor block reason,
system pressure, alarm level, and the power figures at 0.01 kW where Modbus
truncates to 0.1 kW. It needs `aiohttp` (`pip install
"kermi-xcenter-modbus[web]"`) and the web interface password.

```python
async with aiohttp.ClientSession() as session:
    web = XCenterWeb(XCenterWebClient(session, "192.168.1.50", password))
    reading = await web.async_update()
    devices = await web.async_discover()  # every datapoint this controller has
    print(reading.heating_mode, reading.heating_curve, reading.electrical_power)
```

It only reads, unless created with `XCenterWebClient(..., allow_writes=True)`.
Then `await web.async_write_control("whisper_mode", True)` changes one of the
settings listed in `web_controls.py`, within its limits, and reads it back;
`reading.controls` holds those this installation offers. Every other request is
refused, and so are the firmware update page's datapoints. What the interface
offers is described in [`docs/web-interface.md`](docs/web-interface.md). The protocol and datapoint IDs come from
[makerwolf/homeassistant-boesch](https://github.com/makerwolf/homeassistant-boesch)
(MIT); see [NOTICE.md](NOTICE.md) and, for what is confirmed on real hardware,
[`docs/register-verification.md`](docs/register-verification.md).

## Testing and validation

The test suite runs entirely against the in-memory mock backend that ships with
`modbus-connection`, so no controller and no Modbus server is needed:

```bash
./script/run_checks.sh
```

That runs formatting, lint, a compile pass, the tests, and a package build —
the same steps CI runs.

Against real hardware, `script/query.py` reads an installation once and prints
every value:

```bash
pip install "kermi-xcenter-modbus[cli]"
python script/query.py --host 192.168.1.50
```

Findings from a real controller — including two behaviours that are not in the
manufacturer's documentation — are recorded in
[`docs/register-verification.md`](docs/register-verification.md). The one worth
knowing up front:

> When asked for a register it does not serve, the controller replies with the
> normal function code, a byte count of 2, and no payload — a malformed
> response rather than a Modbus exception. Detecting an absent module therefore
> cannot rely on `IllegalDataAddressError`; use `async_module_present()`.

That is also why every component declares `register_ranges`: a block read that
strays outside a documented block fails the whole block, not just the stray
register.

## Documentation, development and contribution guidelines

```bash
git clone https://github.com/Cslegers/kermi-xcenter-modbus
cd kermi-xcenter-modbus
python -m venv .venv && source .venv/bin/activate
pip install -e ".[cli]" pytest pytest-asyncio ruff
```

- `./script/format_code.sh` applies safe lint fixes and formats.
- `./script/run_checks.sh` runs everything CI runs.

Work happens on `develop`; `main` only accepts pull requests from `develop`.
Register map changes should cite the manufacturer document and section they
come from, and anything confirmed against real hardware belongs in
`docs/register-verification.md` with the reading that confirmed it.

### Credits

This project reuses substantial material from other projects. See
[NOTICE.md](NOTICE.md) for the full list and their licence terms. In summary:

- The project layout, the metadata-carrying field wrappers, and the CI and
  helper scripts are modelled on — and in places copied from —
  [Tom-Bom-badil/trovis-modbus](https://github.com/Tom-Bom-badil/trovis-modbus)
  (Apache-2.0), the reference implementation named in the `modbus-connection`
  documentation. The register map and device classes are this project's own.
- Built on [`modbus-connection`](https://github.com/home-assistant-libs/modbus-connection)
  (Apache-2.0).
- Register numbers, names, ranges and defaults come from Kermi's
  *Kurzanleitung – Einbindung in externe Systeme* (D00028482/05-2024).

Licensed under the Apache License 2.0 — see [LICENSE](LICENSE).
