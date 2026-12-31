#!/bin/sh
# Apply after cap sync. Android's generated project is not checked in.
set -eu
assets=$(dirname "$0")
main=$1/app/src/main
res=$main/res
package=$(sed -n 's/^package \([a-zA-Z0-9_.]*\);$/\1/p' "$assets/MainActivity.java")
activity="$main/java/$(printf '%s' "$package" | tr . /)/MainActivity.java"
if [ -z "$package" ] || [ ! -f "$activity" ]; then
  echo "Android package mismatch. Back up the generated platform and regenerate it with cap add android for $package." >&2
  exit 1
fi
cp "$assets/network_security_config.xml" "$res/xml/"
if ! grep -q 'android:networkSecurityConfig=' "$main/AndroidManifest.xml"; then
  sed -i 's|<application|<application android:networkSecurityConfig="@xml/network_security_config" android:usesCleartextTraffic="false"|' "$main/AndroidManifest.xml"
fi
# Upgrade already-generated platforms as well.
sed -i 's/android:usesCleartextTraffic="true"/android:usesCleartextTraffic="false"/g' "$main/AndroidManifest.xml"
sed -i 's/>streamarr.media</>Streamarr</g' "$res/values/strings.xml"
cp "$2" "$res/drawable/streamarr.png"
sed -i 's/#FFFFFF/#081329/' "$res/values/ic_launcher_background.xml"
for icon in "$res"/mipmap-anydpi-v26/ic_launcher*.xml; do
  sed -i 's|@mipmap/ic_launcher_foreground|@drawable/streamarr_foreground|' "$icon"
done
cat > "$res/drawable/streamarr_foreground.xml" <<'XML'
<inset xmlns:android="http://schemas.android.com/apk/res/android"
    android:drawable="@drawable/streamarr" android:inset="17%" />
XML
for icon in "$res"/mipmap-*/ic_launcher.png "$res"/mipmap-*/ic_launcher_round.png; do
  cp "$2" "$icon"
done
for splash in "$res"/drawable*/splash.png; do
  rm -f "$splash"
done
cat > "$res/drawable/splash.xml" <<'XML'
<layer-list xmlns:android="http://schemas.android.com/apk/res/android">
    <item android:drawable="@color/ic_launcher_background" />
    <item android:gravity="center" android:width="112dp" android:height="112dp"
        android:drawable="@drawable/streamarr" />
</layer-list>
XML

# Use the working tree for Kotlin sources and JVM tests, even with cached Yarn file dependencies.
plugin=../../native/android/streamarr-player/android
test -f "$1/$plugin/build.gradle"

# Capacitor 7 generates an API 35 project. Align it with the player on
# every sync, including existing checkouts. Reject unexpected templates.
agp=$(sed -nE "s/.*'com.android.tools.build:gradle:([0-9.]+)'.*/\1/p" "$1/$plugin/build.gradle")
test -n "$agp"
sed -i -E "s/(com\.android\.tools\.build:gradle:)[0-9.]+/\1$agp/" "$1/build.gradle"
grep -Fq "'com.android.tools.build:gradle:$agp'" "$1/build.gradle"
for sdk in compileSdkVersion targetSdkVersion; do
  sed -i "s/$sdk = 35$/$sdk = 36/" "$1/variables.gradle"
  grep -Eq "^[[:space:]]*$sdk = 36$" "$1/variables.gradle"
done
sed -i "s|../node_modules/@streamarr/capacitor-player/android|$plugin|" "$1/capacitor.settings.gradle"
grep -Fq "$plugin" "$1/capacitor.settings.gradle"
cp "$assets/MainActivity.java" "$activity"
if ! grep -q 'supportsPictureInPicture' "$main/AndroidManifest.xml"; then
  sed -i 's|android:launchMode="singleTask"|& android:supportsPictureInPicture="true"|' "$main/AndroidManifest.xml"
fi
grep -q 'supportsPictureInPicture="true"' "$main/AndroidManifest.xml"
if ! grep -q 'android:host="controller"' "$main/AndroidManifest.xml"; then
  sed -i '/android:name="\.MainActivity"/,/<\/activity>/ { /<\/activity>/i\
            <intent-filter>\
                <action android:name="android.intent.action.VIEW" />\
                <category android:name="android.intent.category.DEFAULT" />\
                <category android:name="android.intent.category.BROWSABLE" />\
                <data android:scheme="streamarr" android:host="controller" android:pathPrefix="/" />\
            </intent-filter>
  }' "$main/AndroidManifest.xml"
fi
grep -q 'android:host="controller"' "$main/AndroidManifest.xml"
# MainActivity sets this only on Android 10 and newer, including on an existing generated project.
sed -i '/android:enforceNavigationBarContrast/d' "$res/values/styles.xml"
if ! grep -q 'android:windowBackground' "$res/values/styles.xml"; then
  sed -i '/android:background">@null/a\        <item name="android:windowBackground">@android:color/black</item>' "$res/values/styles.xml"
fi
if ! grep -q 'release-signing.gradle' "$1/app/build.gradle"; then
  printf '\napply from: "../../../native/android/release-signing.gradle"\n' >> "$1/app/build.gradle"
fi
