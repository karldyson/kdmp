# Author: Karl Dyson https://karld.blog
#
# Licensed under the Apache License, Version 2.0 (the "License");
# you may not use this file except in compliance with the License.
# You may obtain a copy of the License at
#
#     http://www.apache.org/licenses/LICENSE-2.0
#
# See the LICENSE file for the full text of the license.

"""Wi-Fi station connect and reconnect, with time limits and watchdog feeding.

    from kdmp.net.wifi import WiFi
    wifi = WiFi()
    while not wifi.connect(ssid, psk, timeout=30, wdt=wdt):
        ...                                  # retry later; never loop without a timeout
    # in the main loop:
    wifi.try_reconnect_if_lost(timeout=30, wdt=wdt)

Rules learned from units that hung in the field:
- A connect attempt always gives up after ``timeout`` seconds.
- While waiting, it feeds the caller's watchdog (``wdt``, may be None).
- After a failed reconnect, it backs off (10 s, 20 s, 40 s ... up to
  5 minutes) so a dead network doesn't hold up the caller's loop.

Failure codes are taken from whichever ``network.STAT_*`` names the
board has, so the same code works on the Pico W and the ESP32.
"""

import time
from kdmp import log as _logmod
from kdmp.log import err as _err

try:
	from time import ticks_ms, ticks_add, ticks_diff, sleep_ms
except ImportError:  # CPython, for host-side testing
	def ticks_ms():
		return int(time.monotonic() * 1000)

	def ticks_add(a, b):
		return a + b

	def ticks_diff(a, b):
		return a - b

	def sleep_ms(ms):
		time.sleep(ms / 1000)

_POLL_MS = 500                # how often to check while connecting
_NO_AP_RETRY_MS = 5000        # re-send connect this often while the network can't be found
_BACKOFF_MAX_S = 300
# Statuses that mean "this attempt has definitely failed". Not every board
# has every name: rp2 has the first two, the ESP32 has the last three.
_FAIL_NAMES = ("STAT_WRONG_PASSWORD", "STAT_CONNECT_FAIL", "STAT_ASSOC_FAIL", "STAT_HANDSHAKE_TIMEOUT", "STAT_AUTH_FAIL")


class WiFi:
	def __init__(self, log=None):
		self.log = log if log is not None else _logmod.get("wifi")
		self._wlan = None          # created on first use, not at import
		self._ssid = None
		self._psk = None
		self._fails = 0
		self._next_attempt = 0
		self._logged_v6 = []       # IPv6 addresses last logged

	def _iface(self):
		if self._wlan is None:
			import network
			self._wlan = network.WLAN(network.STA_IF)
			self._fail_codes = [getattr(network, n) for n in _FAIL_NAMES if hasattr(network, n)]
			self._no_ap = getattr(network, "STAT_NO_AP_FOUND", None)
			self._status_names = {}
			for n in dir(network):
				if n.startswith("STAT_"):
					self._status_names[getattr(network, n)] = n[5:].lower()
		return self._wlan

	def _status_text(self, status):
		return "%s (%s)" % (self._status_names.get(status, "unknown"), status)

	def _down(self):
		for fn in (self._wlan.disconnect, lambda: self._wlan.active(False)):
			try:
				fn()
			except Exception:
				pass

	def isconnected(self):
		return self._wlan is not None and self._wlan.isconnected()

	def connect(self, ssid, psk, timeout=30, wdt=None):
		"""Connect, giving up after ``timeout`` seconds. Returns True or False."""
		wlan = self._iface()
		self._ssid = ssid
		self._psk = psk
		try:
			wlan.active(True)
			wlan.connect(ssid, psk)
		except Exception as e:
			self.log.warning("Wi-Fi connect failed to start: %s", _err(e))
			self._down()
			return False

		start = ticks_ms()
		next_retry = _NO_AP_RETRY_MS
		while not wlan.isconnected():
			if wdt is not None:
				wdt.feed()
			status = wlan.status()
			if status in self._fail_codes:
				self.log.warning("Wi-Fi connect failed: %s", self._status_text(status))
				self._down()
				return False
			waited = ticks_diff(ticks_ms(), start)
			if waited >= timeout * 1000:
				self.log.warning("Wi-Fi connect timed out after %ss (status %s)", timeout, self._status_text(status))
				self._down()
				return False
			if status == self._no_ap and waited >= next_retry:
				next_retry += _NO_AP_RETRY_MS
				self.log.info("Wi-Fi network not found yet, trying again")
				try:
					wlan.connect(ssid, psk)
				except Exception as e:
					self.log.warning("Wi-Fi connect failed: %s", _err(e))
					self._down()
					return False
			self.log.debug("Connecting to Wi-Fi... %ds left", (timeout * 1000 - waited) // 1000)
			sleep_ms(_POLL_MS)

		self._fails = 0
		self._logged_v6 = self.ipv6()
		self.log.info("Wi-Fi connected: IPv4 %s; IPv6 %s", self.ip(), ", ".join(self._logged_v6) or "none")
		return True

	def try_reconnect_if_lost(self, timeout=30, wdt=None):
		"""Reconnect if the link has dropped, with backoff between failed
		attempts. Returns True if connected afterwards."""
		if self.isconnected():
			self._fails = 0
			# IPv6 addresses can arrive after connect (SLAAC takes a few
			# seconds), so log them again whenever they change.
			v6 = self.ipv6()
			if v6 != self._logged_v6:
				self._logged_v6 = v6
				self.log.info("Wi-Fi IPv6 addresses now: %s", ", ".join(v6) or "none")
			return True
		if self._ssid is None:
			self.log.warning("Wi-Fi reconnect: connect() was never called")
			return False
		if self._fails and ticks_diff(self._next_attempt, ticks_ms()) > 0:
			return False

		self.log.warning("Wi-Fi connection lost, reconnecting")
		self._down()
		if self.connect(self._ssid, self._psk, timeout=timeout, wdt=wdt):
			return True

		self._fails += 1
		backoff = min(_BACKOFF_MAX_S, 5 * 2 ** min(self._fails, 6))
		self._next_attempt = ticks_add(ticks_ms(), backoff * 1000)
		self.log.warning("Wi-Fi reconnect failed (%d in a row); next attempt in %ds", self._fails, backoff)
		return False

	def ip(self):
		"""The IPv4 address, or None."""
		if not self.isconnected():
			return None
		try:
			return self._wlan.ipconfig("addr4")[0]
		except Exception:
			try:
				return self._wlan.ifconfig()[0]   # older MicroPython
			except Exception:
				return None

	def ipv6(self):
		"""The IPv6 addresses (global and link-local), lower case. [] if none or unsupported."""
		if not self.isconnected():
			return []
		try:
			return [a[0].lower() for a in self._wlan.ipconfig("addr6")]
		except Exception:
			return []

	def mac(self):
		"""The MAC address as aa:bb:cc:dd:ee:ff."""
		mac = self._iface().config("mac")
		return ":".join("%02x" % b for b in mac)
