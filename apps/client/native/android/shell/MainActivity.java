package dev.luebke.streamarr;

import com.getcapacitor.BridgeActivity;
import com.getcapacitor.PluginHandle;
import media.streamarr.player.StreamarrPlayerPlugin;

public class MainActivity extends BridgeActivity {
    @Override
    public void onCreate(android.os.Bundle state) {
        super.onCreate(state);
        if (android.os.Build.VERSION.SDK_INT >= android.os.Build.VERSION_CODES.Q) {
            getWindow().setNavigationBarContrastEnforced(false);
        }
    }

    private void stopBroadcastDevices() {
        if (bridge != null) bridge.triggerWindowJSEvent("streamarr-stop-capture");
    }

    private StreamarrPlayerPlugin player() {
        PluginHandle handle = bridge == null ? null : bridge.getPlugin("StreamarrPlayer");
        return handle == null ? null : (StreamarrPlayerPlugin) handle.getInstance();
    }

    @Override
    public boolean dispatchKeyEvent(android.view.KeyEvent event) {
        StreamarrPlayerPlugin plugin = player();
        return (plugin != null && plugin.padKey(event)) || super.dispatchKeyEvent(event);
    }

    @Override
    public boolean dispatchGenericMotionEvent(android.view.MotionEvent event) {
        StreamarrPlayerPlugin plugin = player();
        return (plugin != null && plugin.padMotion(event)) || super.dispatchGenericMotionEvent(event);
    }

    @Override
    public void onUserLeaveHint() {
        super.onUserLeaveHint();
        stopBroadcastDevices();
        StreamarrPlayerPlugin plugin = player();
        if (plugin != null) plugin.enterPictureInPicture();
    }

    @Override
    public void onPictureInPictureModeChanged(boolean active, android.content.res.Configuration config) {
        super.onPictureInPictureModeChanged(active, config);
        if (active) stopBroadcastDevices();
        StreamarrPlayerPlugin plugin = player();
        if (plugin != null) plugin.systemPipChanged(active);
    }
}
