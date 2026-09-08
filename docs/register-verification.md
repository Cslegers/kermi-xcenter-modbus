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
