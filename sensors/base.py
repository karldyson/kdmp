# Author: Karl Dyson https://karld.blog
#
# Licensed under the Apache License, Version 2.0 (the "License");
# you may not use this file except in compliance with the License.
# You may obtain a copy of the License at
#
#     http://www.apache.org/licenses/LICENSE-2.0
#
# See the LICENSE file for the full text of the license.

"""Generic sensor driver interface and shared helpers.

A driver instance may represent several physical sensors (e.g. a 1-Wire
bus with N probes), so:

- ``ids()`` returns the physical IDs (strings) found at init.
- ``read()`` returns a list of readings, one dict per physical sensor:

      {"sensor": "20e80802", "model": "sht30",
       "temperature": 20.92, "humidity": 49.9}

  Known quantities: ``temperature`` (C, float), ``humidity`` (%RH,
  float), ``co2`` (ppm, int). Quantities a sensor doesn't measure are
  left out (never None).
  A sensor whose reading failed is left out of the list.
- ``read()`` must never raise: log the problem and return what you have.
- ``quantities`` (class attribute) is a tuple of the quantity names the
  driver measures, so callers know what a sensor provides before any
  read (e.g. to check which sensor supplies which value).
- ``events()`` returns, and clears, what happened to the sensor since
  the last call (e.g. a stall and its recovery), one dict per event:

      {"event": "attempt", "sensor": "1cab65073b57", "model": "scd41",
       "action": "reinit", "attempt": 3, "ok": True, ...}

  Call it after each ``read()`` and pass the events on (e.g. as UDP
  packets). Most drivers have none. The list is capped, so a caller
  that never calls ``events()`` doesn't run out of memory.

Drivers take bus/pin objects from the caller and never create them.
"""

import time
from kdmp import log as _logmod

_MAX_EVENTS = 16


class SensorDriver:
	model = "unknown"
	quantities = ()

	def __init__(self, log=None):
		self.log = log if log is not None else _logmod.get(self.model)
		self._events = []

	def ids(self):
		return []

	def read(self):
		return []

	def events(self):
		"""Events since the last call (oldest first); clears the list."""
		ev = self._events
		self._events = []
		return ev

	def _event(self, event, sensor, **fields):
		"""Queue an event; the oldest is dropped when the list is full."""
		fields["event"] = event
		fields["sensor"] = sensor
		fields["model"] = self.model
		if len(self._events) >= _MAX_EVENTS:
			self._events.pop(0)
		self._events.append(fields)


def position_id(bus, addr):
	"""Fallback ID for a sensor that can't report a serial.

	NOTE: this identifies the *position* on this unit (board + bus +
	address), not the physical probe; swapping the probe keeps the ID.
	"""
	try:
		import machine
		import binascii
		board = binascii.hexlify(machine.unique_id()).decode()
	except Exception:
		board = "unknown"
	return "%s-i2c%s-%02x" % (board, bus, addr)


def sleep_ms(ms):
	"""time.sleep_ms on MicroPython, with a CPython fallback for host tests."""
	try:
		time.sleep_ms(ms)
	except AttributeError:  # CPython
		time.sleep(ms / 1000)


def crc8(data):
	"""Sensirion CRC-8 (SHT3x, SCD4x, ...): polynomial 0x31, init 0xFF."""
	crc = 0xFF
	for b in data:
		crc ^= b
		for _ in range(8):
			if crc & 0x80:
				crc = ((crc << 1) ^ 0x31) & 0xFF
			else:
				crc = (crc << 1) & 0xFF
	return crc
