# Capacitor keeps its annotations on the bridge classes it reflects into, and Media3's
# track selection is reachable from those classes. Without this the release build with R8
# would strip the @PluginMethod methods and every call would fail with "not implemented".
-keep @com.getcapacitor.annotation.CapacitorPlugin class * { *; }
-keep class media.streamarr.player.** { *; }
