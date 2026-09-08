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
