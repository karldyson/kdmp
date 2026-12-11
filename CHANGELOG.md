# Changelog

All notable changes to kdmp.

Releases are tagged `vX.Y.Z`. Below 1.0.0, a minor version can change the API. Consuming projects pin kdmp by submodule commit, which should be a tagged release.

## [0.5.0] - 2026-12-11

### Fixed
- **SCD4x: a sensor that stops measuring is now detected and recovered.** Before, if the sensor dropped out of periodic measurement, the driver got "no new data" for ever. It treated that as normal, never re-initialised, and logged nothing above debug. Now, no good reading for longer than `stall_timeout_s` (default 15 s) counts as trouble, the same as NACKs and CRC errors. Each recovery attempt goes one step further: restart, restart, `reinit`, then `power_down`/`wake_up` (SCD41/43 only). After that it repeats the deepest step, with gaps doubling from 1 minute up to 1 hour. Each step is logged at warning, with the raw data-ready status word and the seconds since the last data.

### Added
- `SensorDriver.events()`: what happened to a sensor since the last call, as a list of dicts. The SCD4x driver reports `stall`, `attempt`, `failed` and `recovered`. The list is capped at 16 events.
- `kdmp.log.set_file()`: also write warnings and errors to a file on flash. The file is opened and closed for each line, and rotated to `.1` at about 8 KB.
- `Logger.record()`: a line that always goes to the log file, whatever the level. The SCD4x driver uses it to record each setup step's result at boot and at every recovery attempt.
- SCD4x: new `stall_timeout_s=` argument.

### Changed
- SCD4x: the old rule ("re-init after 3 failed reads, then every 10th") is replaced by the time-based rule above. A read failure is now warned once per run of failures, not on every read.
- SCD4x: the setup results (stop, serial, variant, offset, altitude, start) are now one `record()` line, instead of separate info and debug lines.

## [0.4.0] - 2026-12-09

### Added
- `kdmp.net.wifi.WiFi`: Wi-Fi connect and reconnect. It replaces itk_pico's `wifi.py` and keeps its protections:
  - every connect gives up after `timeout` seconds;
  - it feeds the caller's watchdog while waiting;
  - it backs off after failed reconnects, up to 5 minutes.

  What's new:
  - failure codes are looked up by name, so it works on the ESP32 as well as the Pico;
  - it logs through `kdmp.log`;
  - the Wi-Fi interface is created when first used, not at import;
  - `ipv6()` gives the IPv6 addresses. They're logged at connect, and again whenever they change, since IPv6 addresses often arrive a few seconds after connecting.
- `kdmp.net.udp`: `Multicast` and `Unicast` UDP senders, over IPv4 or IPv6.
  - Destinations must be IP addresses, so a send never waits on DNS.
  - Bad settings raise `ValueError` when the sender is created.
  - `send()` never raises, and always closes its socket.
- `kdmp.log.err(e)`: an exception as log text, e.g. `OSError: 110`. It gives the error's name when there's no message.

### Changed
- The DS18B20 driver uses `kdmp.log.err` instead of its own copy. Its behaviour is unchanged.

## [0.3.0] - 2026-12-09

### Added
- `kdmp.sensors.ds18b20`: driver for DS18B20 temperature probes (also DS18S20 and DS1822) on a 1-Wire bus. It replaces itk_pico's `temperature.py`.
  - One driver covers every probe on a pin. IDs are the ROM code as 16 hex digits, the same format itk_pico used.
  - `read()` tells all the probes to measure at once and waits 750 ms. itk_pico waited 1 s for each probe in turn.
  - Failed readings (I/O error, CRC failure, empty reply, or the 85.0 °C power-on value) are retried once, then left out. The other probes still report.
  - If no probes are found, it doesn't raise. It searches the bus again every 10th read.

### Changed
- The driver wait rule is now "each sleep ≤ 500 ms, about 1 s at most per `read()`".

## [0.2.0] - 2026-11-25

### Added
- `kdmp.sensors.scd4x`: Sensirion SCD40/41/43 driver. Periodic measurement mode, non-blocking `read()` returning `co2` (int ppm), `temperature` and `humidity`. ID from the 48-bit serial, model from `get_sensor_variant`, optional `temperature_offset`/`altitude` written to RAM at init (never persisted), and self-healing re-init after repeated read failures.
- `SensorDriver.quantities`: class attribute listing the quantities a driver measures (`("temperature", "humidity")` for SHT3x).
- `co2` documented as a reading quantity.

### Changed
- `crc8` and `sleep_ms` moved from `sensors/sht3x.py` to `sensors/base.py` so Sensirion drivers share them. SHT3x behaviour is unchanged.

## [0.1.0] - 2026-11-20

Initial release.

- `kdmp.log`: levelled logger with lazy `%`-formatting.
- `kdmp.sensors.base`: `SensorDriver` interface (`ids()`, `read()`) and `position_id()`.
- `kdmp.sensors.sht3x`: Sensirion SHT30/31/35 temperature and humidity driver.

[0.5.0]: https://github.com/karldyson/kdmp/compare/v0.4.0...v0.5.0
[0.4.0]: https://github.com/karldyson/kdmp/compare/v0.3.0...v0.4.0
[0.3.0]: https://github.com/karldyson/kdmp/compare/v0.2.0...v0.3.0
[0.2.0]: https://github.com/karldyson/kdmp/compare/v0.1.0...v0.2.0
[0.1.0]: https://github.com/karldyson/kdmp/releases/tag/v0.1.0
