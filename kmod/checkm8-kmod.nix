{ stdenv, lib, kernel }:

stdenv.mkDerivation {
  pname = "checkm8-kmod";
  version = "0.1";

  src = ./.;

  nativeBuildInputs = kernel.moduleBuildDependencies;

  makeFlags = [
    "KDIR=${kernel.dev}/lib/modules/${kernel.modDirVersion}/build"
  ];

  installPhase = ''
    install -Dm644 checkm8_usb.ko $out/lib/modules/${kernel.modDirVersion}/extra/checkm8_usb.ko
    install -Dm644 checkm8_usbh.h $out/include/checkm8_usbh.h
  '';

  meta = with lib; {
    description = "Kernel module for precise USB control transfer abort (checkm8)";
    license = licenses.gpl2Only;
    platforms = platforms.linux;
  };
}
