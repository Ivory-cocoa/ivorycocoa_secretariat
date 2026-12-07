#!/usr/bin/env bash
# ─────────────────────────────────────────────────────────────────────────────
# Build de l'APK release « Remise des chèques » (secrétariats ICP).
#
# Usage :
#   ./build_apk.sh                                  # serveur de production
#   BASE_URL=http://192.168.1.20:8069 ./build_apk.sh   # APK de TEST
#   ./build_apk.sh --clean                          # flutter clean avant
#
# Sortie : dist/remise_cheques-v<version>.apk + taille + SHA-256
# (à publier dans Odoo : Applications mobiles).
# ─────────────────────────────────────────────────────────────────────────────
set -euo pipefail

PROD_URL="https://odoo.ivorycocoa.ci"
BASE_URL="${BASE_URL:-$PROD_URL}"
BASE_URL="${BASE_URL%/}"
TARGET_PLATFORMS="${TARGET_PLATFORMS:-android-arm64}"

HERE="$(cd "$(dirname "$0")" && pwd)"
cd "$HERE"

VERSION_FULL="$(grep -E '^version:' pubspec.yaml | awk '{print $2}')"
VERSION="${VERSION_FULL%%+*}"
CONFIG_VERSION="$(grep -E "String version = '" lib/core/config.dart | grep -oE "[0-9]+\.[0-9]+\.[0-9]+")"
if [[ "$CONFIG_VERSION" != "$VERSION" ]]; then
  echo "⚠️  pubspec.yaml ($VERSION) ≠ config.dart (version = $CONFIG_VERSION)"
  exit 1
fi

# Signature : clé de publication ICP (SHA-256 66d28c…) si android/key.properties
# existe, sinon clé de débogage — APK d'essai, à ne JAMAIS diffuser.
if [[ -f android/key.properties ]]; then
  STORE="$(grep -E '^storeFile=' android/key.properties | cut -d= -f2-)"
  if [[ ! -r "$STORE" ]]; then
    echo "⚠️  Clé de signature introuvable : $STORE"
    exit 1
  fi
  SIGNATURE="clé de publication ICP"
else
  SIGNATURE="clé de DÉBOGAGE (essai seulement, ne pas diffuser)"
fi

# Tout autre serveur que la production donne un APK de TEST distinct :
# identifiant .test, nom « (test) », HTTP non chiffré autorisé.
SUFFIX=""
if [[ "$BASE_URL" != "$PROD_URL" ]]; then
  export RC_TEST_BUILD=1
  SUFFIX="-test"
  echo "⚠️  Serveur de test ($BASE_URL) : APK de TEST, à ne pas diffuser."
fi

echo "── Remise des chèques v$VERSION — serveur $BASE_URL — cibles $TARGET_PLATFORMS"
echo "── Signature : $SIGNATURE"
[[ "${1:-}" == "--clean" ]] && flutter clean
flutter pub get
# Code au format `dart format` (formatage à l'enregistrement : .vscode/settings.json).
dart format --output=none --set-exit-if-changed lib test >/dev/null \
  || { echo "⚠️  Fichiers non formatés. Corriger avec : dart format lib test"; exit 1; }
flutter analyze
flutter test
flutter build apk --release --target-platform "$TARGET_PLATFORMS" \
  --dart-define=BASE_URL="$BASE_URL"

mkdir -p dist
OUT="dist/remise_cheques-v$VERSION$SUFFIX.apk"
cp build/app/outputs/flutter-apk/app-release.apk "$OUT"
echo "── $OUT"
ls -lh "$OUT" | awk '{print "   Taille : " $5}'
echo "   SHA-256 : $(shasum -a 256 "$OUT" | awk '{print $1}')"
