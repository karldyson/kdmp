# Author: Karl Dyson https://karld.blog
#
# Licensed under the Apache License, Version 2.0 (the "License");
# you may not use this file except in compliance with the License.
# You may obtain a copy of the License at
#
#     http://www.apache.org/licenses/LICENSE-2.0
#
# See the LICENSE file for the full text of the license.

"""UDP senders: multicast to a group, or unicast to one host.

    from kdmp.net.udp import Multicast, Unicast
    senders = [Multicast("239.0.0.1", 11235), Unicast("192.0.2.10", 11235)]
    for s in senders:
        s.send(b'{"type": "reading", ...}')

- Addresses must be IP addresses, IPv4 or IPv6. Hostnames are refused,
  so a send never waits on a DNS lookup.
- IPv6 is used only if the board supports it (``socket.AF_INET6``).
- A bad address raises ValueError when the sender is created, so the
  caller can log it and skip that destination.
- ``send()`` never raises: a failure is logged and it returns False.
  Each send opens a socket and always closes it afterwards.
"""

import socket
from kdmp import log as _logmod
from kdmp.log import err as _err

_HEX = "0123456789abcdefABCDEF"


def _is_ipv4(addr):
	parts = addr.split(".")
	if len(parts) != 4:
		return False
	for p in parts:
		if not p.isdigit() or len(p) > 3 or int(p) > 255:
			return False
	return True


def _is_ipv6(addr):
	"""A plain IPv6 address: hex groups and colons, at most one '::'.
	Zone IDs (fe80::1%wlan0) and embedded IPv4 aren't accepted."""
	if addr.count("::") > 1 or ":::" in addr:
		return False
	if "::" in addr:
		head, tail = addr.split("::")
		groups = (head.split(":") if head else []) + (tail.split(":") if tail else [])
		if len(groups) > 7:
			return False
	else:
		groups = addr.split(":")
		if len(groups) != 8:
			return False
	for g in groups:
		if not 1 <= len(g) <= 4:
			return False
		for c in g:
			if c not in _HEX:
				return False
	return True


def address_family(addr):
	"""socket.AF_INET or socket.AF_INET6 for an IP address string.
	Raises ValueError for a hostname, a bad address, or IPv6 on a board
	without it."""
	if not isinstance(addr, str) or not addr:
		raise ValueError("%r isn't an IP address" % (addr,))
	if _is_ipv4(addr):
		return socket.AF_INET
	if ":" in addr:
		if not _is_ipv6(addr):
			raise ValueError("%r isn't a valid IPv6 address" % addr)
		if not hasattr(socket, "AF_INET6"):
			raise ValueError("%r is IPv6, which this board doesn't support" % addr)
		return socket.AF_INET6
	raise ValueError("%r isn't an IP address (hostnames aren't supported)" % addr)


class _Sender:
	kind = "udp"

	def __init__(self, addr, port, log=None):
		self.family = address_family(addr)
		if not isinstance(port, int) or not 1 <= port <= 65535:
			raise ValueError("port %r isn't between 1 and 65535" % (port,))
		self.addr = addr
		self.port = port
		self.log = log if log is not None else _logmod.get("udp")

	def describe(self):
		"""e.g. "multicast 239.0.0.1:11235" or "unicast [2001:db8::1]:11235"."""
		if self.family == socket.AF_INET:
			return "%s %s:%d" % (self.kind, self.addr, self.port)
		return "%s [%s]:%d" % (self.kind, self.addr, self.port)

	def _prepare(self, sock):
		pass

	def send(self, data):
		"""Send one datagram (bytes or str). Returns True or False; never raises."""
		sock = None
		try:
			if isinstance(data, str):
				data = data.encode()
			sock = socket.socket(self.family, socket.SOCK_DGRAM)
			if self.family != socket.AF_INET:
				# MicroPython 1.29 on the Pico W: an unbound IPv6 socket
				# rejects every send with EINVAL; binding to :: fixes it.
				sock.bind(("::", 0))
			self._prepare(sock)
			sock.sendto(data, (self.addr, self.port))
			self.log.debug("sent to %s: %s", self.describe(), data)
			return True
		except Exception as e:
			self.log.warning("send to %s failed: %s", self.describe(), _err(e))
			return False
		finally:
			if sock is not None:
				try:
					sock.close()
				except Exception:
					pass


class Multicast(_Sender):
	"""Send to a multicast group: 224.0.0.0-239.255.255.255, or ff00::/8.
	``ttl`` (default 1: this network only) applies to IPv4. The board
	can't set the IPv6 hop limit, so it's ignored there."""
	kind = "multicast"

	def __init__(self, group, port, ttl=1, log=None):
		super().__init__(group, port, log)
		if self.family == socket.AF_INET:
			first = int(group.split(".")[0])
			if not 224 <= first <= 239:
				raise ValueError("%r isn't a multicast group (224.0.0.0-239.255.255.255)" % group)
		elif not group.lower().startswith("ff"):
			raise ValueError("%r isn't an IPv6 multicast group (ff00::/8)" % group)
		self.ttl = ttl
		if self.family != socket.AF_INET and ttl != 1:
			self.log.info("%s: ttl is ignored for IPv6 multicast", self.describe())

	def _prepare(self, sock):
		if self.family == socket.AF_INET and hasattr(socket, "IP_MULTICAST_TTL"):
			sock.setsockopt(socket.IPPROTO_IP, socket.IP_MULTICAST_TTL, self.ttl)


class Unicast(_Sender):
	"""Send to one host, by IP address."""
	kind = "unicast"

	def __init__(self, host, port, log=None):
		super().__init__(host, port, log)
