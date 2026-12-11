# Author: Karl Dyson https://karld.blog
#
# Licensed under the Apache License, Version 2.0 (the "License");
# you may not use this file except in compliance with the License.
# You may obtain a copy of the License at
#
#     http://www.apache.org/licenses/LICENSE-2.0
#
# See the LICENSE file for the full text of the license.

"""Sensirion SCD4x (SCD40/41/43) CO2 + temperature + humidity over I2C.

    from machine import I2C, Pin
    from kdmp.sensors.scd4x import SCD4x
    i2c = I2C(0, sda=Pin(4), scl=Pin(5), freq=100000)
    scd = SCD4x(i2c, addr=0x62, bus=0)
    scd.read()    # [{"sensor": "1cab65073b57", "model": "scd41", "co2": 465, "temperature": 23.15, "humidity": 38.8}]
    scd.events()  # [] normally; stall/recovery events otherwise

Runs in periodic measurement mode (a new reading every ~5 s), started at
init, so read() never blocks: it checks data-ready and returns [] when
there's nothing new yet (normal for the first call after init).

While periodic measurement is running the sensor only accepts
read_measurement, get_data_ready_status, stop_periodic_measurement and
the ambient-pressure commands; anything else is undefined behaviour.
Every other command here is sent only after stop_periodic_measurement.

Configured temperature offset / altitude are written to the sensor's RAM
at each init and never persisted, so config stays the source of truth
and the EEPROM isn't worn.

Stalls: a sensor can drop out of measuring (back to idle) and then
answer "no new data" for ever, without any I2C error. So "no good
reading for longer than ``stall_timeout_s``" counts as trouble, the same
as NACKs and CRC errors, and starts a recovery episode. Each attempt
goes one step further:

    attempt 1, 2   restart      stop, set up, start
    attempt 3      reinit       stop, reinit (reload EEPROM settings), set up, start
    attempt 4      power_down   stop, power_down, wake_up, set up, start (SCD41/43 only)
    later          the deepest step again, with gaps doubling from 1 min to 1 hour

Each episode is logged at WARNING and queued as events (see events()):
"stall", then "attempt" for each attempt, "failed" when an attempt's
timeout passes with no data, and "recovered" when data comes back.

Command codes and timings: SCD4x datasheet version 1.7 (April 2025).
"""

import time
from kdmp.log import err as _err
from kdmp.sensors.base import SensorDriver, position_id, crc8, sleep_ms

try:
	from time import ticks_ms, ticks_diff
except ImportError:  # CPython, for host-side testing
	def ticks_ms():
		return int(time.monotonic() * 1000)

	def ticks_diff(a, b):
		return a - b

_CMD_STOP_PERIODIC = 0x3F86
_CMD_START_PERIODIC = 0x21B1
_CMD_DATA_READY = 0xE4B8
_CMD_READ_MEASUREMENT = 0xEC05
_CMD_SERIAL = 0x3682
_CMD_VARIANT = 0x202F
_CMD_SET_TEMP_OFFSET = 0x241D
_CMD_SET_ALTITUDE = 0x2427
_CMD_REINIT = 0x3646        # idle only; reloads user settings from EEPROM
_CMD_POWER_DOWN = 0x36E0    # idle only; SCD41/43
_CMD_WAKE_UP = 0x36F6       # the sensor doesn't ACK this one

_STOP_WAIT_MS = 500
_CMD_WAIT_MS = 1
_REINIT_WAIT_MS = 60        # 30 ms command + 30 ms soft reset time
_WAKE_WAIT_MS = 30

# get_sensor_variant: top 4 bits of the word.
_VARIANTS = {0x0: "scd40", 0x1: "scd41", 0x5: "scd43"}
_HAS_POWER_DOWN = ("scd41", "scd43")

_MIN_BAD_READS = 2          # bad reads in a row before trouble counts
_LATER_GAP_S = 60           # first gap after the ladder; doubles each time
_MAX_GAP_S = 3600


class SCD4x(SensorDriver):
	quantities = ("co2", "temperature", "humidity")

	def __init__(self, i2c, addr=0x62, bus=None, model=None, log=None, temperature_offset=None,
			altitude=None, stall_timeout_s=15):
		self.model = model or "scd4x"
		super().__init__(log)
		self._i2c = i2c
		self._addr = addr
		self._bus = bus
		self._temperature_offset = temperature_offset
		self._altitude = altitude
		self._stall_ms = int(stall_timeout_s * 1000)
		self._serial = None
		self._variant = None
		self._running = False
		self._status = None       # last data-ready word, for log lines
		self._bad = 0             # bad reads in a row
		self._last_data = ticks_ms()   # last good reading, or last (re)start
		self._good_t = time.time()     # last good reading (or boot), for since_data_s
		self._attempt = 0         # recovery attempts in this episode (0: no episode)
		self._action = None       # last attempt's action
		self._unresolved = False  # last attempt not yet reported as failed
		self._attempts_total = 0  # since boot

		self._init("boot")

		if self._serial is not None:
			self._id = self._serial
		else:
			self._id = position_id(bus, addr)
			self.log.warning("SCD4x at 0x%02x: no serial, using position ID %s", addr, self._id)
		if model is None and self._variant is not None:
			self.model = self._variant
		self._ladder = ("restart", "restart", "reinit")
		if self.model in _HAS_POWER_DOWN:
			self._ladder += ("power_down",)
		self.log.info("SCD4x at 0x%02x: ID %s, model %s, %s", addr, self._id, self.model,
			"measuring" if self._running else "NOT measuring (will retry)")

	# --- low-level I2C -------------------------------------------------

	def _cmd(self, code, wait_ms=_CMD_WAIT_MS):
		self._i2c.writeto(self._addr, bytes([code >> 8, code & 0xFF]))
		sleep_ms(wait_ms)

	def _write_word(self, code, value, wait_ms=_CMD_WAIT_MS):
		w = bytes([value >> 8, value & 0xFF])
		self._i2c.writeto(self._addr, bytes([code >> 8, code & 0xFF]) + w + bytes([crc8(w)]))
		sleep_ms(wait_ms)

	def _read_words(self, n):
		"""n CRC-checked 16-bit words, or None if any CRC fails."""
		buf = self._i2c.readfrom(self._addr, n * 3)
		if len(buf) != n * 3:
			return None
		words = []
		for i in range(0, n * 3, 3):
			if crc8(buf[i:i + 2]) != buf[i + 2]:
				return None
			words.append((buf[i] << 8) | buf[i + 1])
		return words

	# --- init ----------------------------------------------------------

	def _init(self, why, step=None):
		"""Stop, optionally reinit or power-cycle (``step``), identify,
		configure and start periodic measurement.

		Safe to call at any time (stop_periodic is always allowed). Takes
		~0.5-0.7 s on a Pico 2 W (mostly the 500 ms stop wait). Writes one
		record() line with every step's outcome.
		Returns True if the step (if any) worked and measuring started.
		"""
		self._running = False
		ok = True
		steps = []

		try:
			self._cmd(_CMD_STOP_PERIODIC, _STOP_WAIT_MS)
			steps.append("stop_periodic ACK")
		except OSError:
			# NACK is normal if it was already idle; carry on
			steps.append("stop_periodic NACK")
			sleep_ms(_STOP_WAIT_MS)

		if step == "reinit":
			try:
				self._cmd(_CMD_REINIT, _REINIT_WAIT_MS)
				steps.append("reinit ACK")
			except OSError:
				steps.append("reinit NACK")
				ok = False
		elif step == "power_down":
			try:
				self._cmd(_CMD_POWER_DOWN)
				steps.append("power_down ACK")
			except OSError:
				steps.append("power_down NACK")
				ok = False
			try:
				self._cmd(_CMD_WAKE_UP, 0)
			except OSError:
				pass  # never ACKed; the serial read below shows if it woke
			sleep_ms(_WAKE_WAIT_MS)
			steps.append("wake_up sent")

		serial_ok = False
		try:
			self._cmd(_CMD_SERIAL)
			w = self._read_words(3)
			if w is None:
				steps.append("serial CRC mismatch")
			else:
				serial_ok = True
				serial = "%04x%04x%04x" % (w[0], w[1], w[2])
				steps.append("serial %s" % serial)
				if self._serial is None:
					self._serial = serial
		except OSError:
			steps.append("serial NACK")
		if step == "power_down" and not serial_ok:
			ok = False  # didn't wake up

		try:
			self._cmd(_CMD_VARIANT)
			w = self._read_words(1)
			if w is None:
				steps.append("variant CRC mismatch")
			else:
				self._variant = _VARIANTS.get(w[0] >> 12)
				steps.append("variant 0x%04x (%s)" % (w[0], self._variant))
		except OSError:
			# not supported by older sensor firmware
			steps.append("variant NACK")

		try:
			if self._temperature_offset is not None:
				word = round(self._temperature_offset * 65535 / 175)
				if 0 <= word <= 0xFFFF:
					self._write_word(_CMD_SET_TEMP_OFFSET, word)
					steps.append("offset %s C" % self._temperature_offset)
				else:
					self.log.warning("SCD4x temperature offset %s out of range, not set", self._temperature_offset)
			if self._altitude is not None:
				alt = int(self._altitude)
				if 0 <= alt <= 0xFFFF:
					self._write_word(_CMD_SET_ALTITUDE, alt)
					steps.append("altitude %s m" % alt)
				else:
					self.log.warning("SCD4x altitude %s out of range, not set", self._altitude)
		except OSError:
			steps.append("settings NACK")

		try:
			self._cmd(_CMD_START_PERIODIC)
			steps.append("start_periodic ACK")
			self._running = True
		except OSError:
			steps.append("start_periodic NACK")
			ok = False

		self._last_data = ticks_ms()  # the next reading is due ~5 s from now
		self.log.record("SCD4x at 0x%02x init (%s): %s", self._addr, why, "; ".join(steps))
		return ok

	# --- interface -----------------------------------------------------

	def ids(self):
		return [self._id]

	def _read_once(self):
		"""Returns a reading dict, "notready", or None on CRC failure. May raise OSError."""
		self._status = None
		self._cmd(_CMD_DATA_READY)
		w = self._read_words(1)
		if w is None:
			return None
		self._status = w[0]
		if not w[0] & 0x07FF:
			return "notready"
		self._cmd(_CMD_READ_MEASUREMENT)
		w = self._read_words(3)
		if w is None:
			return None
		return {
			"sensor": self._id,
			"model": self.model,
			"co2": w[0],
			"temperature": round(-45 + 175 * w[1] / 65535, 2),
			"humidity": round(100 * w[2] / 65535, 2),
		}

	def _status_text(self):
		return "0x%04x" % self._status if self._status is not None else "unknown"

	def _since_data_s(self):
		return int(time.time() - self._good_t)

	def _gap_ms(self, attempt):
		"""How long without data before attempt number ``attempt``."""
		if attempt <= len(self._ladder):
			return self._stall_ms
		return min(_MAX_GAP_S, _LATER_GAP_S * 2 ** (attempt - len(self._ladder) - 1)) * 1000

	def read(self):
		r = None
		error = None
		if self._running:
			try:
				r = self._read_once()
				if r is None:
					error = "CRC mismatch"
			except Exception as e:  # OSError (NACK) normally; read() must never raise
				error = _err(e)

		if isinstance(r, dict):
			self._good(r)
			return [r]

		# a bad read: not ready, an I2C error, or not measuring at all
		self._bad += 1
		if error is not None and self._bad == 1 and not self._attempt:
			self.log.warning("SCD4x %s read failed: %s", self._id, error)
		else:
			self.log.debug("SCD4x %s: no new data (%s, status %s)", self._id,
				error or ("not measuring" if not self._running else "not ready"), self._status_text())

		try:
			self._check_trouble()
		except Exception as e:  # read() must never raise
			self.log.error("SCD4x %s recovery error: %s", self._id, _err(e))
		return []

	def _good(self, r):
		if self._attempt:
			since = self._since_data_s()
			self.log.warning("SCD4x %s recovered after %d s; last action %s (attempt %d)",
				self._id, since, self._action, self._attempt)
			self._event("recovered", self._id, action=self._action, attempt=self._attempt,
				since_data_s=since, status=self._status_text())
		self._attempt = 0
		self._action = None
		self._unresolved = False
		self._bad = 0
		self._last_data = ticks_ms()
		self._good_t = time.time()
		self.log.debug("SCD4x %s: %d ppm %.2f C %.2f %%RH", self._id, r["co2"], r["temperature"], r["humidity"])

	def _check_trouble(self):
		waited = ticks_diff(ticks_ms(), self._last_data)
		if self._bad < _MIN_BAD_READS:
			return

		# the last attempt's timeout passed with no data
		if self._unresolved and waited > self._stall_ms:
			self._unresolved = False
			self.log.warning("SCD4x %s: %s (attempt %d) failed: no new data for %d s (status %s)",
				self._id, self._action, self._attempt, waited // 1000, self._status_text())
			self._event("failed", self._id, action=self._action, attempt=self._attempt,
				since_data_s=self._since_data_s(), status=self._status_text())

		if waited <= self._gap_ms(self._attempt + 1):
			return

		since = self._since_data_s()
		if not self._attempt:
			self.log.warning("SCD4x %s: no new data for %d s (status %s); starting recovery",
				self._id, since, self._status_text())
			self._event("stall", self._id, since_data_s=since, status=self._status_text())

		self._attempt += 1
		self._attempts_total += 1
		n = self._attempt
		action = self._ladder[min(n, len(self._ladder)) - 1]
		self._action = action
		status = self._status_text()
		self.log.warning("SCD4x %s: recovery attempt %d: %s (status %s, no data for %d s, %d attempts since boot)",
			self._id, n, action, status, since, self._attempts_total)
		t0 = ticks_ms()
		ok = self._init("attempt %d: %s" % (n, action), None if action == "restart" else action)
		took = ticks_diff(ticks_ms(), t0)
		self._bad = 0
		self._unresolved = True
		if not ok:
			self.log.error("SCD4x %s: %s didn't complete (took %d ms); a full power cycle may be needed "
				"(a soft reset does not remove its power)", self._id, action, took)
		else:
			self.log.debug("SCD4x %s: %s took %d ms", self._id, action, took)
		self._event("attempt", self._id, action=action, attempt=n, ok=ok, since_data_s=since,
			status=status, took_ms=took)
		if n == len(self._ladder) + 1:
			self.log.warning("SCD4x %s: every recovery step tried; repeating %s with growing gaps (up to %d s)",
				self._id, action, _MAX_GAP_S)
