fn main() {
    // WebKit's GStreamer GL sink can crash the entire UI process during
    // camera capture. This setting is scoped to web video, leaving the
    // native game surface and mpv on their existing render paths.
    #[cfg(all(feature = "gamestream", target_os = "linux"))]
    if std::env::var_os("WEBKIT_GST_DISABLE_GL_SINK").is_none() {
        std::env::set_var("WEBKIT_GST_DISABLE_GL_SINK", "1");
    }
    streamarr_media_lib::run()
}
