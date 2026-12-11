# kdmp — Claude Context

Reusable, board-agnostic MicroPython package (Pico/Pico 2 W, ESP32-S3, ...). Consumed by projects as a git submodule mounted at `kdmp/`; the repo root *is* the package (`import kdmp.sensors.sht3x`). It covers logging, sensor drivers and networking (Wi-Fi and UDP sending).

## Background: itk_pico
The author's projects were originally built on itk_pico, Eugene Tkachenko's MicroPython framework for the Pico (https://www.youtube.com/@itkacher). The author's copy is at https://github.com/karldyson/itk_pico. With thanks to Eugene: itk_pico was the inspiration and the starting point for these projects.

The author is moving to kdmp for two reasons of their own:
- **Broader hardware:** kdmp has to run on boards other than the Pico, such as the ESP32-S3.
- **Architectural control:** the author wants to set their own conventions, such as the caller passing in pins and buses, a common sensor-reading interface, levelled logging, etc.

This is about the author's own needs and design choices. It says nothing about the quality of itk_pico. Code is migrated by clean rewrite. Any code copied from itk_pico keeps its Apache 2.0 notice and attribution.

Edits happen in a standalone clone of this repo, never in a consuming project's submodule checkout: change, commit and push here, then bump the submodule pointer in the consuming project.

## Rules
- Never create `machine.Pin`/`machine.I2C` etc. inside the package — callers pass them in. No board-specific assumptions.
- Never import `itk_pico`.
- Log via `kdmp.log.get("<name>")` with `%`-style args (lazy formatting); drivers accept an optional `log=` override.
- Sensor drivers subclass `kdmp.sensors.base.SensorDriver`: `ids()` → list of ID strings, `read()` → list of reading dicts; `read()` never raises, omits unmeasured quantities and failed sensors. Each driver sets the class attribute `quantities` to the tuple of quantity names it measures (`temperature`, `humidity`, `co2`).
- A driver reports what happened to a sensor (stalls, recoveries) by queueing events with `self._event(event, sensor_id, **fields)`. Callers drain them with `events()` after each `read()`. The queue is capped at 16. Keep event fields to JSON-friendly types (str, int, bool, None), because callers send them as packets.
- `kdmp.log` can also write to a file (`set_file()`). Only warnings and above, plus `record()` lines, go to it, so normal running doesn't wear the flash. Use `record()` for evidence that must survive whatever the log level, such as a sensor's setup results. Keep it to about one line per event, not one per step.
- Shared helpers live in `sensors/base.py` (`crc8` for Sensirion parts, `sleep_ms`, `position_id`); don't duplicate them in drivers.
- Keep waits inside a driver short so callers can keep feeding a hardware watchdog: each sleep ≤500 ms, and about 1 s at most per `read()` call.
- Name files after a sensor only when dedicated to it.
- Keep code importable under CPython too where cheap (guarded `time.sleep_ms`/`ticks_ms`) so it can be syntax/unit-checked on a host.
- Tabs for indentation (matches consuming projects).
- Turn an exception into log text with `kdmp.log.err(e)`. Some MicroPython errors have no message and would otherwise log as a blank.

## Networking rules (`kdmp.net`)
- Never wait on the network without a time limit. `WiFi.connect()` always gives up after `timeout` seconds and feeds the caller's watchdog while it waits. Don't add a wait that could run past the watchdog without feeding it.
- Find Wi-Fi failure codes by name from whichever `network.STAT_*` constants the board has. Never assume "below 0 means failed": that's only true on the Pico.
- `send()` never raises. It logs a failure and returns False, and always closes its socket.
- Destinations are IP addresses only, never hostnames, so a send never waits on DNS. IPv6 is used only if `socket.AF_INET6` exists.
- On MicroPython 1.29 (Pico 2 W) an IPv6 UDP socket must be bound to `::` before `sendto`, or every send fails with `EINVAL`. The board has no IPv6 socket options, so the IPv6 multicast hop limit can't be set.
- The board's `getaddrinfo` labels IPv6 addresses as IPv4. Don't use it to decide an address's type.

## DS18B20 notes
- The caller passes an `onewire.OneWire` object. The driver uses MicroPython's built-in `ds18x20` module, imported inside `__init__` so the file still loads under CPython.
- IDs are the ROM code as 16 lowercase hex digits. That's the same format itk_pico used, so consuming projects' `SENSOR` keys still match. Don't change it.
- `read()` starts one conversion for the whole bus, then waits 750 ms (500 + 250). Never convert per probe.
- 85.0 °C is the probe's power-on value, so it counts as a failed reading. An all-zero scratchpad passes the CRC check but means nothing answered, so it's rejected too.

## SCD4x gotchas
- While periodic measurement is running, send **only** `read_measurement`, `get_data_ready_status`, `stop_periodic_measurement` or the ambient-pressure commands. Anything else is undefined (it looked like resets in testing). Stop first (500 ms) for everything else.
- Never send a command while the previous one is still executing; respect each command's wait time.
- Never run `perform_self_test` (10 s) in the driver; it would trip a caller's watchdog.
- Don't call `persist_settings`: offset/altitude are written to RAM at each init.
- A sensor can drop out of periodic measurement and then answer "data not ready" for ever, with no I2C error. Never treat "not ready" as harmless indefinitely: the driver counts trouble by **time without a good reading** (`stall_timeout_s`, default 15 s, over at least 2 bad reads), not by exceptions. Stalls, NACKs and CRC errors share one recovery ladder: restart, restart, `reinit`, `power_down`/`wake_up` (SCD41/43 only), then the deepest step again with gaps doubling from 1 min to 1 hour. Each step is a warning and an event.
- `reinit` (0x3646) and `power_down` (0x36E0) are idle-only, so stop first. The sensor never ACKs `wake_up` (0x36F6); confirm it woke by reading the serial number. Timings: reinit 30 ms plus 30 ms soft-reset time, wake_up 30 ms (datasheet v1.7, April 2025). Measured on a Pico 2 W, a whole attempt takes about 520 ms (restart) to 615 ms (reinit), plus the log-file write. The datasheets from before 2023 give older, wrong timings; don't use them.
- A sensor in an odd state may NACK everything until fully power-cycled; a soft reset doesn't power it down. If the whole ladder fails, the driver logs an error saying so.
- The data-ready word reads `0x8000` while measuring between readings, and `0x0000` after a sensor dropped out. That's seen in testing; bit 15 isn't documented. Log it as it is, and never base logic on it.

## Machine-specific notes (private, not committed)

@~/.claude/local/kdmp.md
