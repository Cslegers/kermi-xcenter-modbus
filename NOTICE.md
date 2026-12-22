# Third-party notices

This library is licensed under the Apache License 2.0 (see [LICENSE](LICENSE))
and includes material from the projects below, reproduced under their own terms.

## Tom-Bom-badil/trovis-modbus

The project layout is modelled directly on
[Tom-Bom-badil/trovis-modbus](https://github.com/Tom-Bom-badil/trovis-modbus),
Apache License 2.0, which is the reference implementation named in the
`modbus-connection` documentation. Borrowed from it:

- **Copied with only project-specific values changed** —
  `.github/workflows/ci.yml`, `.github/workflows/publish.yml`,
  `.github/workflows/enforce-develop.yml`, `script/run_checks.sh`,
  `script/format_code.sh`. `publish.yml` is unchanged.
- **Structure and approach** — the `src/` layout and packaging, the
  `data_model.py` / `metadata.py` split that attaches manufacturer metadata to
  each field, the per-subsystem `Component` organisation, the `script/query.py`
  diagnostic CLI, and the README's section structure.

The register map, the device classes and the tests are this project's own work;
no TROVIS register definitions or device logic were reused. The two controllers
share nothing beyond speaking Modbus.

## makerwolf/homeassistant-boesch

`src/kermi_xcenter_modbus/web_client.py` reuses material from
[makerwolf/homeassistant-boesch](https://github.com/makerwolf/homeassistant-boesch),
a Home Assistant integration for the Bösch WANDA, which uses the same x-center
controller. Taken from its `web_client.py` and `CLAUDE.md`:

- the web API protocol: the login endpoint, sending the `XCenter` cookie by
  hand, the HTML-instead-of-JSON session expiry, `Device/GetAllDevices` and its
  `Address` field, and reading with `IgnoreErrors`;
- the datapoint config IDs, which are firmware constants;
- the value mappings of the heating mode, the compressor block state and the
  global alarm flag.

The client in this library was written for it. It is read-only unless writing is
switched on, and then changes only the settings listed in `web_controls.py`; it
refuses every other endpoint, and the update page's datapoints. Used under the MIT License:

```
MIT License

Copyright (c) 2026 Wolfgang Lienbacher

Permission is hereby granted, free of charge, to any person obtaining a copy
of this software and associated documentation files (the "Software"), to deal
in the Software without restriction, including without limitation the rights
to use, copy, modify, merge, publish, distribute, sublicense, and/or sell
copies of the Software, and to permit persons to whom the Software is
furnished to do so, subject to the following conditions:

The above copyright notice and this permission notice shall be included in all
copies or substantial portions of the Software.

THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND, EXPRESS OR
IMPLIED, INCLUDING BUT NOT LIMITED TO THE WARRANTIES OF MERCHANTABILITY,
FITNESS FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT. IN NO EVENT SHALL THE
AUTHORS OR COPYRIGHT HOLDERS BE LIABLE FOR ANY CLAIM, DAMAGES OR OTHER
LIABILITY, WHETHER IN AN ACTION OF CONTRACT, TORT OR OTHERWISE, ARISING FROM,
OUT OF OR IN CONNECTION WITH THE SOFTWARE OR THE USE OR OTHER DEALINGS IN THE
SOFTWARE.
```

## Datapoint discovery

The endpoint that lists a device type's datapoints, its field names and the
limit of 40 datapoints per read were learned from
[basmatiactivist/kermi-xcenter-ha](https://github.com/basmatiactivist/kermi-xcenter-ha)
(MIT License), and the idea of matching datapoints by well-known name from
[jr42/py-kermi-xcenter](https://github.com/jr42/py-kermi-xcenter) (Apache
License 2.0). No code was copied from either.

## Home Assistant

Built on [`modbus-connection`](https://github.com/home-assistant-libs/modbus-connection)
(Apache License 2.0), which provides the Modbus protocol layer, the device
modelling framework and the in-memory mock backend the tests run against. The
top-level device object follows the pattern in that project's documentation.

## Kermi

Register numbers, datapoint names, ranges and defaults are taken from Kermi's
*Kurzanleitung – Einbindung in externe Systeme* (document D00028482/05-2024) and
from Kermi's published Loxone template. These are used as factual interface
documentation. Where hardware disagreed with them, the hardware was followed and
the discrepancy recorded in
[`docs/register-verification.md`](docs/register-verification.md).

This project is **not affiliated with, endorsed by, or supported by Kermi GmbH**.
"Kermi" and "x-center" are trademarks of their respective owner and are used
only to identify the equipment this software talks to.

## Projects consulted but not used

These exist for the same hardware and were read while researching the interface.
**No code from any of them is present in this library**, and the register map was
derived from Kermi's own documentation rather than from them:

- [jr42/py-kermi-xcenter](https://github.com/jr42/py-kermi-xcenter) — Python, Modbus and HTTP
- [openHAB Kermi binding](https://www.openhab.org/addons/bindings/modbus.kermi/) — Java
- [m-zenker/kermi-ha-bridge](https://github.com/m-zenker/kermi-ha-bridge) — AppDaemon, local HTTP API

## tinkerius/kermixcenter-haintegration

`src/kermi_xcenter_modbus/web_controls.py` and the write path in
`web_client.py` follow the write format documented in `docs/api.md` of
[tinkerius/kermixcenter-haintegration](https://github.com/tinkerius/kermixcenter-haintegration):
sending back the datapoint's own `$type`, and that the access level alone does not
tell a setting from a status value. Used under the MIT License:

```
MIT License

Copyright (c) 2026 tinkerius

Permission is hereby granted, free of charge, to any person obtaining a copy
of this software and associated documentation files (the "Software"), to deal
in the Software without restriction, including without limitation the rights
to use, copy, modify, merge, publish, distribute, sublicense, and/or sell
copies of the Software, and to permit persons to whom the Software is
furnished to do so, subject to the following conditions:

The above copyright notice and this permission notice shall be included in all
copies or substantial portions of the Software.

THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND, EXPRESS OR
IMPLIED, INCLUDING BUT NOT LIMITED TO THE WARRANTIES OF MERCHANTABILITY,
FITNESS FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT. IN NO EVENT SHALL THE
AUTHORS OR COPYRIGHT HOLDERS BE LIABLE FOR ANY CLAIM, DAMAGES OR OTHER
LIABILITY, WHETHER IN AN ACTION OF CONTRACT, TORT OR OTHERWISE, ARISING FROM,
OUT OF OR IN CONNECTION WITH THE SOFTWARE OR THE USE OR OTHER DEALINGS IN THE
SOFTWARE.
```
