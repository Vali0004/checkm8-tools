{ lib, config, ... }:

let
  cfg = config.hardware.appleMobileDevice or { enable = false; };
in {
  options.hardware.appleMobileDevice.enable = lib.mkEnableOption
    "udev rules granting non-root access to Apple devices in DFU/Recovery/normal mode";

  config = lib.mkIf cfg.enable {
    # Apple USB vendor id is 0x05ac. These cover the modes checkm8 tooling
    # touches: DFU (1227), pwned-DFU (1227 with checkm8), Recovery (1281),
    # and normal/restore. Access is granted to the "plugdev" group; add your
    # user to it (users.users.<you>.extraGroups = [ "plugdev" ]).
    services.udev.extraRules = ''
      # Apple DFU mode
      SUBSYSTEM=="usb", ATTR{idVendor}=="05ac", ATTR{idProduct}=="1227", ATTR{power/control}="on", ENV{ID_MM_DEVICE_IGNORE}="1", MODE="0660", GROUP="plugdev", TAG+="uaccess"
      # Apple Recovery mode
      SUBSYSTEM=="usb", ATTR{idVendor}=="05ac", ATTR{idProduct}=="1281", ATTR{power/control}="on", ENV{ID_MM_DEVICE_IGNORE}="1", MODE="0660", GROUP="plugdev", TAG+="uaccess"
      # Apple normal / restore / WTF modes (catch-all for the vendor)
      SUBSYSTEM=="usb", ATTR{idVendor}=="05ac", ATTR{power/control}="on", ENV{ID_MM_DEVICE_IGNORE}="1", MODE="0660", GROUP="plugdev", TAG+="uaccess"
    '';

    users.groups.plugdev = { };
  };
}
