# -*- mode: python -*-
import struct

bits = struct.calcsize("P") * 8
runtime = f"windows/msvc{bits}_py3"
libs = [(f"{runtime}/*.dll", ".")]

a = Analysis(['server.py'], binaries=libs, datas=[("windows/*.cmd", "."), (f"{runtime}/openssl*", "."), ("server.pem", "."), ("NVDARemoteServer.conf", ".")], hiddenimports=["win32timezone"], optimize=2)
pyz = PYZ(a.pure)
exe = EXE(pyz, a.scripts, exclude_binaries=True, name='NVDARemoteServer', debug=False, strip=False, upx=False, console=True, contents_directory=".")
coll = COLLECT(exe, a.binaries, a.datas, strip=False, upx=False, name='NVDARemoteServer')
