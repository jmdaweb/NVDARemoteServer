import atexit
import os
import sys
import time
from pathlib import Path
from signal import SIGTERM, SIGKILL


class Daemon:
	"""
	A generic daemon class.

	Usage: subclass the Daemon class and override the run() method
	"""
	def __init__(self, pidfile, stdin='/dev/null', stdout='/dev/null', stderr='/dev/null'):
		self.stdin = stdin
		self.stdout = stdout
		self.stderr = stderr
		self.pidfile = Path(pidfile)

	def daemonize(self):
		"""
		do the UNIX double-fork magic, see Stevens' "Advanced
		Programming in the UNIX Environment" for details (ISBN 0201563177)
		http://www.erlenstar.demon.co.uk/unix/faq_2.html#SEC16
		"""
		try:
			pid = os.fork()
			if pid > 0:
				# exit first parent
				sys.exit(0)
		except OSError as e:
			sys.stderr.write(f"fork #1 failed: {e.errno} ({e.strerror})\n")
			sys.exit(1)
		# decouple from parent environment
		os.chdir("/")
		os.setsid()
		os.umask(0)
		# do second fork
		try:
			pid = os.fork()
			if pid > 0:
				# exit from second parent
				sys.exit(0)
		except OSError as e:
			sys.stderr.write(f"fork #2 failed: {e.errno} ({e.strerror})\n")
			sys.exit(1)
		# redirect standard file descriptors
		sys.stdout.flush()
		sys.stderr.flush()
		with open(self.stdin) as si, open(self.stdout, 'a+') as so, open(self.stderr, 'a+', buffering=1) as se:
			os.dup2(si.fileno(), sys.stdin.fileno())
			os.dup2(so.fileno(), sys.stdout.fileno())
			os.dup2(se.fileno(), sys.stderr.fileno())
		# write pidfile
		try:
			self.pidfile.write_text(f"{os.getpid()}\n", encoding="ascii")
		except OSError:
			print(f"Can't open file '{self.pidfile}' for writing. Perhaps the config is broken. If this instance is started by a service manager such as systemd or open-rc it might have consequences!")
			return
		atexit.register(self.delpid)

	def delpid(self):
		self.pidfile.unlink(missing_ok=True)

	def _read_pid(self):
		try:
			return int(self.pidfile.read_text(encoding="ascii"))
		except FileNotFoundError:
			return None
		except (OSError, ValueError) as err:
			sys.exit(f"Cannot read pidfile {self.pidfile}: {err}")

	def start(self):
		"""
		Start the daemon
		"""
		if self._read_pid():
			sys.stderr.write(f"pidfile {self.pidfile} already exists. Daemon already running?\n")
			sys.exit(1)

		self.daemonize()
		self.run()

	def stop(self):
		"""Stop the daemon."""
		self._terminate(SIGTERM)

	def kill(self):
		"""Force the daemon to stop."""
		self._terminate(SIGKILL)

	def _terminate(self, sig):
		pid = self._read_pid()
		if not pid:
			sys.stderr.write(f"pidfile {self.pidfile} does not exist. Daemon not running?\n")
			return  # not an error in a restart

		try:
			while True:
				os.kill(pid, sig)
				time.sleep(0.1)
		except ProcessLookupError:
			self.delpid()
		except OSError as err:
			print(err)
			sys.exit(1)

	def restart(self):
		"""
		Restart the daemon
		"""
		self.stop()
		self.start()

	def run(self):
		"""
		You should override this method when you subclass Daemon. It will be called after the process has been
		daemonized by start() or restart().
		"""
