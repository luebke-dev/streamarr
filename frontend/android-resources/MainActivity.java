package media.streamarr.app;

import com.getcapacitor.BridgeActivity;

public class MainActivity extends BridgeActivity {
    @Override
    public void onUserLeaveHint() {
        super.onUserLeaveHint();
        media.streamarr.player.PipSupport.INSTANCE.enterIfPlaying(this);
    }
}
