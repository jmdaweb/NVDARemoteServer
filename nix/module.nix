{ config, lib, pkgs, ... }:

let
  cfg = config.services.nvda-remote-server;

  name = "nvda-remote-server";

  toValue = v: if lib.isBool v then (if v then "1" else "0") else toString v;

  configFile = pkgs.writeText "NVDARemoteServer.conf"
    (lib.concatStrings
      (lib.mapAttrsToList (k: v: "${k}=${toValue v}\n") cfg.settings));

  ownCertificate = cfg.certificateFile != null;

  # Creates a self-signed certificate the first time the service starts.
  generateCertificate = pkgs.writeShellScript "${name}-generate-certificate" ''
    set -eu
    cd "$STATE_DIRECTORY"
    if [ -s server.pem ]; then
      exit 0
    fi
    umask 077
    ${lib.getExe pkgs.openssl} req -x509 -newkey ec \
      -pkeyopt ec_paramgen_curve:secp384r1 -sha512 -nodes -days 3650 \
      -subj "/CN=NVDARemoteServer" -keyout key.tmp -out cert.tmp
    cat key.tmp cert.tmp > server.pem.tmp
    mv server.pem.tmp server.pem
    rm key.tmp cert.tmp
  '';

  certificateArguments =
    if !ownCertificate then
      [ "--certfile=%S/${name}/server.pem" ]
    else
      [ "--certfile=%d/certificate" ]
      ++ lib.optional (cfg.keyFile != null) "--keyfile=%d/key";

  ports = lib.unique [ cfg.settings.port cfg.settings.port6 ];

  privilegedPort = lib.any (p: p < 1024) ports;
in
{
  options.services.nvda-remote-server = {
    enable = lib.mkEnableOption "the NVDA Remote relay server";

    package = lib.mkOption {
      type = lib.types.package;
      default = pkgs.callPackage ./package.nix { };
      defaultText = lib.literalExpression "pkgs.callPackage ./package.nix { }";
      description = "NVDA Remote relay server package to run.";
    };

    openFirewall = lib.mkOption {
      type = lib.types.bool;
      default = false;
      description = "Whether to open the server ports in the firewall.";
    };

    certificateFile = lib.mkOption {
      type = lib.types.nullOr lib.types.str;
      default = null;
      example = "/var/lib/acme/example.org/fullchain.pem";
      description = ''
        Absolute path to a PEM certificate. It must also contain the private
        key unless {option}`keyFile` is set. When null, a self-signed
        certificate is generated on first start and kept in
        {file}`/var/lib/nvda-remote-server`.
      '';
    };

    keyFile = lib.mkOption {
      type = lib.types.nullOr lib.types.str;
      default = null;
      example = "/var/lib/acme/example.org/key.pem";
      description = "Absolute path to the private key of {option}`certificateFile`.";
    };

    settings = lib.mkOption {
      default = { };
      example = lib.literalExpression ''
        {
          port = 443;
          motd = "Welcome to my relay server";
        }
      '';
      description = ''
        Contents of {file}`NVDARemoteServer.conf`. See
        {manpage}`NVDARemoteServer.conf(5)` for the available settings.
      '';
      type = lib.types.submodule {
        freeformType = lib.types.attrsOf
          (lib.types.oneOf [ lib.types.bool lib.types.int lib.types.float lib.types.singleLineStr ]);
        options = {
          port = lib.mkOption {
            type = lib.types.port;
            default = 6837;
            description = "TCP port to listen on.";
          };
          port6 = lib.mkOption {
            type = lib.types.port;
            default = cfg.settings.port;
            defaultText = lib.literalExpression "config.services.nvda-remote-server.settings.port";
            description = "TCP port to listen on for IPv6.";
          };
          loglevel = lib.mkOption {
            type = lib.types.ints.between 0 4;
            default = 1;
            description = ''
              Log verbosity. Levels 3 and 4 write channel passwords to the
              journal.
            '';
          };
        };
      };
    };
  };

  config = lib.mkIf cfg.enable {
    assertions = [
      {
        assertion = cfg.keyFile == null || ownCertificate;
        message = "services.nvda-remote-server.keyFile requires certificateFile.";
      }
      {
        assertion = lib.all (k: !(cfg.settings ? ${k})) [ "certfile" "keyfile" "configfile" ];
        message = "services.nvda-remote-server: use the certificateFile and keyFile options instead of setting certfile, keyfile or configfile in settings.";
      }
    ];

    systemd.services.${name} = {
      description = "NVDARemote relay server";
      wantedBy = [ "multi-user.target" ];
      after = [ "network.target" ];

      serviceConfig = {
        # "debug" keeps the server in the foreground and logs to the journal.
        ExecStartPre = lib.mkIf (!ownCertificate) generateCertificate;
        ExecStart = lib.concatStringsSep " " ([
          (lib.getExe cfg.package)
          "debug"
          "--configfile=${configFile}"
        ] ++ certificateArguments);
        LoadCredential = lib.mkIf ownCertificate
          ([ "certificate:${cfg.certificateFile}" ]
            ++ lib.optional (cfg.keyFile != null) "key:${cfg.keyFile}");
        StateDirectory = name;
        StateDirectoryMode = "0700";
        Restart = "always";
        RestartSec = "30s";
        LimitNOFILE = 65536;

        AmbientCapabilities = lib.optional privilegedPort "CAP_NET_BIND_SERVICE";
        CapabilityBoundingSet = if privilegedPort then "CAP_NET_BIND_SERVICE" else "";
        # A private user namespace would void the capability on ports below 1024.
        PrivateUsers = !privilegedPort;
        DynamicUser = true;
        LockPersonality = true;
        MemoryDenyWriteExecute = true;
        NoNewPrivileges = true;
        PrivateDevices = true;
        PrivateTmp = true;
        ProtectClock = true;
        ProtectControlGroups = true;
        ProtectHome = true;
        ProtectKernelLogs = true;
        ProtectKernelModules = true;
        ProtectKernelTunables = true;
        ProtectProc = "invisible";
        ProtectSystem = "strict";
        RestrictAddressFamilies = [ "AF_INET" "AF_INET6" "AF_UNIX" ];
        RestrictNamespaces = true;
        RestrictRealtime = true;
        RestrictSUIDSGID = true;
      };
    };

    networking.firewall.allowedTCPPorts = lib.mkIf cfg.openFirewall ports;
  };
}
