# kdmp

Reusable MicroPython helpers that don't depend on a particular board. They are meant to run on the Raspberry Pi Pico / Pico 2 W, ESP32 and similar boards. This repo is designed to be included in projects as a git submodule mounted at `kdmp/`, so the code imports as `kdmp.<module>`.

## Contents

| Module | Purpose |
|---|---|
| `kdmp.log` | Levelled logger (`debug`/`info`/`warning`/`error`/`off`) with lazy formatting |
| `kdmp.sensors.base` | The driver interface that every sensor implements, plus shared helpers |
| `kdmp.sensors.sht3x` | Sensirion SHT30/31/35 temperature and humidity sensors over I2C |
| `kdmp.sensors.scd4x` | Sensirion SCD40/41/43 CO2 sensors (with their own temperature and humidity) over I2C |
| `kdmp.sensors.ds18b20` | DS18B20 temperature probes (also DS18S20 and DS1822) on a 1-Wire bus |
| `kdmp.net.wifi` | Wi-Fi connect and reconnect, always with a time limit, feeding a watchdog while it waits |
| `kdmp.net.udp` | UDP senders: `Multicast` to a group, `Unicast` to one host, over IPv4 or IPv6 |

## Rules

- **No board assumptions.** Drivers take `machine.I2C` / `machine.Pin` objects from the caller and never create pins or buses themselves.
- Log through `kdmp.log`, never through `print` directly. Drivers also accept a `log=` override.
- A file is named after a sensor only if it handles that sensor alone. Generic code gets a generic name.

## Logging

```python
from kdmp import log
log.set_level("debug")      # "info" (default), "warning", "error", "off"
_log = log.get("main")
_log.debug("raw=%s", raw)   # formatted only if debug is enabled
```

Use `"debug"` when a console is attached. Use `"warning"` or `"off"` in production. With no USB host attached, output is discarded, but formatting it still costs CPU time and allocations.

## Sensor interface

```python
drv.ids()   # ["20e80802"]  physical IDs found at init
drv.read()  # [{"sensor": "20e80802", "model": "sht30", "temperature": 20.92, "humidity": 49.9}]
```

- Quantities: `temperature` (°C, float), `humidity` (%RH, float), `co2` (ppm, int).
- `drv.quantities` is a tuple of the quantities the driver measures, e.g. `("temperature", "humidity")`. It's a class attribute, so callers can see what a sensor provides before reading it.
- `read()` returns one reading per physical sensor. A single driver can cover several sensors, for example a 1-Wire bus.
- Quantities a sensor doesn't measure are left out of its reading. They are never `None`.
- A sensor that fails to read is left out of the list.
- `read()` never raises an exception.

### SHT3x

```python
from machine import I2C, Pin
from kdmp.sensors.sht3x import SHT3x
sht = SHT3x(I2C(1, sda=Pin(26), scl=Pin(27), freq=100000), addr=0x44, bus=1)
```

- **ID:** the sensor's 32-bit serial number (command `0x3682`, CRC-checked), formatted as 8 hex digits. If the serial can't be read, the ID falls back to `<board unique_id>-i2c<bus>-<addr>`. That fallback identifies the position on the board, not the probe itself.
- **Reading:** single-shot, high repeatability. The driver retries once on an I/O error or CRC failure, then skips that reading.

### SCD4x

```python
from machine import I2C, Pin
from kdmp.sensors.scd4x import SCD4x
scd = SCD4x(I2C(0, sda=Pin(4), scl=Pin(5), freq=100000), addr=0x62, bus=0)
scd.read()  # [{"sensor": "1cab65073b57", "model": "scd41", "co2": 465, "temperature": 23.15, "humidity": 38.8}]
```

- **ID:** the sensor's 48-bit serial number (command `0x3682`, CRC-checked), formatted as 12 hex digits. Falls back to the position ID, as for SHT3x.
- **Model:** the `model=` argument if given, otherwise read from the sensor (`get_sensor_variant`: `scd40`, `scd41` or `scd43`), otherwise `scd4x`. Older sensor firmware doesn't support the variant command.
- **Periodic mode:** started at init, giving a new reading about every 5 s. `read()` never blocks. It returns `[]` when there's no new data yet, which is normal on the first call after init. Call it no more often than every ~5 s if you want a reading every time.
- **Optional settings:** `temperature_offset=` (°C, ≥ 0, subtracted from the sensor's temperature; this replaces the sensor's built-in offset) and `altitude=` (metres above sea level). They're written to the sensor's RAM on every init and **never persisted**, so the caller's config stays the source of truth and the EEPROM isn't worn.
- **Self-healing:** after 3 failed reads in a row (I/O error or CRC failure) the driver re-runs its init. If that fails it logs an error and retries every 10th read. A sensor left in a bad state may need a **full power cycle**: a MicroPython soft reset doesn't remove its power.
- **Temperature:** in periodic mode it has been seen reading about 4 °C higher than single-shot on the same sensor, probably from self-heating or a nearby board. Prefer another sensor for room temperature unless you've calibrated it.
- Init takes about 500 ms (it has to stop periodic measurement first). The self-test command (10 s) is never used.

### DS18B20

```python
from machine import Pin
from onewire import OneWire
from kdmp.sensors.ds18b20 import DS18B20
probes = DS18B20(OneWire(Pin(15)))
probes.read()  # [{"sensor": "28ff641e8016043c", "model": "ds18b20", "temperature": 21.4375}, ...]
```

- **One driver per bus.** It finds every probe on the pin at init, and `read()` returns one reading for each.
- **ID:** the probe's 64-bit ROM code, as 16 hex digits.
- **Model:** from the ROM code's first byte: `ds18b20`, `ds18s20` or `ds1822`.
- **Reading:** `read()` tells every probe to measure at once, waits 750 ms (the time a 12-bit reading takes), then collects the results. So it takes about 0.75 s however many probes there are.
- **Bad readings are left out:**
  - On an I/O error, CRC failure or empty reply, the driver tries that probe once more, then skips it.
  - 85.0 °C is the value a probe holds before it has measured anything, for example just after it lost power, so it's skipped too. A real 85 °C would be skipped as well.
  - The other probes still report.
- **No probes found:** `read()` returns `[]` and searches the bus again every 10th call, so a probe plugged in later is picked up without a reboot.
- **Wiring:** each probe needs its own power wire (VDD). Parasite power (two wires) isn't supported. The data line needs a pull-up resistor to 3.3 V, typically 4.7 kΩ.

## Networking

### Wi-Fi

```python
from kdmp.net.wifi import WiFi
wifi = WiFi()
while not wifi.connect(ssid, psk, timeout=30, wdt=wdt):   # wdt may be None
    time.sleep(5)
# then, once per main-loop pass:
wifi.try_reconnect_if_lost(timeout=30, wdt=wdt)
```

- **Always gives up.** `connect()` returns False after `timeout` seconds, and feeds the watchdog while it waits. A unit with no Wi-Fi keeps running instead of hanging.
- **Fails fast on a definite error,** such as a wrong password. If the network can't be found yet, it asks again every 5 seconds until the time is up.
- **Backs off after failed reconnects:** it waits 10 s, then 20 s, 40 s and so on, up to 5 minutes, before trying again. Calls in between return False straight away.
- **Works on the Pico W and the ESP32.** Their status codes differ, so failure codes are looked up by name.
- `ip()` gives the IPv4 address, `ipv6()` the IPv6 addresses, and `mac()` the MAC address. The addresses are logged when it connects. IPv6 addresses often arrive a few seconds later, so `try_reconnect_if_lost()` logs them again whenever they change.

### UDP senders

```python
from kdmp.net.udp import Multicast, Unicast
senders = [
    Multicast("239.0.0.1", 11235),           # ttl=1 by default: this network only
    Unicast("192.0.2.10", 11235),
    Unicast("2001:db8::10", 11235),          # IPv6 works too, where the board supports it
]
for s in senders:
    s.send('{"type": "reading", ...}')       # str or bytes; returns True or False
```

- **IP addresses only.** A hostname is refused, so a send never waits on a DNS lookup.
- **IPv6** works if the board supports it. The Pico 2 W does with MicroPython 1.29. On a board without it, an IPv6 address is refused.
- **Bad settings fail early.** A hostname, a mistyped address, a port outside 1–65535, or a multicast group that isn't a multicast address raises `ValueError` when you create the sender. Catch it, log it, and skip that destination.
- **`send()` never raises.** A failure is logged and returns False. Each send opens a socket and always closes it.
- **`ttl`** sets how many routers a multicast packet may cross. It only applies to IPv4; the board can't set it for IPv6.

## Acknowledgements

Many thanks to Eugene Tkachenko ([@itkacher](https://www.youtube.com/@itkacher)), whose `itk_pico` MicroPython framework inspired the projects this package grew out of and gave them their start. kdmp now exists to make my own architectural choices.

## License

Apache 2.0. See `LICENSE`.
