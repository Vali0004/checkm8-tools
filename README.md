# checkm8-tools

Linux host tooling for booting [PongoOS](https://github.com/Vali0004/PongoOS), and later
[PureDarwin](https://github.com/PureDarwin/PureDarwin), on A8 devices through checkm8.
Developed on an iPod Touch 6 (N102, `t7000`).

| Path | What it is |
| --- | --- |
| `boot-pongo.py` | boots PongoOS from DFU mode, without an Apple kernel |
| `gaster.nix` | [gaster](https://github.com/Vali0004/gaster), a fork with a Linux usbfs backend |
| `checkra1n.nix` | the official checkra1n 0.12.4 binary, x86_64 only |
| `nixos/` | udev rules for using Apple devices without root |
| `kmod/` | experimental kernel module for cancelling USB transfers, builds but has never been run |

## Usage

Boot PongoOS, load a module and run its command:

```sh
nix run .#boot-pongo -- -f <firmware folder> -p Pongo.raw.bin -m pd_hello -c hello
```

It waits for DFU mode and does the rest by itself. If PongoOS is already running, it only
loads the modules and runs the commands. `PONGO_FIRMWARE` and `PONGO_IMAGE` set the first two
options. Nothing is written to the device's storage.

The firmware folder needs these files from an IPSW for the device, still encrypted, and a
ticket. Any ticket that Apple signed for the A8 works, it does not have to match the device.
The decrypted files are kept in the same folder.

| File | From |
| --- | --- |
| `iBSS.*.im4p`, `iBEC.*.im4p` | `Firmware/dfu` |
| `DeviceTree.*.im4p` | `Firmware/all_flash` |
| `*.im4m` | an APTicket |

Only iOS 12.5.8 on the N102 has been tested. The other tools can be used directly:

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
