{ stdenvNoCC
, lib
, makeWrapper
, python3
, gaster
}:

stdenvNoCC.mkDerivation {
  pname = "boot-pongo";
  version = "0.1";

  src = ./boot-pongo.py;
  dontUnpack = true;

  nativeBuildInputs = [ makeWrapper ];
  buildInputs = [ python3 ];

  installPhase = ''
    runHook preInstall
    install -Dm755 $src $out/bin/boot-pongo
    wrapProgram $out/bin/boot-pongo --prefix PATH : ${lib.makeBinPath [ gaster ]}
    runHook postInstall
  '';

  meta = {
    description = "Boot PongoOS on an A8 device from DFU mode";
    license = lib.licenses.mit;
    platforms = lib.platforms.linux;
    mainProgram = "boot-pongo";
  };
}
