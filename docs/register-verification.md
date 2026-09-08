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

### The feed-in module serves exactly one register

Unit 2 answers address 1 and refuses 0 and 2-5. That matches what the
manufacturer's support desk described when enabling it:

> "ich habe für die Leistungsübermittlung zur PV-Modulation folgende Adresse
> freigegeben: Port 502 Geräteadresse 2 Adresse 1"

## Not yet confirmed

### Feed-in register scaling (unit 2, register 1)

Modelled as tenths of a watt, matching the manufacturer's Loxone template for
the comparable register on the heat pump (unit 40, register 301). Not verified:
the register read 0 while the heat pump was in standby and nothing was writing
to it, so there was no non-zero value to calibrate against.

To confirm on a live installation: write a known surplus, then read
`heat_pump.pv_modulation.power` and check the controller display agrees.

**Until this is confirmed, a value written here may be off by a factor of ten.**

### Photovoltaic power (unit 40, register 301) scaling

Same uncertainty and same reasoning: 1/10 per the Loxone template, read 0 in
standby. The manufacturer's own template is internally inconsistent here — it
declares 1/10 for reads of 301-303 and 1:1 for writes to the same registers —
and the read side of that has since been shown correct for 302/303, which is
why the read scaling is trusted over the write scaling.

### Operating hours (unit 40, registers 150-152)

Modelled as unsigned whole hours, scale 1. Two manufacturer sources agree: the
Loxone template maps them 1:1, and the guide documents the sibling counters on
the storage module as 0-65535 h.

The values read do not obviously support that:

| Register | Raw | As hours | If scaled 1/10 |
| --- | --- | --- | --- |
| 150 fan | 50179 | 50179 h (5.7 years continuous) | 5017.9 h |
| 151 storage loading pump | 59748 | 59748 h (6.8 years continuous) | 5974.8 h |
| 152 compressor | 49898 | 49898 h (5.7 years continuous) | 4989.8 h |

They are certainly **unsigned** — read as signed they are negative, which no
run time counter is. Whether they are whole hours is the open question: the
scaled column looks far more like a heat pump a few years old, but that is
plausibility, not evidence.

**To settle it:** read the operating hours off the x-center display and compare
against the raw values above.
