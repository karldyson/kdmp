# Changelog

All notable changes to kdmp.

Releases are tagged `vX.Y.Z`. Below 1.0.0, a minor version can change the API. Consuming projects pin kdmp by submodule commit, which should be a tagged release.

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

[0.3.0]: https://github.com/karldyson/kdmp/compare/v0.2.0...v0.3.0
[0.2.0]: https://github.com/karldyson/kdmp/compare/v0.1.0...v0.2.0
[0.1.0]: https://github.com/karldyson/kdmp/releases/tag/v0.1.0
