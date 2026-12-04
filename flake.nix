{
  description = "Relay server for NVDA Remote";

  inputs.nixpkgs.url = "github:NixOS/nixpkgs/nixos-unstable";

  outputs = { self, nixpkgs }:
    let
      linux = [ "x86_64-linux" "aarch64-linux" ];
      forSystems = systems: f:
        nixpkgs.lib.genAttrs systems (system: f nixpkgs.legacyPackages.${system});
    in
    {
      packages = forSystems (linux ++ [ "aarch64-darwin" ]) (pkgs: rec {
        nvda-remote-server = pkgs.callPackage ./nix/package.nix { };
        default = nvda-remote-server;
      });

      nixosModules = rec {
        nvda-remote-server = ./nix/module.nix;
        default = nvda-remote-server;
      };

      checks = forSystems linux (pkgs: {
        module = pkgs.testers.runNixOSTest (import ./nix/test.nix self.nixosModules.default);
      });
    };
}
