import struct
from glob import glob

from cx_Freeze import setup, Executable


def get_data():
	data = ["server.pem", "windows/service_manager.cmd", "windows/debug.cmd", "windows/NVDARemoteCertificate.cmd", "NVDARemoteServer.conf"]
	bits = struct.calcsize("P") * 8
	return data + glob(f"windows/msvc{bits}_py3/*")


build_exe_options = {
	'optimize': 2,
	'include_msvcr': True,
	'bin_excludes': ['CRYPT32.dll'],
	'include_files': get_data(),
	'includes': ['win32timezone'],
	'zip_include_packages': "*",
	'zip_exclude_packages': [],
}

if __name__ == '__main__':
	setup(
		name="NVDARemote server",
		author="Jose Manuel Delicado",
		author_email="jm.delicado@nvda.es",
		version="2.5",
		url="https://github.com/jmdaweb/NVDARemoteServer",
		description="NVDA Remote Relay Server",
		options={
			'build_exe': build_exe_options,
		},
		executables=[
			Executable("server.py", target_name="NVDARemoteServer")
		]
	)
