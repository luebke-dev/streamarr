#!/bin/sh
# Apply after cap sync. Android's generated project is not checked in.
set -eu
assets=$(dirname "$0")
main=$1/app/src/main
res=$main/res
cp "$assets/network_security_config.xml" "$res/xml/"
if ! grep -q 'android:networkSecurityConfig=' "$main/AndroidManifest.xml"; then
  sed -i 's|<application|<application android:networkSecurityConfig="@xml/network_security_config" android:usesCleartextTraffic="true"|' "$main/AndroidManifest.xml"
fi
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
