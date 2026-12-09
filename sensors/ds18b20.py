# Author: Karl Dyson https://karld.blog
#
# Licensed under the Apache License, Version 2.0 (the "License");
# you may not use this file except in compliance with the License.
# You may obtain a copy of the License at
#
#     http://www.apache.org/licenses/LICENSE-2.0
#
# See the LICENSE file for the full text of the license.

"""Maxim DS18B20 (and DS18S20, DS1822) temperature probes on a 1-Wire bus.

    from machine import Pin
    from onewire import OneWire
    from kdmp.sensors.ds18b20 import DS18B20
    bus = DS18B20(OneWire(Pin(15)))
    bus.read()  # [{"sensor": "28ff641e8016043c", "model": "ds18b20", "temperature": 21.4375}, ...]

One driver covers every probe on the bus. read() starts a conversion on
all of them at once, waits 750 ms (two short sleeps, so a caller's
watchdog is never at risk), then reads each probe's scratchpad.

A probe whose reading fails (I/O error, CRC mismatch, an all-zero
scratchpad) is re-read once, then left out. 85.0 C is the value a probe
holds when no conversion has happened (e.g. it lost power), so it's
treated as a failed reading. A real 85 C would be dropped too.

If no probes are found, read() returns [] and searches the bus again
every 10th call, so a probe that is plugged in later is picked up
without a reboot.

Probes must be powered from VDD (3-wire). Parasite power isn't supported.
"""

from kdmp.sensors.base import SensorDriver, sleep_ms

_FAMILIES = {0x28: "ds18b20", 0x10: "ds18s20", 0x22: "ds1822"}
_CONVERT_WAIT_MS = (500, 250)   # 750 ms in total: the 12-bit conversion time
_POWER_ON_VALUE = 85.0          # scratchpad value before any conversion
_RESCAN_EVERY = 10              # reads between bus searches while no probe is known


def _err(e):
	"""An exception as text for the log. MicroPython's onewire raises
	OneWireError with no message, which would otherwise log as blank."""
	msg = str(e)
	return "%s: %s" % (type(e).__name__, msg) if msg else type(e).__name__


def rom_id(rom):
	"""A ROM code as 16 hex digits, e.g. "28ff641e8016043c"."""
	return "".join("%02x" % b for b in rom)


def temperature(family, buf):
	"""Degrees C from a 9-byte scratchpad (same maths as MicroPython's ds18x20)."""
	if family == 0x10:  # DS18S20: 9-bit value plus COUNT_REMAIN for extra resolution
		t = buf[0] >> 1
		if buf[1]:
			t -= 128
		return t - 0.25 + (buf[7] - buf[6]) / buf[7]
	t = buf[1] << 8 | buf[0]
	if t & 0x8000:
		t -= 0x10000
	return t / 16


class DS18B20(SensorDriver):
	model = "ds18b20"
	quantities = ("temperature",)

	def __init__(self, ow, log=None):
		super().__init__(log)
		import ds18x20   # MicroPython built-in; imported here so the file loads under CPython
		self._ds = ds18x20.DS18X20(ow)
		self._roms = []
		self._reads = 0
		self._scan()

	def _scan(self):
		try:
			roms = [bytes(r) for r in self._ds.scan() if r[0] in _FAMILIES]
		except Exception as e:  # ds18x20 raises plain Exception as well as OSError
			self.log.warning("1-Wire bus search failed: %s", _err(e))
			roms = []
		self._roms = roms
		if roms:
			for r in roms:
				self.log.info("Found %s %s", _FAMILIES[r[0]], rom_id(r))
		else:
			self.log.warning("No DS18B20 probes found; searching again every %d reads", _RESCAN_EVERY)

	def ids(self):
		return [rom_id(r) for r in self._roms]

	def _read_one(self, rom):
		"""One probe's temperature, or None after two failed attempts."""
		sid = rom_id(rom)
		for attempt in (1, 2):
			try:
				buf = self._ds.read_scratch(rom)
			except Exception as e:  # OSError, or Exception("CRC error")
				self.log.warning("%s read attempt %d: %s", sid, attempt, _err(e))
				continue
			if not any(buf):  # passes the CRC check, but means nothing answered
				self.log.warning("%s read attempt %d: empty scratchpad", sid, attempt)
				continue
			t = temperature(rom[0], buf)
			if t == _POWER_ON_VALUE:
				self.log.warning("%s: 85.0 C (no conversion happened), skipping", sid)
				return None
			return t
		self.log.error("%s: no valid reading, skipping", sid)
		return None

	def read(self):
		try:
			if not self._roms:
				self._reads += 1
				if self._reads % _RESCAN_EVERY:
					return []
				self._scan()
				if not self._roms:
					return []

			try:
				self._ds.convert_temp()   # every probe on the bus at once
			except Exception as e:
				self.log.error("1-Wire convert failed (no probe answered?): %s", _err(e))
				return []
			for ms in _CONVERT_WAIT_MS:
				sleep_ms(ms)

			readings = []
			for rom in self._roms:
				t = self._read_one(rom)
				if t is not None:
					self.log.debug("%s: %s C", rom_id(rom), t)
					readings.append({"sensor": rom_id(rom), "model": _FAMILIES[rom[0]], "temperature": t})
			return readings
		except Exception as e:  # read() must never raise
			self.log.error("DS18B20 read failed: %s", _err(e))
			return []
