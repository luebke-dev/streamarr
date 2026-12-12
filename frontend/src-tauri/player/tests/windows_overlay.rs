#![cfg(all(windows, feature = "spike"))]

use streamarr_desktop_player::windows_overlay::render;

#[test]
fn renders_stats_and_loss_warning_with_system_font() {
    let line = "5120 × 1440   60 FPS   35.0 Mbit/s   RTP −2   Pad → Maus";
    let (image, w, h) = render(line, false).expect("Windows UI font");
    let (warning, _, _) = render(line, true).unwrap();
    assert_eq!(image.len(), (w * h * 4) as usize);
    assert!(warning[2] > image[2]);
    for pixels in [image, warning] {
        assert!(pixels.chunks_exact(4).all(|p| p[3] == 255));
        assert!(pixels.chunks_exact(4).filter(|p| p[0] > 180).count() > 200);
        assert!(pixels
            .chunks_exact(4)
            .skip((w - 1) as usize)
            .step_by(w as usize)
            .all(|p| p[0] == 31));
    }
}
