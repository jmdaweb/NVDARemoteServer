{ lib, stdenvNoCC, python3, makeWrapper, installShellFiles }:

stdenvNoCC.mkDerivation {
  pname = "nvda-remote-server";
  version = "2.5";

  # server.pem is left out on purpose: its private key is public.
  src = lib.fileset.toSource {
    root = ../.;
    fileset = lib.fileset.unions [
      ../server.py
      ../options.py
      ../daemon.py
      ../manual/NVDARemoteServer.1
      ../manual/NVDARemoteServer.conf.5
    ];
  };

  nativeBuildInputs = [ makeWrapper installShellFiles ];

  dontBuild = true;

  installPhase = ''
    runHook preInstall

    mkdir -p $out/share/NVDARemoteServer
    cp server.py options.py daemon.py $out/share/NVDARemoteServer/
    makeWrapper ${python3.interpreter} $out/bin/NVDARemoteServer \
      --add-flags "-B $out/share/NVDARemoteServer/server.py"
    installManPage manual/NVDARemoteServer.1 manual/NVDARemoteServer.conf.5

    runHook postInstall
  '';

  meta = {
    description = "Relay server for NVDA Remote";
    homepage = "https://github.com/jmdaweb/NVDARemoteServer";
    license = lib.licenses.gpl2Plus;
    mainProgram = "NVDARemoteServer";
    platforms = lib.platforms.unix;
  };
}
