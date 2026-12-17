import gc
import json
import os
import platform
import secrets
import selectors
import socket
import ssl
import string
import struct
import sys
import time
import traceback
from functools import cached_property
from itertools import count
from queue import Empty, Queue
from threading import Event, Lock, Thread
from time import sleep

import options

debug = False
stop = False
logfile = None
loggerThread = None
serverThread = None
system = platform.system()
if system == 'Linux':
	import resource


def printError():
	if not options.includeTracebacks:
		return
	global loggerThread
	if loggerThread is None:
		return
	loggerThread.queue.put(sys.exc_info())


def printDebugMessage(msg, level):
	if level > options.loglevel:
		return
	global loggerThread
	if loggerThread is None:
		loggerThread = LoggerThread()
		loggerThread.start()
	loggerThread.queue.put(msg)


close_notifier, close_listener = socket.socketpair()


def sighandler(signum, frame):
	global stop
	if stop:
		# We already received a signal and the server is being closed
		return
	printDebugMessage("Received system signal. Waiting for server stop.", 0)
	serverThread.running = False
	stop = True
	raise


class LoggerThread(Thread):
	def __init__(self):
		super().__init__(daemon=True)
		self.log = None
		try:
			if not debug:
				self.log = open(logfile, "w", encoding="utf-8", newline="\n")
				sys.stdout = self.log
				sys.stderr = self.log
			print("Logging system initialized.")
		except Exception:
			print("Error opening NVDARemoteServer.log. Incorrect permissions or read only environment.")
			self.printError(sys.exc_info())
		self.running = True
		self.queue = Queue()

	def run(self):
		while self.running or not self.queue.empty():
			try:
				item = self.queue.get(timeout=10)
				self.queue.task_done()
			except Empty:
				continue
			try:
				print(time.asctime())
				if isinstance(item, str):
					print(item)
				elif isinstance(item, tuple):
					self.printError(item)
				sys.stdout.flush()
			except Exception:
				self.printError(sys.exc_info())
		print("Closing logger thread...")
		try:
			if self.log is not None:
				self.log.close()
		except OSError:
			self.printError(sys.exc_info())

	def printError(self, item):
		try:
			traceback.print_exception(*item)
		except Exception:
			print("Can't print all stack trace, text encoding error")
		finally:
			sys.stdout.flush()
			sys.stderr.flush()


class baseServer(Thread):
	def __init__(self):
		super().__init__(daemon=True)
		self.clients = {}
		self.client_sockets = []
		self.clients_lock = Lock()
		self.running = False
		self.evt = Event()
		self.sel = selectors.DefaultSelector()

	def add_client(self, client):
		with self.clients_lock:
			self.clients[client.id] = client
			self.client_sockets.append(client.socket)
			self.sel.register(client.socket, selectors.EVENT_READ | selectors.EVENT_WRITE)

	def remove_client(self, client):
		with self.clients_lock:
			self.client_sockets.remove(client.socket)
			self.sel.unregister(client.socket)
			del self.clients[client.id]

	def client_disconnected(self, client):
		printDebugMessage(f"Client {client.id} has disconnected.", 2)
		if client.password != "":
			printDebugMessage(f"Sending notification to other clients about client {client.id}", 2)
			client.send_to_others(type='client_left', user_id=client.id, client=client.as_dict())
		self.remove_client(client)
		printDebugMessage(f"Client {client.id} removed.", 2)

	def searchId(self, socket):
		with self.clients_lock:
			for client in self.clients.values():
				if socket == client.socket:
					return client.id
		return 0


class Server(baseServer):

	def __init__(self):
		super().__init__()
		self.port = options.port
		self.port6 = options.port6
		self.bind_host = options.interface
		self.bind_host6 = options.interface6
		self.channels = {}
		self.ping_time = options.ping_time
		self.sel.register(close_listener, selectors.EVENT_READ)
		printDebugMessage("Initialized instance variables", 2)

	@cached_property
	def ssl_context(self):
		context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
		context.load_cert_chain(options.certfile, options.keyfile)
		return context

	def createServerSocket(self, port, port6, bind_host, bind_host6):
		self.server_sockets = []
		if socket.has_ipv6:
			server_socket6 = None
			try:
				server_socket6 = socket.socket(socket.AF_INET6, socket.SOCK_STREAM)
				printDebugMessage("IPV6 socket created.", 2)
				printDebugMessage("Setting socket options...", 2)
				if system != 'Windows':
					server_socket6.setsockopt(socket.SOL_SOCKET, socket.SO_RCVTIMEO, struct.pack('LL', 60, 0))
				server_socket6.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
				server_socket6.bind((bind_host6, port6, 0, 0))
				server_socket6.listen(5)
				self.server_sockets.append(server_socket6)
				self.sel.register(server_socket6, selectors.EVENT_READ)
				printDebugMessage(f"IPV6 socket has started listening on port {self.port6}", 0)
			except Exception:
				if server_socket6 is not None:
					server_socket6.close()
					server_socket6 = None
				printDebugMessage("IPV6 socket cannot process incoming connections with the specified configuration. That means the configured interface and port are used by another application, or your system does not support IPV6. The server may still process incoming IPV4 connections", 0)
		server_socket = None
		try:
			server_socket = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
			printDebugMessage("IPV4 socket created.", 2)
			printDebugMessage("Setting socket options...", 2)
			if system != 'Windows':
				server_socket.setsockopt(socket.SOL_SOCKET, socket.SO_RCVTIMEO, struct.pack('LL', 60, 0))
			server_socket.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
			server_socket.bind((bind_host, port))
			server_socket.listen(5)
			self.server_sockets.append(server_socket)
			self.sel.register(server_socket, selectors.EVENT_READ)
			printDebugMessage(f"IPV4 socket has started listening on port {self.port}", 0)
		except Exception:
			if server_socket is not None:
				server_socket.close()
				server_socket = None
			printDebugMessage("IPV4 socket cannot process incoming connections with the specified configuration. In most situations, this means IPV6 socket will process incoming IPV4 connections, so you can ignore this message.", 0)
		if not self.server_sockets:
			raise RuntimeError("There are no listening sockets. The server will be stopped") # If there are no sockets in the list, stop the server

	def run(self):
		self.createServerSocket(self.port, self.port6, self.bind_host, self.bind_host6)
		self.running = True
		self.last_ping_time = time.monotonic()
		printDebugMessage("NVDA Remote Server is ready.", 0)
		printDebugMessage(f"The server is running with pid {os.getpid()}", 0)
		printDebugMessage("Server configuration: ", 0)
		printDebugMessage(f"Configuration file: {options.configfile}", 0)
		printDebugMessage(f"Listening interface: {options.interface}", 0)
		printDebugMessage(f"Listening interface for IPV6: {options.interface6}", 0)
		printDebugMessage(f"Port: {options.port}", 0)
		printDebugMessage(f"Port for IPV6: {options.port6}", 0)
		printDebugMessage(f"Log file: {options.logfile}", 0)
		printDebugMessage(f"Log level: {options.loglevel}", 0)
		printDebugMessage(f"Pid file: {options.pidfile}", 0)
		printDebugMessage(f"Certificate file: {options.certfile}", 0)
		printDebugMessage(f"Private key file: {options.keyfile}", 0)
		printDebugMessage(f"Message of the day: {options.motd}", 0)
		printDebugMessage(f"Always display message of the day: {options.motd_force_display}", 0)
		printDebugMessage(f"Include tracebacks when logging errors: {options.includeTracebacks}", 0)
		printDebugMessage(f"Maximum allowed length for messages: {options.allowedMessageLength}", 0)
		printDebugMessage(f"Connection timeout (in seconds): {options.timeout}", 0)
		printDebugMessage(f"Ping interval for clients (in seconds): {options.ping_time}", 0)
		try:
			while self.running:
				self.evt.set()
				try:
					sleep(0.01)
					events = self.sel.select(60)
				except Exception:
					printError()
					continue
				if not self.running:
					printDebugMessage("Shutting down server...", 2)
					break
				for sock, event in events:
					if sock.fileobj in self.server_sockets:
						th = Thread(target=self.accept_new_connection, args=(sock.fileobj,), daemon=True)
						th.start()
						continue
					id = self.searchId(sock.fileobj)
					if id != 0:
						if event & selectors.EVENT_WRITE:
							try:
								self.clients[id].confirmSend()
								if self.clients[id].canClose:
									self.clients[id].close()
							except KeyError:
								continue
						if event & selectors.EVENT_READ:
							try:
								self.clients[id].handle_data()
							except KeyError:
								continue
						self.evt.set()
				if time.monotonic() - self.last_ping_time >= self.ping_time:
					for client in list(self.clients.values()):
						try:
							client.close()
						except KeyError:
							continue
					for channel in list(self.channels.values()):
						try:
							channel.ping()
						except KeyError:
							continue
					self.last_ping_time = time.monotonic()
			self.close()
		except Exception:
			printError()

	def accept_new_connection(self, srv_sock):
		try:
			client_sock, addr = srv_sock.accept()
			printDebugMessage(f"New incoming connection from address {addr[0]}, port {addr[1]}", 1)
		except OSError:
			printDebugMessage("Error while accepting a new connection.", 0)
			printError()
			return
		try:
			client_sock.settimeout(options.timeout)
			client_sock = self.ssl_context.wrap_socket(client_sock, server_side=True)
			client_sock.settimeout(None)
			printDebugMessage("Enabled ssl for client socket.", 2)
		except Exception:
			printDebugMessage("SSL negotiation failed.", 2)
			printError()
			client_sock.close()
			return
		printDebugMessage("Setting socket options...", 2)
		client_sock.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
		if system != 'Windows':
			client_sock.setsockopt(socket.SOL_SOCKET, socket.SO_RCVTIMEO, struct.pack('LL', 60, 0))
			client_sock.setsockopt(socket.SOL_SOCKET, socket.SO_SNDTIMEO, struct.pack('LL', 60, 0))
		client = Client(server=self, socket=client_sock, address=addr)
		self.add_client(client)
		printDebugMessage(f"Added client {client.id}, address {addr[0]}, port {addr[1]}", 2)

	def close(self):
		self.running = False
		self.evt.set()
		printDebugMessage("Closing channels...", 2)
		for c in list(self.channels.values()):
			try:
				c.running = False
				c.join(10)
			except KeyError:
				continue
		printDebugMessage("Disconnecting clients...", 2)
		for c in list(self.clients.values()):
			try:
				c.close()
			except KeyError:
				continue
		printDebugMessage("Closing server socket...", 2)
		for s in self.server_sockets:
			try:
				s.shutdown(socket.SHUT_RDWR)
			except OSError:
				printError()
			self.sel.unregister(s)
			s.close()
		self.sel.unregister(close_listener)
		self.sel.close()


class Channel(baseServer):
	idgen = count(1)

	def __init__(self, server, password):
		super().__init__()
		self.server = server
		self.password = password
		self.id = next(self.idgen)
		printDebugMessage(f"Created channel {self.id}", 3)
		self.evt.set()
		self.checkThread = CheckThread(self)
		self.sel.register(close_listener, selectors.EVENT_READ)

	def run(self):
		self.running = True
		self.checkThread.start()
		while self.running and self.clients:
			self.evt.set()
			try:
				sleep(0.01)  # Prevent 100% cpu usage when there's at least one writeable socket
				events = self.sel.select(60)
			except Exception:
				printError()
				continue
			for sock, event in events:
				id = self.searchId(sock.fileobj)
				if id != 0:
					if event & selectors.EVENT_WRITE:
						try:
							self.clients[id].confirmSend()
						except KeyError:
							continue
					if event & selectors.EVENT_READ:
						try:
							self.clients[id].handle_data()
						except KeyError:
							continue
				self.evt.set()
		printDebugMessage(f"Terminating channel {self.id}", 3)
		self.terminate()
		self.checkThread.running = False
		self.evt.set()
		self.checkThread.join(5)
		del self.server.channels[self.password]

	def ping(self):
		for client in list(self.clients.values()):
			try:
				client.send(type='ping')
			except KeyError:
				continue

	def terminate(self):
		for client in list(self.clients.values()):
			try:
				client.close()
			except KeyError:
				continue
		self.sel.unregister(close_listener)
		self.sel.close()


class CheckThread(Thread):
	def __init__(self, channel):
		super().__init__(daemon=True)
		self.channel = channel
		self.server = channel.server
		self.timeout = 30
		self.running = False

	def run(self):
		self.running = True
		while self.running:
			sleep(1)
			self.channel.evt.wait(self.timeout)
			if not self.channel.evt.is_set():
				# The channel is blocked, we need to close it
				printDebugMessage(f"Channel {self.channel.id} is blocked. Stopping thread...", 3)
				self.channel.terminate()
				del self.server.channels[self.channel.password]
			else:
				self.channel.evt.clear()
		printDebugMessage(f"Checker thread for channel {self.channel.id} has finished", 3)


class Client:
	idgen = count(1)

	def __init__(self, server, socket, address):
		self.server = server
		self.socket = socket
		self.address = address
		self.buffer = ""
		self.buffer2 = ""
		self.password = ""
		self.id = next(self.idgen)
		self.connection_type = None
		self.protocol_version = 1
		self.sendLock = Lock()
		self.canClose = False

	def handle_data(self):
		try:
			sock_data = self.socket.recv(16384).decode("utf-8")
		except (OSError, ValueError):
			printDebugMessage(f"Socket error in client {self.id} while receiving data", 0)
			printError()
			self.close()
			return
		self.server.evt.set()
		if sock_data == '':  # Disconnect
			printDebugMessage(f"Received empty buffer from client {self.id}, disconnecting", 1)
			self.close()
			return
		data = self.buffer + sock_data
		if options.allowedMessageLength > 0 and len(data) > options.allowedMessageLength:
			printDebugMessage(f"Received too much data from client {self.id}, disconnecting", 1)
			self.close()
			return
		if '\n' not in data:
			self.buffer = data
			return
		self.buffer = ""
		while '\n' in data:
			line, sep, data = data.partition('\n')
			printDebugMessage(f"Protocol log, received from client {self.id}\n{line}", 4)
			self.parse(line)
		self.buffer += data

	def parse(self, line):
		try:
			parsed = json.loads(line)
		except ValueError:
			# We don't understand the parsed data, but we can send it to all clients in this channel
			printError()
			printDebugMessage("parse error, sending raw message", 0)
			self.send_data_to_others(line + "\n")
			return
		if 'type' not in parsed:
			return
		if self.password != "":
			if len(self.server.clients) == 1:
				self.send(type="nvda_not_connected")
			else:
				self.send_to_others(**parsed)
			return
		fn = 'do_' + parsed['type']
		if hasattr(self, fn):
			getattr(self, fn)(parsed)

	def as_dict(self):
		return dict(id=self.id, connection_type=self.connection_type)

	def do_join(self, obj):
		if not obj.get('channel'):
			self.send(type='error', error='invalid_parameters')
			self.canClose = True
			return
		if isinstance(self.server, Channel):
			self.send(type="error", error="already_joined")
			return
		self.password = obj['channel']
		if self.password not in self.server.channels:
			self.server.channels[self.password] = Channel(self.server, self.password)
		self.server.remove_client(self)
		self.server = self.server.channels[self.password]
		self.server.add_client(self)
		self.connection_type = obj.get('connection_type')
		clients = []
		client_ids = []
		for c in self.server.clients.values():
			if c is not self and self.password == c.password:
				clients.append(c.as_dict())
				client_ids.append(c.id)
		self.send(type='channel_joined', channel=self.password, user_ids=client_ids, clients=clients)
		if options.motd:
			self.send(type='motd', motd=options.motd, force_display=options.motd_force_display)
		self.send_to_others(type='client_joined', user_id=self.id, client=self.as_dict())
		if not self.server.is_alive():
			self.server.start()
		peers = ", ".join(map(str, client_ids)) or "None"
		printDebugMessage(f"Client {self.id} ({self.connection_type}) joined channel {self.server.id} with client(s) {peers}", 3)

	def do_protocol_version(self, obj):
		version = obj.get('version')
		if not version:
			return
		self.protocol_version = version

	def do_generate_key(self, obj):
		if isinstance(self.server, Channel):
			return
		res = self.generate_key()
		while self.check_key(res):
			res = self.generate_key()
		self.send(type='generate_key', key=res)
		self.canClose = True
		printDebugMessage(f"Client {self.id} generated a key", 2)

	def generate_key(self):
		return "".join(secrets.choice(string.digits) for _ in range(9))

	def check_key(self, key):
		return key in self.server.channels

	def close(self):
		try:
			self.socket.shutdown(socket.SHUT_RDWR)
		except OSError:
			printError()
		self.socket.close()
		printDebugMessage(f"Connection from {self.address[0]}, port {self.address[1]} closed.", 1)
		self.server.client_disconnected(self)

	def send(self, type, origin=None, clients=None, client=None, **kwargs):
		msg = dict(type=type, **kwargs)
		if self.protocol_version > 1:
			if origin:
				msg['origin'] = origin
			if clients:
				msg['clients'] = clients
			if client:
				msg['client'] = client
		msgstr = json.dumps(msg)
		printDebugMessage(f"Protocol log, sent to client {self.id}\n{msgstr}", 4)
		self.socket_send(msgstr + "\n")

	def socket_send(self, msgstr):
		with self.sendLock:
			self.buffer2 += msgstr

	def confirmSend(self):
		if self.buffer2 != "":
			try:
				self.socket.sendall(self.buffer2.encode("utf-8"))
				self.buffer2 = ""
			except (OSError, ValueError):
				printDebugMessage(f"Socket error in client {self.id} while sending data", 0)
				printError()
				self.close()

	def send_data_to_others(self, data):
		try:
			for c in self.server.clients.values():
				if c.password == self.password and c is not self:
					c.socket_send(data)
		except Exception:
			printDebugMessage("Error sending to others.", 0)
			printError()
			return

	def send_to_others(self, origin=None, **obj):
		if origin is None:
			origin = self.id
		try:
			for c in self.server.clients.values():
				if c.password == self.password and c is not self:
					c.send(origin=origin, **obj)
		except Exception:
			printDebugMessage("Error sending to others.", 0)
			printError()
			return


def startAndWait(service=False):
	global serverThread
	if service:
		printDebugMessage("This server is running as a Windows service, skipping signal handlers setup", 2)
	else:
		try:
			import signal
			if system in ('Linux', 'Windows', 'Darwin') or system.startswith(('CYGWIN', 'MSYS')):
				printDebugMessage("Configuring signal handlers", 2)
				signal.signal(signal.SIGINT, sighandler)
				signal.signal(signal.SIGTERM, sighandler)
			else:
				printDebugMessage("Warning: this server has not been tested on your platform. We don't have added signals handlers here to avoid errors. Probably you will have to kill the process manually to stop the server.", 0)
		except Exception:
			printDebugMessage("Error setting handler for signals", 0)
			printError()
	serverThread = Server()
	serverThread.start()
	close_notifier.sendall(b'\n')
	try:
		sleep(10)
	except Exception:
		pass
	if system == 'Linux':
		# increase file descriptor limit
		# Other Unix variants may be supported in the future, but for now, this solution is only applied on Linux
		# Feel free to contribute if you run the server on other testing environments, such as BSD
		try:
			soft, hard = resource.getrlimit(resource.RLIMIT_NOFILE)
			resource.setrlimit(resource.RLIMIT_NOFILE, (hard, hard))
			printDebugMessage(f"File descriptor limit has been increased to {hard}", 1)
		except Exception:
			printDebugMessage("Error while increasing file descriptor limits", 0)
			printError()
	while serverThread.running:  # Wait actively to catch system signals
		try:
			gc.collect()
			sleep(1)
			serverThread.evt.wait(80)
			if serverThread.evt.is_set():  # clear and continue
				serverThread.evt.clear()
			else:
				if serverThread.running:  # The server is frozen
					printDebugMessage("The server thread seems frozen, stopping the daemon.", 0)
					break
		except Exception:
			pass
	serverThread.join(70)
	close_listener.recv(16384)
	close_notifier.close()
	close_listener.close()
	loggerThread.running = False
	loggerThread.join()


if __name__ == "__main__":
	options.setup()
	logfile = options.logfile
	# If debug is enabled, all platform checks are skipped
	if "debug" in sys.argv:
		debug = True
		startAndWait()
	elif system in ('Linux', 'Darwin') or system.startswith('MSYS'):
		import daemon

		class serverDaemon(daemon.Daemon):
			def run(self):
				startAndWait()
		dm = serverDaemon(options.pidfile)
		if len(sys.argv) >= 2:
			if 'start' == sys.argv[1]:
				dm.start()
			elif 'stop' == sys.argv[1]:
				dm.stop()
			elif "restart" == sys.argv[1]:
				dm.restart()
			elif "kill" == sys.argv[1]:
				dm.kill()
			else:
				print("Unknown command")
				sys.exit(2)
			sys.exit(0)
		else:
			print(f"usage: {sys.argv[0]} start|stop|restart|kill [options]. Read the server documentation for more information.")
			sys.exit(2)
	elif system == 'Windows':
		import win32serviceutil
		import win32service
		import win32event
		import servicemanager

		class NVDARemoteService(win32serviceutil.ServiceFramework):
			_svc_name_ = "NVDARemoteService"
			_svc_display_name_ = "NVDARemote relay server"
			_svc_deps_ = []

			def __init__(self, args):
				super().__init__(args)
				self.hWaitStop = win32event.CreateEvent(None, 0, 0, None)

			def SvcStop(self):
				self.ReportServiceStatus(win32service.SERVICE_STOP_PENDING)
				serverThread.running = False
				win32event.SetEvent(self.hWaitStop)

			def SvcDoRun(self):
				startAndWait(service=True)

		if len(sys.argv) == 1:
			servicemanager.Initialize(NVDARemoteService._svc_name_, os.path.abspath(servicemanager.__file__))
			servicemanager.PrepareToHostSingle(NVDARemoteService)
			try:
				servicemanager.StartServiceCtrlDispatcher()
			except Exception:
				win32serviceutil.usage()
		else:
			win32serviceutil.HandleCommandLine(NVDARemoteService)
	else:
		startAndWait()
