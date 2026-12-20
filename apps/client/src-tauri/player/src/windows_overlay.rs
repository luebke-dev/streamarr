//! Rasterize the SDL statistics line using an installed Windows font.
use ab_glyph::{point, Font, FontArc, PxScale, ScaleFont};
use std::sync::OnceLock;

/// Return an opaque ARGB8888 surface, matching the Linux overlay texture.
pub fn render(text: &str, warning: bool) -> Option<(Vec<u8>, u32, u32)> {
    static FONT: OnceLock<Option<FontArc>> = OnceLock::new();
    let font = FONT
        .get_or_init(|| {
            let fonts = std::path::PathBuf::from(std::env::var_os("SystemRoot")?).join("Fonts");
            ["segoeui.ttf", "arial.ttf", "consola.ttf"]
                .iter()
                .find_map(|file| FontArc::try_from_vec(std::fs::read(fonts.join(file)).ok()?).ok())
        })
        .as_ref()?;
    let scaled = font.as_scaled(PxScale::from(24.0));
    let (width, height) = (630usize, 42usize);
    let background = [31u8, 23, if warning { 130 } else { 10 }, 255];
    let mut pixels = background.repeat(width * height);
    let mut cursor = 12.0;
    for ch in text.chars() {
        let mut glyph = scaled.scaled_glyph(ch);
        glyph.position = point(cursor, 28.0);
        cursor += scaled.h_advance(glyph.id);
        if let Some(outline) = scaled.outline_glyph(glyph) {
            let origin = outline.px_bounds().min;
            outline.draw(|x, y, coverage| {
                let x = origin.x as i32 + x as i32;
                let y = origin.y as i32 + y as i32;
                if !(0..width as i32).contains(&x) || !(0..height as i32).contains(&y) {
                    return;
                }
                let offset = 4 * (y as usize * width + x as usize);
                for channel in &mut pixels[offset..offset + 3] {
                    let base = f32::from(*channel);
                    *channel = (base + (255.0 - base) * coverage) as u8;
                }
            });
        }
    }
    Some((pixels, width as u32, height as u32))
}
