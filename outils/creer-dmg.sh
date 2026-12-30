#!/bin/bash
# Compile l'app et crée dist/Mes-Offres.dmg
set -euo pipefail
cd -- "$(dirname -- "$0")/.."
travail="$(mktemp -d)"
xcodebuild -project MesOffres.xcodeproj -scheme MesOffres -configuration Release -derivedDataPath "$travail/build" build
mkdir -p dist "$travail/dmg"
ditto "$travail/build/Build/Products/Release/Mes Offres.app" "$travail/dmg/Mes Offres.app"
ln -s /Applications "$travail/dmg/Applications"
hdiutil create -volname "Mes Offres" -srcfolder "$travail/dmg" -format ULMO -ov dist/Mes-Offres.dmg
