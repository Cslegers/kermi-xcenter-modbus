# Register verification against real hardware

What in this library is taken from the manufacturer's documentation, and what
was confirmed by reading a real controller. Anything not listed as confirmed is
datasheet-only.

**Controller read:** x-center IFM with an x-change dynamic pro, Modbus TCP on
port 502. Installation has the heat pump (40), both storage system modules
(50 and 51), and the photovoltaic feed-in register (2). It has **no** heating
circuit / universal module (30).

## Confirmed

### Register numbering is 1:1 with the documentation

Documented address *n* is wire address *n*; there is no 40001-style offset and
no off-by-one. Confirmed two ways: a long-standing working configuration reads
unit `0x28` (40) address `0x01` for *Energiequelle Austrittstemperatur*, which
the guide lists at address 1; and a direct read of unit 40 address 3 returns a
plausible outdoor temperature.

### Temperatures, coefficients of performance and power scale by 1/10

Raw values are signed 16-bit, divided by ten.

The strongest confirmation is the heating circuit thresholds on unit 50, which
read exactly the documented defaults once scaled:

| Register | Documented default | Raw | Scaled |
| --- | --- | --- | --- |
| 158 Sommerbetrieb (Heizen Aus) | 18 °C | 180 | 18.0 °C |
| 159 Winterbetrieb (Heizen Ein) | 16 °C | 160 | 16.0 °C |
| 160 Kühlbetrieb Ein | 22 °C | 220 | 22.0 °C |
| 161 Kühlbetrieb Aus | 20 °C | 200 | 20.0 °C |
| 102 Konstanter Sollwert TWE | 48 °C | 480 | 48.0 °C |
| 104 Sollwert Einmalladung TWE | 50 °C | 500 | 50.0 °C |

Documented minimum/maximum values are in engineering units, not raw counts
(register 102 is documented 0/85 and reads 480), so range validation is applied
to the scaled value.

### Photovoltaic modulation setpoints (unit 40, registers 302/303) scale by 1/10

Read 400 and 550, i.e. 40.0 °C heating and 55.0 °C hot water. Unscaled these
would be 400 °C and 550 °C, which is not a temperature this device produces.

> Worth noting for anyone migrating an existing Modbus YAML configuration:
> reading 302/303 as plain `uint16` with no `scale` is wrong and yields values
> ten times too high.

### Unfitted temperature inputs report `0xD8F1`

Unfitted inputs return raw `0xD8F1` = -9999 signed = -999.9 °C after scaling.
Seen on T2/T4 of unit 50 and T2/T3/T4 of unit 51, while the fitted inputs on
the same block returned sensible values in the same read. The library treats it
as a no-value sentinel and decodes it to `None`. This is not in the guide.

### An unserved register produces a malformed response, not an exception

This one shapes the library's design. Asked for a register it does not serve,
the controller answers with the **normal** function code, a byte count of 2,
and no payload:

```
unit 30, read holding 150 x1  ->  MBAP len=3  pdu=0302        (truncated)
unit  2, read holding   0 x1  ->  MBAP len=3  pdu=0302        (truncated)
unit 99, read holding   1 x1  ->  MBAP len=3  pdu=0302        (truncated)
unit  2, read holding   1 x1  ->  MBAP len=5  pdu=03020000    (valid)
unit 40, read holding   3 x1  ->  MBAP len=5  pdu=030200d8    (valid)
```

A conforming refusal would be `0x83 0x02` (function | 0x80, exception code 02,
illegal data address). Instead the function code stays `0x03` and the frame is
simply short, so a client raises a protocol/parse error rather than
`IllegalDataAddressError`.

Two consequences, both handled in the library:

1. Probing for an absent module must catch the protocol error —
   `probe.async_module_present()` exists for this.
2. A block read must never cross out of a documented block, or one unserved
   register fails the whole block. Hence `register_ranges` on every component
   rather than relying on gap-based planning.

The MBAP length field is still correct, so framing holds and the link recovers
on its own; the next request succeeds without a reconnect.

### The whole map decodes correctly end to end

Reading the installation through `script/query.py` returns values that agree
with each other and with the controller: the outdoor temperature read from the
heat pump (unit 40, register 3) matches the one read from the storage module
(unit 50, register 254), unfitted inputs come back as no value rather than
-999.9 °C, and every enum resolves to a documented member. A full read of the
installation is 27 block reads in about half a second.

### Run time counters scale by 1/10, contradicting both manufacturer sources

This one is worth spelling out, because the documentation is wrong.

The Loxone template maps registers 150-152 one-to-one, and the guide documents
the sibling counters on the storage module with a range of 0-65535 h. Both
imply whole hours. The controller's own web interface says otherwise:

| Register | Raw | Web interface | Decoded |
| --- | --- | --- | --- |
| 150 fan | 50179 | "5018 h" | 5017.9 h |
| 151 storage tank charging pump | 59748 | "5974.9 h" | 5974.8 h |
| 152 compressor | 49898 | "4989.8 h" | 4989.8 h |

Register 152 matches to the decimal. The remaining tenth on 151 is the counter
advancing between the two reads.

The counters must also be read **unsigned**: all three raw values exceed 32767
and would otherwise decode negative.

The 0-65535 in the guide is therefore the *raw* register range, not the range
of the value — which is why the bounds on these fields are marked as derived
rather than documented. The same scaling is applied to the storage and
universal module counters on the same reasoning; those were not separately
checked against the web interface.

### The feed-in module serves exactly one register

Unit 2 answers address 1 and refuses 0 and 2-5. That matches what the
manufacturer's support desk described when enabling it:

> "ich habe für die Leistungsübermittlung zur PV-Modulation folgende Adresse
> freigegeben: Port 502 Geräteadresse 2 Adresse 1"

### Watt registers are whole numbers; temperatures and kilowatts are tenths

The scaling rule across this controller is not uniform, and the split is by
unit rather than by register block:

| Quantity | Scaling | Evidence |
| --- | --- | --- |
| Temperatures (°C) | 1/10 | documented defaults decode exactly |
| Coefficients of performance | 1/10 | Loxone template, consistent readings |
| Power in kilowatts | 1/10 | Loxone template |
| Run times (h) | 1/10 | controller web interface |
| **Power in watts** | **1** | the installation's own working writer |

So on unit 40 the photovoltaic block splits: register 301 is whole watts, while
registers 302 and 303 beside it are tenths of a degree. That looked like an
inconsistency in the manufacturer's map until the rule above emerged; it is
simply watts against temperatures.

The feed-in register (unit 2, register 1) is whole watts on the same evidence:
the installation this was developed against writes 3500 to mean 3500 W, and the
heat pump modulates correctly against it.

Register 301 on unit 40 is not separately confirmed — it read 0 throughout —
but it carries the same quantity in the same units as the feed-in register, so
it is read the same way.

## Accepted on plausibility

### Storage and universal module run time counters

Scaled by 1/10, on two grounds: the heat pump's counters were confirmed to be
1/10 against the web interface, and the resulting values are the plausible
ones. Unit 50 register 300 reads raw 23340, which is 2334.0 h scaled against
23340 h unscaled — the latter being 2.7 years of continuous pump running.

This was **not** read off the web interface the way the heat pump's counters
were; the installation owner judged 2334 h reasonable for the system's age. It
is the same counter concept on the same controller, so the risk is low, but it
is an inference rather than a measurement. To settle it properly, compare
``storage_heating.operating_hours.circuit_pump`` against the heating circuit
pump run time in the web interface.

Nothing is written to these registers, so a wrong scaling here would misreport a
display value and nothing more.

## Exposed as Home Assistant entities in v1 (21 Dec 2026)

The integration's first analysis release adds read-only entities for storage
module fields that had no entity of their own. The library change behind it is
none: every register below was already read on every poll. What follows is
how far each one is confirmed on the development installation.

Two kinds of evidence are used. **Capture** is the register capture of this
installation that the integration's tests are seeded from. **Live** is the
integration's own climate and water heater entities on the same installation
on 21 Dec 2026 around 09:44, which read the same registers through this
library.

| Unit | Register | Field | Evidence | Status |
| --- | --- | --- | --- | --- |
| 50 | 150 | `heating_circuit.status` | capture 1 (Heizen); live `heating` while the heat pump state read `heating` | confirmed |
| 51 | 150 | `heating_circuit.status` | capture 9 (Sicherheitszustand); live 0 (Aus) | decodes to documented members; meaning of 9 on an unused circuit not explained |
| 50 | 151 | `heating_circuit.temperature_actual` | capture 460 = 46.0 °C; live 30.3 °C during heating | plausible flow temperature; not compared against the web interface |
| 50 | 152 | `heating_circuit.setpoint` | capture 259 = 25.9 °C | **unverified**: not compared against the web interface's circuit setpoint |
| 50/51 | 153 | `heating_circuit.operating_mode` | live `heating` (50) and `off` (51) agree with each circuit's status | confirmed |
| 50/51 | 154 | `heating_circuit.operating_type` | capture 0 (Auto) on both | decodes; only one value seen |
| 50/51 | 155 | `heating_circuit.energy_mode` | capture 2; live `normal` on both | confirmed |
| 50/51 | 157 | `heating_circuit.season_selection` | capture 1 (50) and 0 (51); live `heat` (50) and `auto` (51) | confirmed |
| 51 | 156, 158–161 | curve offset and thresholds of the hot water module's circuit | capture 0 and the documented defaults 180/160/220/200 | decode confirmed by the defaults; the circuit itself is unused |
| 50/51 | 50/51 | `storage.cooling_temperature` / `cooling_setpoint` | capture 0 on both | **unverified**: the installation has no cooling store, so 0 says nothing |
| 51 | 100 | `hot_water.temperature_actual` | capture 442 = 44.2 °C; live 48.4 °C | confirmed |
| 51 | 101 | `hot_water.setpoint` | capture 480 = 48.0 °C, equal to the constant setpoint | confirmed while no one-shot charge runs; not seen during one |
| 50/51 | 102 | `hot_water.constant_setpoint` | 480 = documented default 48 °C; live 48 | confirmed |
| 50/51 | 103 | `hot_water.boost_active` | capture 0; live `performance` (no charge) | **unverified** for the "on" state: no one-shot charge was observed |
| 50/51 | 104 | `hot_water.boost_setpoint` | 500 = documented default 50 °C | confirmed |
| 50/51 | 200–203 | external heat generator state and mode | capture 0 on all four | **unverified**: no external heat generator is fitted, so only 0 has been seen |
| 50 | 254 | `sensors.outdoor_temperature` | capture 215 = 21.5 °C, equal to unit 40 register 3 in the same read | confirmed |
| 51 | 254/255 | outdoor and averaged outdoor on the hot water module | capture 0 / 0 | the hot water module does not carry the outdoor sensor; reads 0 rather than the sentinel |
| 30 | all | universal module | — | **unverified**: not fitted on this installation |

The averaged outdoor temperature (unit 50 register 255) is the one the
controller's heating curve is computed against, according to the Bösch
WANDA integration's observation on the same controller family. That has not
been re-checked on this installation.

## Web interface datapoints (`web_client.py`)

Not Modbus registers, but recorded here for the same reason: what is confirmed
on the development installation and what is carried over from elsewhere.

The protocol and every config ID come from
[makerwolf/homeassistant-boesch](https://github.com/makerwolf/homeassistant-boesch),
where they were read from a capture of the web UI of a Bösch WANDA (a Kermi
heat pump on the same x-center controller) on firmware IFM 1.6.5.44 and
1.6.5.94. The development installation was checked with a read-only probe on
21 Dec 2026 (login, device list, `ReadValues` with `IgnoreErrors`; nothing
written, update page not touched). The firmware version of that probe was not
recorded.

| Datapoint | Device | Probe reading | Status |
| --- | --- | --- | --- |
| Login, `XCenter` cookie, `Device/GetAllDevices` with `Address` = Modbus address | — | worked | confirmed |
| `HeatingCircuit_HeatingWaterMode` | 50 | 0 | confirmed readable; 0 = curve per the Bösch source, consistent with the curve being in use |
| `HeatingCircuit_FixedSetpointHeating` | 50 | 0.0 | confirmed readable |
| `HeatingCircuit_HeatingCurve` | 50 | readable | confirmed readable; the point values were not recorded |
| `HeatingCircuit_MixerPosition` | 50 | 61 % | confirmed |
| `HeatingCircuit_MixerMode` / `ConfigMixingCircuit` / `RuntimeMixer` | 50 | locked at user level 10 | not read by the client |
| `EcoODU_CurrentPowerInverter` (electrical power) | 40 | 0.97 kW | confirmed, at 0.01 kW resolution |
| `EcoODU_CurrentOutputCapacity` (thermal power) | 40 | 4.65 kW | confirmed, at 0.01 kW resolution |
| per-mode power (heating, hot water, cooling) | 40 | not probed | **unverified** |
| `HeatingCircuit_FixedSetpointCooling`, `HeatingCircuit_CoolingCurve` | 50 | not probed | **unverified** |
| `HP_Aussentemperatur_Saison` | 50 | not probed | **unverified**; on the Bösch unit this sits on the storage module |
| `EcoIDU_ErrorSetpointHeating` | 50 | not probed | **unverified** |
| `EcoODU_CompressorBlockState` | 40 | not probed | **unverified**, including the meaning of values 1–9 |
| `EcoODU_Link_Druck_Flowmeter_Ladekreis` (pressure) | 40 | not probed | **unverified**; unit (bar) taken from the Bösch web UI's overview page |
| `GlobalAlarmFlag` | controller | not probed | **unverified**, including 0–3 = none/info/warning/error |

The x-change dynamic pro reports itself with `Rubin_*` well-known names in other
sources (jr42/py-kermi-xcenter), where the WANDA uses `EcoODU_*`. The probe's
power readings show the WANDA config IDs answer on this heat pump all the same;
that the remaining heat pump IDs do too is assumed, not shown.

Modbus truncates power to 0.1 kW (registers 104–111). The Bösch source measured
Modbus at -3.5 % electrical and -1.1 % thermal against the web over ten
minutes of heating; this has **not** been re-measured here.

## v1.1: observed in Home Assistant on the development installation (21 Dec 2026)

Read from the live Home Assistant running integration 0.2.0 with the web part
on, 10:47–14:40, through two heating runs, one hot water run and standby.
Nothing was written. The unit identifies as a Bösch WANDA 10 on the x-center.

### Which storage module runs what

| Register | Unit 50 | Unit 51 | Conclusion |
| --- | --- | --- | --- |
| 100 hot water actual | 0.0 °C | 48.0 °C | **confirmed**: unit 51 runs the tank, unit 50 none |
| 101 hot water setpoint | 0.0 °C | 48.0 °C | as above |
| 102 / 104 constant / one-shot setpoint | 48.0 / 50.0 | 48.0 / 50.0 | stored defaults on both, so they say nothing about use |
| 151 heating circuit actual | 29.7 °C | 0.0 °C | **confirmed**: unit 50 runs the circuit, unit 51 none |
| 150 heating circuit status | heating | off | as above |
| 255 averaged outdoor temperature | 6.2 °C | 0.0 °C | unit 51 has no outdoor input; 0.0 there is not a reading |
| 254 module outdoor temperature | 6.7 °C | 0.0 °C | as above |

A block a module does not use reads exactly 0 °C. The integration now creates
hot water entities only where register 100 reads non-zero and circuit entities
only where register 151 does. On the Bösch "Hydrobox" in the makerwolf source
one module (50) carries both; that layout follows the same rule but is
**unverified** here.

### Web datapoints

| Datapoint | Observed | Status |
| --- | --- | --- |
| `HeatingCircuit_HeatingWaterMode` | 0 (curve) all day | **confirmed** |
| `HeatingCircuit_HeatingCurve` | 35.9 / 34.8 / 33.7 / 32.6 / 31.4 / 30.1 / 28.7 / 27.2 / 25.0 °C at −20…+20 °C | **confirmed** (matches the web UI's curve shape; not compared point by point) |
| `HeatingCircuit_MixerPosition` | 61–68 % | **confirmed** |
| `HeatingCircuit_FixedSetpointHeating` | 0.0 | **confirmed readable** (curve mode, so unused) |
| `HP_Aussentemperatur_Saison` | rose from 1.30 to 1.83 °C over four hours while the outdoor temperature was 6–7 °C | **confirmed readable**; a slow long-term average |
| `EcoIDU_ErrorSetpointHeating` | 27.0 °C, constant | **readable**; its meaning (heating store setpoint while the heat pump is faulted) is **unverified**, no fault occurred |
| `GlobalAlarmFlag` | 0 (none) | value 0 **confirmed**; 1–3 **unverified** |
| `EcoODU_CompressorBlockState` | never decoded: the entity stayed unknown through compressor starts and stops | **unverified**. The controller sends no value the client decodes as 0–9. Integration 0.2.x did not log the raw value; from v1.1 it is logged once and shown in the diagnostics download |
| `EcoODU_Link_Druck_Flowmeter_Ladekreis` | 0.0 all day | **unverified**; a filled system is never at 0 bar, so v1.1 treats 0 as no reading |
| electrical / thermal power | not observed in Home Assistant (high-resolution option off) | probe values above stand |

**Which outdoor temperature drives the heating curve.** At 14:40 the circuit
setpoint (register 152) was 29.7 °C. The curve gives 29.76 °C at the averaged
outdoor temperature of 6.2 °C (register 255), 29.6 °C at the current 6.7 °C,
and 30.9 °C at the season value of 1.83 °C. So the curve follows the averaged
outdoor temperature, not `HP_Aussentemperatur_Saison`, which only decides the
season changeover. Inferred from one reading; **unverified** across a range.

## Web discovery on the development installation (22 Dec 2026)

Listed by `script/web_discover.py`, run once in the evening with the heat pump in
standby. Read-only.

- **The heat pump is an x-change dynamic pro**: it reports `Rubin_*` names,
  firmware 3.8.4, on x-center 1.6.5.44. This **corrects** the note above that the
  unit identifies as a Bösch WANDA 10.
- `EcoODU_CompressorBlockState` and `EcoODU_Link_Druck_Flowmeter_Ladekreis` are
  **not listed**: they belong to the WANDA. The block reasons are separate flags
  here. All were clear except "geringe EQ Temperatur (Kühlen)", with cooling not
  allowed, so flags for cooling are not taken as a block. No heating flag has
  been seen set: **unverified**.
- `HeatingCircuit_HeatingCurve` and `CoolingCurve` are not listed either, yet
  they read fine. Not being listed does not prove a datapoint is missing.
- A fresh water station (type 104, address 1) is on the web interface only. Its
  heat meter read 7745 kWh, and unfitted inputs read -3276.7 °C.
- `DH_SmartGridState` read 2 with both inputs off. The meaning of the other
  values comes from two other projects: **unverified**.
