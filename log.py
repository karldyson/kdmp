# Author: Karl Dyson https://karld.blog
#
# Licensed under the Apache License, Version 2.0 (the "License");
# you may not use this file except in compliance with the License.
# You may obtain a copy of the License at
#
#     http://www.apache.org/licenses/LICENSE-2.0
#
# See the LICENSE file for the full text of the license.

"""Small levelled logger.

    from kdmp import log
    log.set_level("debug")          # or "info", "warning", "error", "off"
    _log = log.get("main")
    _log.info("reading %s = %.2f", sensor_id, value)

Prefer passing arguments (``_log.debug("t=%s", t)``) over f-strings:
the ``%`` formatting only happens when the level is enabled, so a
disabled debug line costs almost nothing. An f-string is always built
by the caller, even if the line is then dropped.

The level and the output function are global to the module, so one
``set_level()`` call at boot controls every logger.

Optional log file, for evidence when nobody is watching the console:

    log.set_file("/log.txt")        # WARNING and above, ~8 KB, then rotate
    _log.record("boot: firmware %s", version)   # always to the file

- Only lines at the file's level (WARNING by default) and ``record()``
  lines are written, so normal running doesn't wear the flash.
- Each line opens, appends and closes the file, so a crash or power cut
  can't leave it open or corrupt.
- When the file would grow past ``max_bytes`` it's renamed to the
  ``.1`` name (``/log.txt`` -> ``/log.1.txt``), replacing the old one,
  and a new file is started.
- A file error is ignored: logging never takes the caller down.
"""

import os

try:
	from time import ticks_ms
except ImportError:  # CPython, for host-side testing
	from time import monotonic as _mono

	def ticks_ms():
		return int(_mono() * 1000)

DEBUG = 10
INFO = 20
WARNING = 30
ERROR = 40
OFF = 100

_NAMES = {DEBUG: "DEBUG", INFO: "INFO", WARNING: "WARNING", ERROR: "ERROR"}
_BY_NAME = {"debug": DEBUG, "info": INFO, "warning": WARNING, "warn": WARNING, "error": ERROR, "off": OFF, "none": OFF}

_level = INFO
_output = print

_file_path = None
_file_old = None
_file_max = 8192
_file_level = WARNING


def set_level(level):
	"""Set the global level from a constant or a name (case-insensitive).
	Unknown names fall back to INFO. Returns the numeric level."""
	global _level
	if isinstance(level, str):
		level = _BY_NAME.get(level.lower(), INFO)
	_level = level
	return _level


def get_level():
	return _level


def enabled(level):
	return level >= _level


def set_output(fn):
	"""Replace print as the sink. fn receives one formatted string."""
	global _output
	_output = fn


def _old_name(path):
	"""/log.txt -> /log.1.txt; /log -> /log.1"""
	slash = path.rfind("/")
	dot = path.rfind(".")
	if dot > slash + 1:
		return path[:dot] + ".1" + path[dot:]
	return path + ".1"


def set_file(path, max_bytes=8192, level=WARNING):
	"""Also append lines at ``level`` and above (and every record() line)
	to ``path``. None turns the file off. ``level`` may be a name."""
	global _file_path, _file_old, _file_max, _file_level
	if isinstance(level, str):
		level = _BY_NAME.get(level.lower(), WARNING)
	_file_path = path or None
	_file_old = _old_name(path) if path else None
	_file_max = max_bytes
	_file_level = level


def get_file():
	return _file_path


def _write_file(line):
	if _file_path is None:
		return
	try:
		line += "\n"
		try:
			size = os.stat(_file_path)[6]
		except OSError:
			size = 0
		if size and size + len(line) > _file_max:
			try:
				os.remove(_file_old)
			except OSError:
				pass
			os.rename(_file_path, _file_old)
		with open(_file_path, "a") as f:
			f.write(line)
	except Exception:
		# Logging must never take the caller down.
		pass


def _format(msg, args):
	if args:
		try:
			return msg % args
		except Exception:
			return "%s %r" % (msg, args)
	return msg


class Logger:
	def __init__(self, name):
		self.name = name

	def _emit(self, level, msg, to_console, to_file):
		try:
			line = "[%d] %s %s: %s" % (ticks_ms(), _NAMES.get(level, level), self.name, msg)
		except Exception:
			return
		if to_console:
			try:
				_output(line)
			except Exception:
				# Logging must never take the caller down.
				pass
		if to_file:
			_write_file(line)

	def log(self, level, msg, *args):
		to_console = level >= _level
		to_file = _file_path is not None and level >= _file_level
		if not (to_console or to_file):
			return
		self._emit(level, _format(msg, args), to_console, to_file)

	def record(self, msg, *args):
		"""Evidence worth keeping (boot, sensor init steps): always
		written to the log file, whatever the level; shown on the
		console at INFO."""
		to_console = INFO >= _level
		to_file = _file_path is not None
		if not (to_console or to_file):
			return
		self._emit(INFO, _format(msg, args), to_console, to_file)

	def debug(self, msg, *args):
		self.log(DEBUG, msg, *args)

	def info(self, msg, *args):
		self.log(INFO, msg, *args)

	def warning(self, msg, *args):
		self.log(WARNING, msg, *args)

	def error(self, msg, *args):
		self.log(ERROR, msg, *args)


def err(e):
	"""An exception as text for a log line, e.g. "OSError: 110".
	Some MicroPython errors (e.g. onewire's OneWireError) have no message
	and would otherwise log as a blank."""
	msg = str(e)
	return "%s: %s" % (type(e).__name__, msg) if msg else type(e).__name__


_loggers = {}


def get(name):
	"""Return the (shared) Logger for name."""
	lg = _loggers.get(name)
	if lg is None:
		lg = _loggers[name] = Logger(name)
	return lg
