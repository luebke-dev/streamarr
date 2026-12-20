//! Optional, read-only matching of a 12x12 luminance signature on the
//! default WoW buff bar. No screen pixels leave the compositor.
use gstreamer as gst;
use gstreamer_video::{VideoFormat, VideoInfo};
use serde::Deserialize;

#[derive(Deserialize)]
pub struct Request {
    pub id: u32,
    pub icon: Vec<u8>,
}

pub fn inspect(sample: &gst::Sample, icon: &[u8]) -> Option<bool> {
    let info = VideoInfo::from_caps(sample.caps()?).ok()?;

    let format = info.format();
    let buffer = sample.buffer()?;
    // CUDA surfaces have aligned pitches, e.g. 2560 bytes for a 2404px row.
    // Caps describe visible dimensions, not necessarily the memory layout.
    let (stride, offset) = match buffer.meta::<gstreamer_video::VideoMeta>() {
        Some(meta) => {
            if meta.width() != info.width()
                || meta.height() != info.height()
                || meta.format() != format
            {
                return None;
            }
            (*meta.stride().first()?, *meta.offset().first()?)
        }
        None if sample.caps()?.features(0)?.contains("memory:CUDAMemory") => return None,
        None => (info.stride()[0], info.offset()[0]),
    };
    let stride = usize::try_from(stride).ok()?;
    static LAYOUT: std::sync::Once = std::sync::Once::new();
    LAYOUT.call_once(|| {
        log::info!(
            "Aura plane {:?} {}x{} pitch={} offset={}",
            format,
            info.width(),
            info.height(),
            stride,
            offset
        )
    });
    let map = buffer.map_readable().ok()?;
    let data = map.get(offset..)?;
    let (width, height) = (info.width() as usize, info.height() as usize);
    let bpp = match format {
        VideoFormat::Nv12 => 1,
        VideoFormat::Bgra | VideoFormat::Bgrx | VideoFormat::Rgba | VideoFormat::Rgbx => 4,
        _ => return None,
    };
    if stride < width * bpp || data.len() < stride.checked_mul(height)? {
        return None;
    }
    detect(width, height, icon, |x, y| {
        let p = &data[y * stride + x * bpp..];
        if bpp == 1 {
            return p[0] as f32;
        }
        let (r, b) = if matches!(format, VideoFormat::Bgra | VideoFormat::Bgrx) {
            (2, 0)
        } else {
            (0, 2)
        };
        0.299 * p[r] as f32 + 0.587 * p[1] as f32 + 0.114 * p[b] as f32
    })
}

fn detect(
    width: usize,
    height: usize,
    icon: &[u8],
    pixel: impl Fn(usize, usize) -> f32,
) -> Option<bool> {
    if icon.len() != 144 || !(720..=4320).contains(&height) || width < height * 6 / 5 {
        return None;
    }
    let scale = height as f32 / 1080.;
    let mean = icon.iter().map(|&x| x as f32).sum::<f32>() / 144.;
    let mut reference = [0.; 144];
    for (out, &v) in reference.iter_mut().zip(icon) {
        *out = v as f32 - mean;
    }
    let energy = reference.iter().map(|x| x * x).sum::<f32>();
    if energy < 144. * 64. {
        return None;
    }
    // WoW can change the UI scale at login without resizing the video.
    // Evaluate both layouts before reporting absence. A deliberately wide
    // uncertainty band protects against occluded icons and ambiguous matches.
    let mut best = 0f32;
    let mut visible = false;
    for scale in [scale, scale * 5. / 6.] {
        let cy = (33. * scale).round() as usize;
        let top = (14. * scale).round() as usize;
        let radius = scale.ceil() as usize;
        let centers: [usize; 16] = std::array::from_fn(|slot| {
            width - ((376. + slot as f32 * 46.4) * scale).round() as usize
        });
        let borders = centers
            .iter()
            .filter(|&&cx| {
                (top - radius..=top + radius).any(|y| {
                    let mut count = 0;
                    let mut sum = 0.;
                    for x in cx - 9..cx + 9 {
                        let highlight = pixel(x, y);
                        let edge = highlight - (pixel(x, y - radius) + pixel(x, y + radius)) * 0.5;
                        if edge > 34. && highlight > 105. {
                            count += 1;
                        }
                        sum += edge;
                    }
                    count >= 12 && sum > 18. * 48.
                })
            })
            .count();
        if borders == 0 {
            continue;
        }
        visible |= (2..16).contains(&borders);
        // Scan even slots with a dimmed border. Half-pixel alignment matters
        // for small icons with sharp, high contrast details.
        for cx in centers {
            for dx in -3..=3 {
                for dy in -3..=3 {
                    let x = cx as f32 + dx as f32 * 0.5;
                    let y = cy as f32 + dy as f32 * 0.5;
                    let (mut sum, mut sq, mut dot) = (0., 0., 0.);
                    for (n, &v) in reference.iter().enumerate() {
                        let u = x + ((n % 12) as f32 * 2. - 11.) * scale;
                        let w = y + ((n / 12) as f32 * 2. - 11.) * scale;
                        let (i, j) = (u as usize, w as usize);
                        let (a, b) = (u.fract(), w.fract());
                        let l = (1. - b) * ((1. - a) * pixel(i, j) + a * pixel(i + 1, j))
                            + b * ((1. - a) * pixel(i, j + 1) + a * pixel(i + 1, j + 1));
                        sum += l;
                        sq += l * l;
                        dot += l * v;
                    }
                    let variance = sq - sum * sum / 144.;
                    if variance > 144. * 36. {
                        best = best.max(dot / (energy * variance).sqrt())
                    }
                    if best >= 0.79 {
                        return Some(true);
                    }
                }
            }
        }
    }
    (visible && best < 0.58).then_some(false)
}

#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn occlusion_is_unknown_and_visible_matches_move() {
        let icon: Vec<u8> = (0..144)
            .map(|i| ((i * 73 + i * i * 31) % 251) as u8)
            .collect();
        assert_eq!(detect(2404, 1080, &icon, |_, _| 0.), None);
        let sample = |x: usize, y: usize| {
            if y == 14 && (x.abs_diff(2028) < 10 || x.abs_diff(1982) < 10) {
                200.
            } else {
                0.
            }
        };
        assert_eq!(detect(2404, 1080, &icon, sample), Some(false));
        for cx in [2028, 1982] {
            assert_eq!(
                detect(2404, 1080, &icon, |x, y| {
                    if (cx - 11..cx + 13).contains(&x) && (22..46).contains(&y) {
                        icon[(y - 22) / 2 * 12 + (x + 11 - cx) / 2] as f32
                    } else {
                        sample(x, y)
                    }
                }),
                Some(true)
            )
        }
    }

    #[test]
    fn small_login_layout_with_soft_borders() {
        let pixel = |x: usize, y: usize| {
            if y == 12 && (x.abs_diff(2091) < 10 || x.abs_diff(2052) < 10) {
                140.
            } else if x.abs_diff(2052) < 14 && y.abs_diff(28) < 14 {
                ((x - 2038) * 7 + (y - 14) * 2) as f32
            } else {
                55.
            }
        };
        let icon: Vec<u8> = (0..144)
            .map(|i| (3 + (i % 12) * 14 + (i / 12) * 4) as u8)
            .collect();
        assert_eq!(detect(2404, 1080, &icon, pixel), Some(true));
        assert_eq!(
            detect(2404, 1080, &icon, |x, y| if y > 14 {
                55.
            } else {
                pixel(x, y)
            }),
            Some(false)
        );
    }

    #[test]
    fn nv12_alignment_uses_the_buffer_pitch_and_offset() {
        gst::init().unwrap();
        let info = VideoInfo::builder(VideoFormat::Nv12, 2404, 1080)
            .build()
            .unwrap();
        let stride = 2560usize;
        let offset = 128;
        let mut bytes = vec![40u8; offset + stride * 1620];
        let icon: Vec<u8> = (0..144)
            .map(|i| ((i * 73 + i * i * 31) % 251) as u8)
            .collect();
        for x in 2019..2037 {
            bytes[offset + 14 * stride + x] = 190;
        }
        for y in 22..46 {
            for x in 2017..2041 {
                bytes[offset + y * stride + x] = icon[(y - 22) / 2 * 12 + (x - 2017) / 2];
            }
        }
        let mut buffer = gst::Buffer::from_slice(bytes);
        gstreamer_video::VideoMeta::add_full(
            buffer.make_mut(),
            gstreamer_video::VideoFrameFlags::empty(),
            info.format(),
            2404,
            1080,
            &[offset, offset + stride * 1080],
            &[stride as i32; 2],
        )
        .unwrap();
        let sample = gst::Sample::builder()
            .caps(&info.to_caps().unwrap())
            .buffer(&buffer)
            .build();
        assert_eq!(inspect(&sample, &icon), Some(true));
    }
}
