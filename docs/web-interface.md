# What the web interface offers

Mapped on 22 Dec 2026 on x-center 1.6.5.44 with an x-change dynamic pro, from the
web interface's own scripts and read requests only. Nothing was written.

## Datapoint metadata

`Datapoint/GetConfigsByDeviceType` returns, next to the name and unit:

- `Category`: 0 is an actual value, 4 to 6 are alarm flags; the web interface
  never offers those for editing. 1 is a setpoint, 7 an alarm reset, 9 an offset.
- `UserLevelRead` and `UserLevelWrite`: editable when the login's level
  (`User/GetUserLevel`) is at least `UserLevelWrite`. A normal login had level 20.
- `MinValue`, `MaxValue`, `PossibleValues`. **A range of 0 to 0 means no range is
  given**, and some given ranges are not meaningful (0 to 20000 °C).
- `DisplayName` follows the language stored for the user (`User/GetLanguage`),
  which the web interface sets when opened in another language. Use config IDs.

The heating curve points are not in this list, so nothing declares their limits.

## Scenes

Scenes are the controller's own automations: a condition (weekly time program or a
comparison), datapoints to set, and a priority. They are checked every 15 to 20 s.
Two or more can cover the same datapoint. **Unverified:** whether a scene that is
already active overwrites a value written by another client, or only sets it when
it starts.

`System_IsPresent` (at home or away) is the condition of the scene "in absence".

## Writing

`Datapoint/WriteValues` with `DatapointValues: [{$type, DeviceId, DatapointConfigId,
Value}]`, where `$type` is the one `Datapoint/ReadValues` returns for the datapoint.
**`UserLevelWrite` does not mean something is a setting**: status values are marked
writable too. The library therefore writes only the list in `web_controls.py`, and
only with `XCenterWebClient(..., allow_writes=True)`. It then reads the value back.

Tried on the development installation on 22 Dec 2026 with the minimum circulation
temperature (35, 36 and back to 35 °C): taken and reported at once. The other
settings use the same request but have not been written there yet.

Settings that trigger something, such as the alarm reset, are switched off again
after a few seconds if the controller has not done so. Whether it does is not known.

Turning scenes on and off is left out: the web interface does it by sending the scene's settings back.

## Statistics

`Statistic/GetStatisticEx` with `DeviceId`, `ConfigId`, `FromUtc`, `ToUtc` and
`Period` returns `Average`, `Sum`, `Min` and `Max` per interval. Period 1 is
hourly, 2 and 3 were both daily, 4 monthly. For a power in kW `Sum` is the average
times the hours covered, so energy in kWh. Kept since commissioning, without gaps
over three years on this unit. The current hour is not final.

## Never use

`System/*` (write, restore, execute command, network, restart), `User/*` changes,
`Device/*` changes, licences, and the software update page.

## How much to read

On the development installation the controller reported its outdoor sensor as
offline about 25 times in nine hours, and gave no values for the fresh water
station in about one reading in twelve, once every listed value was read every
30 seconds. Its alarm history shows no such alarm in the six months before. The
three basic requests alone ran for 35 hours without one.

Read every 10 minutes instead, the station answered every time, and there were
4 alarms in 11 hours. Each was seen within about a minute after a reading of the
station, so that is most likely what causes them. `XCenterWeb` therefore takes
an interval for the extra values and one for the fresh water station, can leave
out values nobody uses, and with `read_station=False` leaves the station alone.
