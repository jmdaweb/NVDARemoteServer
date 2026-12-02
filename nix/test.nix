module:

{ pkgs, ... }:

let
  # Joins two clients to one channel and checks that a message is relayed.
  relayCheck = pkgs.writeScriptBin "relay-check" ''
    #!${pkgs.python3.interpreter}
    import json
    import socket
    import ssl
    import sys

    context = ssl.create_default_context()
    context.check_hostname = False
    context.verify_mode = ssl.CERT_NONE


    def connect():
        sock = context.wrap_socket(socket.create_connection((sys.argv[1], int(sys.argv[2])), 10))
        reader = sock.makefile("r")
        return sock, reader


    def send(sock, **message):
        sock.sendall((json.dumps(message) + "\n").encode())


    def expect(reader, kind):
        while True:
            message = json.loads(reader.readline())
            if message["type"] == kind:
                return message


    first, first_reader = connect()
    send(first, type="join", channel="test", connection_type="master")
    expect(first_reader, "channel_joined")
    second, second_reader = connect()
    send(second, type="join", channel="test", connection_type="slave")
    expect(second_reader, "channel_joined")
    send(second, type="key", value="relayed")
    assert expect(first_reader, "key")["value"] == "relayed"
  '';
in
{
  name = "nvda-remote-server";

  nodes = {
    # Default configuration, as a new user would enable it.
    server = {
      imports = [ module ];
      services.nvda-remote-server = {
        enable = true;
        openFirewall = true;
      };
    };

    # Own certificate and a privileged port.
    custom = {
      imports = [ module ];
      services.nvda-remote-server = {
        enable = true;
        openFirewall = true;
        certificateFile = "/etc/test-tls/cert.pem";
        keyFile = "/etc/test-tls/key.pem";
        settings = {
          port = 443;
          motd = "hello = world";
        };
      };
      systemd.services.test-tls = {
        requiredBy = [ "nvda-remote-server.service" ];
        before = [ "nvda-remote-server.service" ];
        serviceConfig.Type = "oneshot";
        script = ''
          mkdir -p /etc/test-tls
          cd /etc/test-tls
          umask 077
          ${pkgs.openssl}/bin/openssl req -x509 -newkey ec \
            -pkeyopt ec_paramgen_curve:secp384r1 -nodes -days 1 \
            -subj /CN=custom -keyout key.pem -out cert.pem
        '';
      };
    };

    client.environment.systemPackages = [ relayCheck pkgs.openssl ];
  };

  testScript = ''
    start_all()
    server.wait_for_unit("nvda-remote-server.service")
    server.wait_for_open_port(6837)
    custom.wait_for_unit("nvda-remote-server.service")
    custom.wait_for_open_port(443)
    client.wait_for_unit("multi-user.target")

    client.succeed("relay-check server 6837")
    client.succeed("relay-check custom 443")

    subject = "openssl s_client -connect {} </dev/null 2>/dev/null | openssl x509 -noout -subject"
    assert "NVDARemoteServer" in client.succeed(subject.format("server:6837"))
    assert "custom" in client.succeed(subject.format("custom:443"))

    # The generated certificate survives restarts.
    fingerprint = "openssl s_client -connect server:6837 </dev/null 2>/dev/null | openssl x509 -noout -fingerprint"
    before = client.succeed(fingerprint)
    server.succeed("timeout 60 systemctl restart nvda-remote-server.service")
    server.wait_for_open_port(6837)
    assert client.succeed(fingerprint) == before
    client.succeed("relay-check server 6837")

    server.succeed("journalctl -u nvda-remote-server.service | grep 'NVDA Remote Server is ready'")
  '';
}
