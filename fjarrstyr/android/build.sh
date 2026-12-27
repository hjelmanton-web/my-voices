#!/bin/bash
# Builds and signs Fjarrstyr.apk with Ubuntu's own packages:
#   apt install aapt apksigner zipalign dalvik-exchange libandroid-23-java default-jdk-headless
# Usage: KEYSTORE=/path/to/key.jks KEYPASS=... ./build.sh   (never commit the key)
set -euo pipefail
cd "$(dirname "$0")"
SDK=/usr/lib/android-sdk/platforms/android-23/android.jar
OUT=$(mktemp -d); trap 'rm -rf "$OUT"' EXIT
mkdir "$OUT/classes" "$OUT/stubs" "$OUT/gen"
aapt package -m -J "$OUT/gen" -M AndroidManifest.xml -S res -I "$SDK"
# Ubuntu's SDK is older than ShortcutManager. The stubs only tell the compiler what the phone has.
javac -nowarn -Xlint:-options -encoding UTF-8 -source 8 -target 8 -bootclasspath "$SDK" -d "$OUT/stubs" stubs/android/content/pm/*.java
javac -nowarn -Xlint:-options -encoding UTF-8 -source 8 -target 8 -bootclasspath "$SDK" -classpath "$OUT/stubs" -d "$OUT/classes" src/se/fjarrstyr/app/*.java "$OUT"/gen/se/fjarrstyr/app/R.java
dalvik-exchange --dex --min-sdk-version=26 --output="$OUT/classes.dex" "$OUT/classes"
aapt package -f -M AndroidManifest.xml -S res -I "$SDK" -F "$OUT/app.apk"
(cd "$OUT" && aapt add app.apk classes.dex >/dev/null)
zipalign -f 4 "$OUT/app.apk" "$OUT/aligned.apk"
apksigner sign --ks "$KEYSTORE" --ks-pass env:KEYPASS --min-sdk-version 26 --out ../Fjarrstyr.apk "$OUT/aligned.apk"
rm -f ../Fjarrstyr.apk.idsig
apksigner verify --verbose --min-sdk-version 26 ../Fjarrstyr.apk | grep -E "^Verif|: true"
