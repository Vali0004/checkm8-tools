{
  description = "checkm8 host tooling for booting PureDarwin on A8 devices";

  inputs = {
    nixpkgs.url = "github:NixOS/nixpkgs/9ae611a455b90cf061d8f332b977e387bda8e1ca";
    gaster = {
      url = "github:Vali0004/gaster";
      flake = false;
    };
  };

  outputs = { self, nixpkgs, gaster }:
  let
    inherit (nixpkgs) lib;
    forAllSystems = f: lib.genAttrs [ "x86_64-linux" "aarch64-linux" ]
      (system: f system nixpkgs.legacyPackages.${system});
  in {
    packages = forAllSystems (system: pkgs: {
      default = self.packages.${system}.gaster;
      gaster = pkgs.callPackage ./gaster.nix { src = gaster; };
      boot-pongo = pkgs.callPackage ./boot-pongo.nix {
        inherit (self.packages.${system}) gaster;
      };
      checkm8-kmod = pkgs.callPackage ./kmod/checkm8-kmod.nix {
        kernel = pkgs.linux_7_0;
      };
      irecovery = pkgs.libirecovery;
    } // lib.optionalAttrs (system == "x86_64-linux") {
      checkra1n = pkgs.callPackage ./checkra1n.nix { };
    });

    devShells = forAllSystems (system: pkgs: {
      default = pkgs.mkShell {
        packages = [
          self.packages.${system}.gaster
          self.packages.${system}.boot-pongo
          pkgs.libirecovery
          pkgs.usbutils
        ];
      };
    });

    # access to Apple devices in DFU, recovery and normal mode without root
    nixosModules.udev = import ./nixos/apple-usb-udev.nix;
    nixosModules.default = self.nixosModules.udev;
  };
}
