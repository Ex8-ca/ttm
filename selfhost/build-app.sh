#!/usr/bin/env bash
# Build the forked Omi app (dev flavor) against OUR backend + Firebase Auth emulator.
# Usage: build-app.sh [API_HOST] [API_PORT]   (default: tailnet IP, 8794)
set -euo pipefail
HOST="${1:-ai5080.taila6e2e.ts.net}"; PORT="${2:-8794}"
export JAVA_HOME="${JAVA_HOME:-/home/marc/nvme-data/dev/jdk-21}" ANDROID_HOME="${ANDROID_HOME:-/home/marc/Android/Sdk}"
export PATH=/home/marc/.local/bin:$PATH
cd "$(dirname "$(readlink -f "$0")")/../app"

# prebuilt local (emulator) Firebase config, from setup.sh setup_firebase()
mkdir -p android/app/src/dev android/app/src/prod
cp lib/firebase_options_local.dart lib/firebase_options_dev.dart
cp lib/firebase_options_local.dart lib/firebase_options_prod.dart
cp setup/prebuilt/google-services-local.json android/app/src/dev/google-services.json
cp setup/prebuilt/google-services-local.json android/app/src/prod/google-services.json
cp setup/prebuilt/key.properties android/

cat > .dev.env <<EOF
API_BASE_URL=http://${HOST}:${PORT}/
USE_WEB_AUTH=true
USE_AUTH_CUSTOM_TOKEN=true
EOF

flutter pub get
dart run build_runner build --delete-conflicting-outputs
flutter build apk --debug --flavor dev \
  --dart-define=OMI_APP_PROFILE=local_dev \
  --dart-define=OMI_API_BASE_URL="http://${HOST}:${PORT}/" \
  --dart-define=OMI_FIREBASE_AUTH_EMULATOR_HOST="${HOST}"
ls -l build/app/outputs/flutter-apk/*.apk
