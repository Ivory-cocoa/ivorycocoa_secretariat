#!/usr/bin/env bash
# ─────────────────────────────────────────────────────────────────────────────
# Version web (PWA, iPhone) de « Remise des chèques », servie par Odoo à
# https://odoo.ivorycocoa.ci/secretariat/app/ (même origine que l'API).
#
# Usage :
#   ./build_pwa.sh            # puis publier le zip dans Odoo :
#                             # Secrétariat › Configuration ›
#                             # Application web (iPhone)
#   ./build_pwa.sh --clean    # flutter clean avant
#
# Sortie : dist/remise_cheques-v<version>+<build>-web.zip + taille + SHA-256.
# Le serveur est celui qui sert la page : rien à régler pour un essai (le
# même zip vaut pour icp_dev_db et la production).
# ─────────────────────────────────────────────────────────────────────────────
set -euo pipefail

BASE_HREF="/secretariat/app/"
HERE="$(cd "$(dirname "$0")" && pwd)"
cd "$HERE"

VERSION_FULL="$(grep -E '^version:' pubspec.yaml | awk '{print $2}')"
VERSION="${VERSION_FULL%%+*}"
BUILD="${VERSION_FULL##*+}"
CONFIG_VERSION="$(grep -E "String version = '" lib/core/config.dart | grep -oE "[0-9]+\.[0-9]+\.[0-9]+")"
CONFIG_BUILD="$(grep -E "int versionCode = " lib/core/config.dart | grep -oE "[0-9]+")"
if [[ "$CONFIG_VERSION" != "$VERSION" || "$CONFIG_BUILD" != "$BUILD" ]]; then
  echo "⚠️  pubspec.yaml ($VERSION_FULL) ≠ config.dart ($CONFIG_VERSION+$CONFIG_BUILD)"
  exit 1
fi

if [[ "${1:-}" == "--clean" ]]; then
  flutter clean
fi
flutter pub get >/dev/null

# Ressources de Flutter (CanvasKit) servies par Odoo, pas par un CDN : la
# PWA s'ouvre hors ligne et ne dépend d'aucun autre site.
flutter build web --release \
  --base-href "$BASE_HREF" \
  --no-web-resources-cdn \
  --no-source-maps \
  --no-wasm-dry-run

OUT="build/web"
rm -f "$OUT/flutter_service_worker.js"   # remplacé par sw.js
# Inutiles pour cette construction (JavaScript + CanvasKit) : symboles de
# débogage et moteurs de rendu WebAssembly (skwasm, wimp).
find "$OUT" -name '*.symbols' -delete
rm -f "$OUT"/canvaskit/skwasm* "$OUT"/canvaskit/wimp* "$OUT/.last_build_id"
for f in index.html flutter_bootstrap.js main.dart.js sw.js manifest.json version.json; do
  [[ -s "$OUT/$f" ]] || { echo "⚠️  $f absent de $OUT"; exit 1; }
done
grep -q "<base href=\"$BASE_HREF\">" "$OUT/index.html" \
  || { echo "⚠️  base href ≠ $BASE_HREF"; exit 1; }
grep -q "\"build_number\":\"$BUILD\"" "$OUT/version.json" \
  || { echo "⚠️  version.json ne porte pas le build $BUILD"; exit 1; }

mkdir -p dist
ZIP="dist/remise_cheques-v${VERSION}+${BUILD}-web.zip"
rm -f "$ZIP"
(cd "$OUT" && zip -qr -X "$HERE/$ZIP" .)

SIZE="$(du -h "$ZIP" | cut -f1)"
SHA="$(shasum -a 256 "$ZIP" | cut -d' ' -f1)"
echo
echo "── $ZIP"
echo "   Taille : $SIZE"
echo "   SHA-256 : $SHA"
echo "   À publier dans Odoo : Secrétariat › Configuration › Application web (iPhone)"
