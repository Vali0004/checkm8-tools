# checkm8-tools

Linux host tooling for booting [PongoOS](https://github.com/Vali0004/PongoOS), and later
[PureDarwin](https://github.com/PureDarwin/PureDarwin), on A8 devices through checkm8.
Developed on an iPod Touch 6 (N102, `t7000`).

| Path | What it is |
| --- | --- |
| `gaster.nix` | [gaster](https://github.com/Vali0004/gaster), a fork with a Linux usbfs backend |
| `checkra1n.nix` | the official checkra1n 0.12.4 binary, x86_64 only |
| `nixos/` | udev rules for using Apple devices without root |
| `kmod/` | experimental kernel module for cancelling USB transfers, builds but has never been run |

## Usage

Put the device in DFU mode, then:

```sh
nix run .#gaster -- pwn
nix run .#irecovery -- -q
```

`gaster` finds the timing by itself, including on hosts that move only one packet per
millisecond. It does not need the kernel module. `GASTER_BACKEND=usbfs` ignores the module
when it is loaded.

To work on a local gaster checkout:

```sh
nix build .#gaster --override-input gaster path:../gaster --no-write-lock-file
```

For access without root, on NixOS:

```nix
imports = [ checkm8-tools.nixosModules.udev ];
hardware.appleMobileDevice.enable = true;
users.users.<you>.extraGroups = [ "plugdev" ];
```

## Licence

MIT, except for `kmod/`, which is GPL-2.0-only. gaster is Apache-2.0. Apple firmware is
not included and must not be added.
