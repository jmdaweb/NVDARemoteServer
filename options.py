import os
import platform
import sys

# global variables
configfile = None
interface = ""
interface6 = ""
port = 6837
port6 = 6837
logfile = None
pidfile = ""
loglevel = 2
keyfile = None
certfile = None
motd = ""
motd_force_display = False
includeTracebacks = False
allowedMessageLength = 0
timeout = 5.0
ping_time = 300


def setup():
	global configfile, pidfile, logfile, certfile, motd, motd_force_display
	# set default arguments
	system = platform.system()
	if system == 'Linux':
		pidfile = "/run/NVDARemoteServer/NVDARemoteServer.pid"
	elif system == 'Darwin' or system.startswith(('MSYS', 'CYGWIN')):
		pidfile = "/var/run/NVDARemoteServer.pid"
	if system in ('Linux', 'Darwin') or system.startswith(('MSYS', 'CYGWIN')):
		logfile = "/var/log/NVDARemoteServer/NVDARemoteServer.log"
		configfile = "/etc/NVDARemoteServer.conf"
		certfile = "/usr/share/NVDARemoteServer/server.pem"
	else:
		frozen = getattr(sys, 'frozen', False)
		directory = os.path.dirname(os.path.abspath(sys.executable if frozen else __file__))
		logfile = os.path.join(directory, "NVDARemoteServer.log")
		configfile = os.path.join(directory, "NVDARemoteServer.conf")
		certfile = os.path.join(sys.prefix if frozen else directory, 'server.pem')
	arguments = parseArguments()
	configfile = arguments.get('configfile', configfile)
	try:
		config = readConfig()
	except (OSError, ValueError):
		print("Can't open the configuration file, using default or commandline values")
		config = {}
	# Command line arguments take priority over the configuration file.
	config.update(arguments)
	for name, value in config.items():
		setattr(sys.modules[__name__], name, value)
	if loglevel > 3:
		motd = "Warning! This server is running with the maximum allowed log level. All your activity is being recorded inside a log file. " + motd
		motd_force_display = True
	validate()


def parseArguments():
	return _parse_options(arg[2:] for arg in sys.argv if arg.startswith("--"))


def readConfig():
	with open(configfile, encoding="utf-8") as f:
		return _parse_options(line.rstrip("\n") for line in f if not line.startswith("#"))


def _parse_options(lines):
	options = {}
	for line in lines:
		name, separator, value = line.partition("=")
		if not separator:
			continue
		try:
			if name in {"port", "port6", "loglevel", "allowedMessageLength", "ping_time"}:
				value = int(value)
			elif name == "timeout":
				value = max(float(value), 5.0)
			elif name in {"motd_force_display", "includeTracebacks"}:
				value = bool(int(value))
		except ValueError:
			continue
		options[name] = value
	return options


def validate():
	# This function checks some settings. If a wrong value is found, it is replaced by its default.
	global port, port6, timeout, ping_time
	if port < 1 or port > 65535:
		port = 6837
	if port6 < 1 or port > 65535:
		port6 = 6837
	if ping_time < 30:
		ping_time = 300
	if timeout < 1.0:
		timeout = 5.0
