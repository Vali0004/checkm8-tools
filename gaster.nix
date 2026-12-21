{ stdenv
, lib
, src
, xxd
, openssl
}:

stdenv.mkDerivation {
  pname = "gaster";
  version = "0-unstable-${src.shortRev or "local"}";

  inherit src;

  nativeBuildInputs = [ xxd ];
  buildInputs = [ openssl ];

  buildFlags = [ "linux" ];

  installPhase = ''
    runHook preInstall
    install -Dm755 gaster $out/bin/gaster
    runHook postInstall
  '';

  meta = {
    description = "checkm8 boot ROM exploit, with a Linux usbfs backend";
    homepage = "https://github.com/Vali0004/gaster";
    license = lib.licenses.asl20;
    platforms = lib.platforms.linux;
    mainProgram = "gaster";
  };
}
