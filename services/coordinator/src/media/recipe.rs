//! Type-checked media jobs. Requests may select a codec, never an executable,
//! arbitrary FFmpeg switches, bind mounts, shell syntax or an output path.
use super::{
    files::{cache_id, safe_id},
    gpu::Gpu,
};
use serde::{Deserialize, Serialize};
use std::path::PathBuf;

#[derive(Clone, Default, Deserialize, Serialize)]
#[serde(default, deny_unknown_fields)]
pub(super) struct Hls {
    pub video_codec: Option<String>,
    audio_codec: Option<String>,
    video_bitrate: Option<String>,
    audio_bitrate: Option<String>,
    start_position: Option<f64>,
    resolution: Option<String>,
    audio_stream_index: Option<u16>,
    subtitle_stream_index: Option<u16>,
    burn_subtitles: bool,
    pub audio_only: bool,
    hdr_source: bool,
    dolby_vision_profile: Option<u8>,
    hls_time: Option<u16>,
    thread_count: u16,
    default_crf: Option<u8>,
}

/// A permanent library copy uses the same encoders as playback. All target
/// paths are derived locally. The source and every library mount stay read-only.
#[derive(Clone, Deserialize, Serialize)]
#[serde(deny_unknown_fields)]
pub(super) struct Optimize {
    video_codec: String,
    #[serde(default)]
    resolution: Option<String>,
    #[serde(default)]
    thread_count: u16,
    #[serde(default)]
    default_crf: Option<u8>,
    container: String,
    remove_audio: Vec<u16>,
    #[serde(default)]
    remove_subtitles: Vec<u16>,
    minimum_savings: u8,
}

impl Optimize {
    pub fn codec(&self) -> Result<&str, &'static str> {
        match self.video_codec.as_str() {
            "hevc" | "h264" | "av1" => Ok(&self.video_codec),
            "copy"
                if self.resolution.is_none()
                    && (!self.remove_audio.is_empty() || !self.remove_subtitles.is_empty()) =>
            {
                Ok("copy")
            }
            _ => Err("Invalid optimization codec"),
        }
    }

    pub fn command(&self, id: &str, gpu: Option<&Gpu>) -> Result<Vec<String>, &'static str> {
        let codec = self.codec()?;
        if !id.strip_prefix("opt-").is_some_and(cache_id)
            || !matches!(self.container.as_str(), "mkv" | "mp4")
            || !(1..=90).contains(&self.minimum_savings)
            || self.remove_subtitles.len() > 256
            || self.remove_subtitles.iter().any(|&i| i >= 256)
            || self.remove_subtitles.windows(2).any(|p| p[0] >= p[1])
            || self.remove_audio.len() > 63
            || self.remove_audio.iter().any(|&i| i >= 64)
            || self.remove_audio.windows(2).any(|p| p[0] >= p[1])
            || (codec == "copy" && gpu.is_some())
        {
            return Err("Invalid optimization request");
        }
        let mut cmd = Vec::new();
        push(
            &mut cmd,
            &[
                "-nostdin",
                "-hide_banner",
                "-loglevel",
                "error",
                "-n",
                "-xerror",
            ],
        );
        configure_device(&mut cmd, gpu)?;
        if self.thread_count > 0 {
            push(
                &mut cmd,
                &["-threads", &self.thread_count.min(128).to_string()],
            );
        }
        push(
            &mut cmd,
            &[
                "-protocol_whitelist",
                "file",
                "-i",
                CONTAINER_INPUT,
                "-map",
                "0",
            ],
        );
        for index in &self.remove_audio {
            push(&mut cmd, &["-map", &format!("-0:a:{index}")]);
        }
        for index in &self.remove_subtitles {
            push(&mut cmd, &["-map", &format!("-0:s:{index}")]);
        }
        // Keep all other streams, chapters, attachments and metadata.
        cmd.insert(
            0,
            if codec == "copy" {
                "0".into()
            } else {
                self.minimum_savings.to_string()
            },
        );
        push(
            &mut cmd,
            &["-map_metadata", "0", "-map_chapters", "0", "-c", "copy"],
        );
        if codec != "copy" {
            Hls {
                video_codec: Some(self.video_codec.clone()),
                resolution: self.resolution.clone(),
                default_crf: self.default_crf,
                ..Hls::default()
            }
            .video(&mut cmd, gpu, false)?;
            if self.thread_count > 0 {
                push(
                    &mut cmd,
                    &["-threads:v", &self.thread_count.min(128).to_string()],
                );
            }
        }
        if self.container == "mp4" {
            push(&mut cmd, &["-movflags", "+faststart"]);
        }
        cmd.push(format!("/temp/.{id}.{}", self.container));
        Ok(cmd)
    }
}

fn bitrate(text: &str) -> Result<u32, &'static str> {
    let (number, factor) = match text.strip_suffix(['m', 'M']) {
        Some(number) => (number, 1000),
        None => (text.strip_suffix(['k', 'K']).unwrap_or(text), 1),
    };
    let n = number
        .parse::<u32>()
        .ok()
        .and_then(|n| n.checked_mul(factor))
        .ok_or("Invalid bitrate")?;
    if !(1..=1_000_000).contains(&n) {
        return Err("Invalid bitrate");
    }
    Ok(n)
}

fn resolution(text: &str) -> Result<(u32, u32), &'static str> {
    let (a, b) = text.split_once('x').ok_or("Invalid resolution")?;
    let (w, h) = (
        a.parse::<u32>().map_err(|_| "Invalid width")?,
        b.parse::<u32>().map_err(|_| "Invalid height")?,
    );
    if !(128..=7680).contains(&w) || !(128..=4320).contains(&h) || w % 2 != 0 || h % 2 != 0 {
        return Err("Invalid dimensions");
    }
    Ok((w, h))
}

fn push(cmd: &mut Vec<String>, options: &[&str]) {
    cmd.extend(options.iter().map(|s| s.to_string()));
}

const CONTAINER_INPUT: &str = "/tmp/streamarr-input";

fn configure_device(cmd: &mut Vec<String>, gpu: Option<&Gpu>) -> Result<(), &'static str> {
    if let Some(device) = gpu {
        if device.engine() == "qsv" {
            let node = device.render.as_ref().ok_or("Missing render device")?;
            push(
                cmd,
                &[
                    "-init_hw_device",
                    &format!("qsv=qsv:hw,child_device={node}"),
                    "-filter_hw_device",
                    "qsv",
                ],
            );
        } else if device.engine() == "vaapi" {
            push(
                cmd,
                &[
                    "-vaapi_device",
                    device.render.as_ref().ok_or("Missing render device")?,
                ],
            );
        }
    }
    Ok(())
}

// The list of compiled FFmpeg encoders is not evidence that a specific GPU
// and its driver support a codec. Exercise the same upload/encoder path as HLS.
fn probe_format(codec: &str) -> &'static str {
    match codec {
        "h264" => "h264",
        "hevc" => "hevc",
        _ => "ivf",
    }
}

pub(super) fn encoder_probe(gpu: Option<&Gpu>, codec: &str) -> Result<Vec<String>, &'static str> {
    let mut cmd = vec![];
    push(
        &mut cmd,
        &["-nostdin", "-v", "error", "-filter_threads", "1"],
    );
    configure_device(&mut cmd, gpu)?;
    push(
        &mut cmd,
        &[
            "-f",
            "lavfi",
            "-i",
            "color=s=320x192:r=25",
            "-frames:v",
            "1",
        ],
    );
    if let Some(device) = gpu {
        Hls {
            video_codec: Some(codec.to_owned()),
            ..Hls::default()
        }
        .video(&mut cmd, Some(device), false)?;
    } else {
        // Generate a tiny independent reference for decode-only hardware.
        let encoder = match codec {
            "h264" => "libx264",
            "hevc" => "libx265",
            "av1" => "libaom-av1",
            "vp9" => "libvpx-vp9",
            _ => return Err("Invalid codec"),
        };
        push(&mut cmd, &["-threads", "1", "-c:v", encoder]);
        if codec == "hevc" {
            push(&mut cmd, &["-x265-params", "pools=none"]);
        }
        if codec == "av1" {
            push(&mut cmd, &["-cpu-used", "8"]);
        }
    }
    push(&mut cmd, &["-f", probe_format(codec), "pipe:1"]);
    Ok(cmd)
}

pub(super) fn decoder_probe(gpu: &Gpu, codec: &str) -> Result<Vec<String>, &'static str> {
    let mut cmd = vec![];
    push(
        &mut cmd,
        &["-v", "error", "-nostdin", "-xerror", "-threads", "1"],
    );
    if gpu.nvidia.is_some() {
        push(&mut cmd, &["-c:v", &format!("{codec}_cuvid")]);
    } else {
        let path = gpu.render.as_deref().ok_or("Missing render device")?;
        push(
            &mut cmd,
            &[
                "-hwaccel",
                "vaapi",
                "-hwaccel_device",
                path,
                "-hwaccel_output_format",
                "vaapi",
            ],
        );
    }
    push(
        &mut cmd,
        &["-f", probe_format(codec), "-i", "pipe:0", "-frames:v", "1"],
    );
    if gpu.nvidia.is_none() {
        // An implicit software fallback has no hardware frames to download.
        push(&mut cmd, &["-vf", "hwdownload,format=nv12"]);
    }
    push(&mut cmd, &["-f", "framecrc", "pipe:1"]);
    Ok(cmd)
}

impl Hls {
    // Profile 5 has an IPT base layer. Treating its planes as YCbCr before
    // the RPU is applied permanently changes the colours.
    pub fn needs_dovi_mapping(&self) -> bool {
        self.dolby_vision_profile == Some(5) && self.codec().is_ok_and(|c| c != "copy")
    }

    fn configure_filters(
        &self,
        cmd: &mut Vec<String>,
        gpu: Option<&Gpu>,
    ) -> Result<(), &'static str> {
        if !self.needs_dovi_mapping() {
            return configure_device(cmd, gpu);
        }
        let vulkan = match gpu {
            Some(card) if card.engine() == "nvenc" => "vulkan=vk:NVIDIA",
            Some(card) => {
                // Derive Vulkan from the selected render node. The final
                // hwupload derives its encoder from that same device chain.
                let node = card.render.as_ref().ok_or("Missing render device")?;
                push(cmd, &["-init_hw_device", &format!("vaapi=va:{node}")]);
                "vulkan=vk@va"
            }
            None => "vulkan=vk:0",
        };
        push(cmd, &["-init_hw_device", vulkan, "-filter_hw_device", "vk"]);
        Ok(())
    }

    pub fn codec(&self) -> Result<&'static str, &'static str> {
        if self.audio_only {
            return Ok("copy");
        }
        match self.video_codec.as_deref().unwrap_or("h264") {
            "h264" => Ok("h264"),
            "hevc" | "h265" => Ok("hevc"),
            "vp9" => Ok("vp9"),
            "av1" => Ok("av1"),
            "copy" if self.burn_subtitles && self.subtitle_stream_index.is_some() => Ok("h264"),
            "copy" => Ok("copy"),
            _ => Err("Invalid video codec"),
        }
    }

    fn video_rate_control(
        &self,
        cmd: &mut Vec<String>,
        codec: &str,
        engine: Option<&str>,
        quality: u8,
    ) -> Result<(), &'static str> {
        let ceiling = self
            .video_bitrate
            .as_deref()
            .filter(|s| !s.is_empty())
            .map(bitrate)
            .transpose()?;
        // Zero can mean lossless (no VBV) or turn CQ off. Keep the cap
        // enforceable for streams while preserving uncapped archive settings.
        let q = self
            .default_crf
            .unwrap_or(quality)
            .clamp(u8::from(ceiling.is_some()), 51)
            .to_string();
        match (engine, codec, ceiling) {
            (Some("nvenc"), _, _) => {
                push(cmd, &["-rc", "vbr", "-cq", &q, "-b:v", "0"]);
            }
            (None, "h264" | "hevc", _) => push(cmd, &["-crf", &q]),
            // Driver support for limiting ICQ/CQP varies. Use the existing
            // bitrate mode on those encoders when a ceiling is required.
            (_, _, Some(kb)) => push(cmd, &["-b:v", &format!("{kb}k")]),
            (Some("qsv"), _, None) => push(cmd, &["-global_quality", &q]),
            (Some("vaapi"), _, None) => push(cmd, &["-qp", &q]),
            (_, _, None) => {
                push(cmd, &["-crf", &q]);
                if codec == "vp9" {
                    push(cmd, &["-b:v", "0"]);
                }
            }
        }
        if let Some(kb) = ceiling {
            push(cmd, &["-maxrate", &format!("{kb}k")]);
            if engine != Some("nvenc") {
                push(cmd, &["-bufsize", &format!("{}k", kb * 2)]);
            }
        }
        Ok(())
    }

    fn video(
        &self,
        cmd: &mut Vec<String>,
        gpu: Option<&Gpu>,
        fast: bool,
    ) -> Result<(), &'static str> {
        let codec = self.codec()?;
        if codec == "copy" {
            push(cmd, &["-c:v", "copy"]);
            return Ok(());
        }
        let engine = gpu.map(Gpu::engine);
        let mut quality = match codec {
            "h264" => 23,
            "hevc" => 28,
            "av1" => 30,
            _ => 31,
        };
        if let Some(engine) = engine {
            push(cmd, &["-c:v", &format!("{codec}_{engine}")]);
            if codec != "h264" {
                quality = 25;
            }
            if engine == "qsv" {
                push(cmd, &["-preset", "medium"]);
            }
            if engine == "nvenc" && fast {
                push(cmd, &["-preset", "p2"]);
            }
        } else {
            push(
                cmd,
                match codec {
                    "h264" => &["-c:v", "libx264", "-preset", "fast"],
                    "hevc" => &["-c:v", "libx265", "-preset", "fast"],
                    "av1" => &[
                        "-c:v",
                        "libsvtav1",
                        "-preset",
                        "8",
                        "-svtav1-params",
                        "fast-decode=1",
                    ],
                    _ => &[
                        "-c:v",
                        "libvpx-vp9",
                        "-deadline",
                        "realtime",
                        "-cpu-used",
                        "4",
                    ],
                },
            );
        }
        if codec == "hevc" {
            push(cmd, &["-tag:v", "hvc1"]);
        }
        self.video_rate_control(cmd, codec, engine, quality)?;
        let size = self
            .resolution
            .as_deref()
            .filter(|s| !s.is_empty())
            .map(resolution)
            .transpose()?;
        let mut filters = Vec::new();
        let dovi = self.needs_dovi_mapping();
        if dovi {
            // Map the original frames (including their per-frame metadata)
            // and resize on the same device, before padding and subtitles.
            let mut filter = String::from("libplacebo=apply_dolbyvision=1:colorspace=bt709:color_primaries=bt709:color_trc=bt709:range=tv:format=yuv420p:tonemapping=bt.2390");
            if let Some((w, h)) = size {
                filter.push_str(&format!(
                    ":w={w}:h={h}:force_original_aspect_ratio=decrease:force_divisible_by=2"
                ));
            }
            filters.push(filter);
        } else if let Some((w, h)) = size {
            filters.push(format!(
                "scale={w}:{h}:force_original_aspect_ratio=decrease:force_divisible_by=2"
            ));
        }
        if self.hdr_source && !dovi {
            filters.push("format=yuv420p10le,zscale=t=linear:npl=100,format=gbrpf32le,zscale=p=bt709,tonemap=tonemap=hable:desat=2,zscale=t=bt709:m=bt709:r=limited,format=yuv420p".into());
        }
        if self.hdr_source || dovi {
            push(
                cmd,
                &[
                    "-colorspace",
                    "bt709",
                    "-color_primaries",
                    "bt709",
                    "-color_trc",
                    "bt709",
                    "-color_range",
                    "tv",
                ],
            );
        }
        if let Some((w, h)) = size {
            filters.push(format!("pad={w}:{h}:(ow-iw)/2:(oh-ih)/2"));
        }
        if self.burn_subtitles {
            if let Some(si) = self.subtitle_stream_index {
                filters.push(format!("subtitles='{CONTAINER_INPUT}':si={si}"));
            }
        }
        if let Some(engine @ ("vaapi" | "qsv")) = engine.filter(|_| dovi) {
            filters.push(format!(
                "format=nv12,hwupload=derive_device={engine}:extra_hw_frames=64"
            ));
        } else if matches!(engine, Some("vaapi" | "qsv")) {
            filters.push("format=nv12,hwupload=extra_hw_frames=64".into());
        } else if codec == "h264" {
            push(cmd, &["-pix_fmt", "yuv420p"]);
        }
        if !filters.is_empty() {
            push(cmd, &["-vf", &filters.join(",")]);
        }
        Ok(())
    }

    pub fn command(
        &self,
        id: &str,
        gpu: Option<&Gpu>,
        fast: bool,
        out: &std::path::Path,
    ) -> Result<Vec<String>, &'static str> {
        if !safe_id(id) {
            return Err("Invalid session");
        }
        let mut cmd = vec![];
        push(
            &mut cmd,
            &["-hide_banner", "-nostdin", "-loglevel", "error", "-y"],
        );
        if self.thread_count > 0 {
            push(
                &mut cmd,
                &["-threads", &self.thread_count.min(128).to_string()],
            );
        }
        self.configure_filters(&mut cmd, gpu)?;
        if let Some(offset) = self.start_position {
            if !offset.is_finite() || !(0.0..=31_536_000.0).contains(&offset) {
                return Err("Invalid position");
            }
            if offset > 0.0 {
                push(&mut cmd, &["-ss", &offset.to_string()]);
            }
        }
        push(
            &mut cmd,
            &["-protocol_whitelist", "file", "-i", CONTAINER_INPUT],
        );
        if !self.audio_only {
            push(&mut cmd, &["-map", "0:v:0"]);
        }
        push(
            &mut cmd,
            &[
                "-map",
                &format!("0:a:{}?", self.audio_stream_index.unwrap_or_default()),
            ],
        );
        let time = self.hls_time.unwrap_or(6).clamp(2, 60);
        if self.audio_only {
            cmd.push("-vn".into());
        } else {
            self.video(&mut cmd, gpu, fast)?;
            if self.codec()? != "copy" {
                push(
                    &mut cmd,
                    &["-force_key_frames", &format!("expr:gte(t,n_forced*{time})")],
                );
                if self.thread_count > 0 {
                    push(
                        &mut cmd,
                        &["-threads", &self.thread_count.min(128).to_string()],
                    );
                }
            }
        }
        let audio = match self.audio_codec.as_deref().unwrap_or("aac") {
            "mp3" => "libmp3lame",
            "aac" => "aac",
            "copy" => "copy",
            "opus" => "libopus",
            _ => return Err("Invalid audio codec"),
        };
        push(&mut cmd, &["-c:a", audio]);
        if audio != "copy" {
            let kb = bitrate(self.audio_bitrate.as_deref().unwrap_or("128k"))?;
            push(&mut cmd, &["-b:a", &format!("{kb}k"), "-ac", "2"]);
        }
        push(
            &mut cmd,
            &[
                "-f",
                "hls",
                "-hls_time",
                &time.to_string(),
                "-hls_playlist_type",
                "event",
                "-hls_flags",
                "independent_segments+temp_file",
                "-hls_segment_filename",
                &out.join(format!("{id}_%03d.ts")).to_string_lossy(),
                &out.join(format!("{id}.m3u8")).to_string_lossy(),
            ],
        );
        Ok(cmd)
    }
}

#[derive(Clone, Deserialize, Serialize)]
#[serde(tag = "kind", rename_all = "snake_case", deny_unknown_fields)]
pub(super) enum Analyze {
    Probe,
    CheckAudio,
    CheckTrailer,
    Cover {
        index: u16,
    },
    Fingerprint {
        duration: u32,
    },
    Blackdetect {
        start: u32,
        duration: u32,
    },
    AudioSample {
        start: u32,
        duration: u16,
        id: String,
    },
}

impl Analyze {
    pub fn command(&self) -> Result<(&'static str, Vec<String>, u64), &'static str> {
        let mut args = Vec::new();
        let program = match self {
            Self::Probe => {
                push(
                    &mut args,
                    &[
                        "-v",
                        "error",
                        "-print_format",
                        "json",
                        "-show_format",
                        "-show_streams",
                        "-show_chapters",
                        "-protocol_whitelist",
                        "file",
                        "-i",
                        CONTAINER_INPUT,
                    ],
                );
                ("ffprobe", 30)
            }
            Self::CheckAudio | Self::CheckTrailer => {
                // A truncated file can advertise its original length in the header.
                // Decode exactly the first audio stream to the null muxer. Count
                // samples from zero so timestamp gaps do not count as played audio.
                push(
                    &mut args,
                    &[
                        "-v",
                        "error",
                        "-nostdin",
                        "-xerror",
                        "-abort_on",
                        "empty_output",
                        "-nostats",
                        "-progress",
                        "pipe:1",
                        "-threads",
                        "1",
                        "-protocol_whitelist",
                        "file",
                        "-i",
                        CONTAINER_INPUT,
                        "-map",
                        "0:a:0",
                        "-af",
                        "asetpts=N/SR/TB",
                    ],
                );
                if matches!(self, Self::CheckTrailer) {
                    push(&mut args, &["-map", "0:v:0", "-vf", "setpts=PTS-STARTPTS"]);
                }
                push(&mut args, &["-f", "null", "-"]);
                ("ffmpeg", 120)
            }
            Self::Cover { index } => {
                push(
                    &mut args,
                    &[
                        "-v",
                        "error",
                        "-nostdin",
                        "-protocol_whitelist",
                        "file",
                        "-i",
                        CONTAINER_INPUT,
                        "-map",
                        &format!("0:{index}"),
                        "-frames:v",
                        "1",
                        "-c:v",
                        "copy",
                        "-f",
                        "image2pipe",
                        "pipe:1",
                    ],
                );
                ("ffmpeg", 12)
            }
            Self::Fingerprint { duration } => {
                push(
                    &mut args,
                    &[
                        "-length",
                        &duration.clamp(&1, &86400).to_string(),
                        "-raw",
                        CONTAINER_INPUT,
                    ],
                );
                ("fpcalc", 300)
            }
            Self::Blackdetect { start, duration } => {
                push(
                    &mut args,
                    &[
                        "-hide_banner",
                        "-nostdin",
                        "-ss",
                        &start.to_string(),
                        "-t",
                        &duration.clamp(&1, &86400).to_string(),
                        "-protocol_whitelist",
                        "file",
                        "-i",
                        CONTAINER_INPUT,
                        "-vf",
                        "blackdetect=d=0.1:pix_th=0.10:pic_th=0.98",
                        "-an",
                        "-f",
                        "null",
                        "-",
                    ],
                );
                ("ffmpeg", 300)
            }
            Self::AudioSample {
                start,
                duration,
                id,
            } => {
                if !cache_id(id) || !(1..=60).contains(duration) {
                    return Err("Invalid sample");
                }
                push(
                    &mut args,
                    &[
                        "-v",
                        "error",
                        "-nostdin",
                        "-ss",
                        &start.to_string(),
                        "-t",
                        &duration.to_string(),
                        "-protocol_whitelist",
                        "file",
                        "-i",
                        CONTAINER_INPUT,
                        "-vn",
                        "-ac",
                        "1",
                        "-ar",
                        "16000",
                        "-f",
                        "wav",
                        "-n",
                        &format!("/temp/shazam_{id}.wav"),
                    ],
                );
                ("ffmpeg", 60)
            }
        };
        Ok((program.0, args, program.1))
    }
}

pub(super) fn sprite_folder(key: &str) -> Result<PathBuf, &'static str> {
    if !cache_id(key) {
        return Err("Invalid cache key");
    }
    Ok(PathBuf::from("/cache/trickplay").join(key))
}
pub(super) fn sprites(output: &std::path::Path) -> Vec<String> {
    let mut args = Vec::new();
    push(
        &mut args,
        &[
            "-v",
            "error",
            "-nostdin",
            "-y",
            "-protocol_whitelist",
            "file",
            "-i",
            CONTAINER_INPUT,
            "-vf",
            "fps=1/10,scale=320:-1,tile=10x10",
            "-c:v",
            "libwebp",
            "-quality",
            "75",
            "-an",
            &output.join("sprite_%03d.webp").to_string_lossy(),
        ],
    );
    args
}

#[cfg(test)]
mod tests {
    use super::*;
    use std::path::Path;

    fn recipe(spec: &Hls, device: Option<&Gpu>) -> Result<Vec<String>, &'static str> {
        spec.command("watch", device, false, Path::new("/temp"))
    }

    fn option<'a>(cmd: &'a [String], name: &str) -> Option<&'a str> {
        cmd.windows(2).find(|p| p[0] == name).map(|p| p[1].as_str())
    }

    const ARCHIVE_ID: &str = "opt-32dace90fdd34fe6bbae2cfcf1690d4e";

    fn archive_spec() -> Optimize {
        serde_json::from_str(r#"{"video_codec":"copy","container":"mkv","remove_audio":[1,3],"remove_subtitles":[2],"minimum_savings":15}"#)
            .unwrap()
    }

    #[test]
    fn optimization_preserves_non_audio_and_never_uses_a_library_output() {
        let task = archive_spec();
        let cmd = task.command(ARCHIVE_ID, None).unwrap();
        let maps: Vec<_> = cmd
            .windows(2)
            .filter(|p| p[0] == "-map")
            .map(|p| p[1].as_str())
            .collect();
        assert_eq!(maps, ["0", "-0:a:1", "-0:a:3", "-0:s:2"]);
        assert_eq!(option(&cmd, "-i"), Some(CONTAINER_INPUT));
        assert_eq!(option(&cmd, "-c"), Some("copy"));
        assert_eq!(option(&cmd, "-map_chapters"), Some("0"));
        assert!(option(&cmd, "-c:v").is_none());
        assert_eq!(cmd.last().unwrap(), &format!("/temp/.{ARCHIVE_ID}.mkv"));
        assert!(cmd.iter().any(|a| a == "-n"));
    }

    #[test]
    fn optimization_reuses_software_and_hardware_encoders() {
        let mut task = archive_spec();
        task.video_codec = "hevc".into();
        task.resolution = Some("1280x720".into());
        task.default_crf = Some(22);
        let cmd = task.command(ARCHIVE_ID, None).unwrap();
        assert_eq!(option(&cmd, "-c:v"), Some("libx265"));
        assert_eq!(option(&cmd, "-crf"), Some("22"));
        assert!(option(&cmd, "-vf").unwrap().contains("scale=1280:720"));
        let card = Gpu::new("NVIDIA", "pci", "gpu".into());
        let hw = task.command(ARCHIVE_ID, Some(&card)).unwrap();
        assert_eq!(option(&hw, "-c:v"), Some("hevc_nvenc"));
        assert_eq!(option(&hw, "-cq"), Some("22"));
    }

    #[test]
    fn optimization_rejects_bad_ids_filters_and_extra_options() {
        let valid = archive_spec();
        for bad in ["../path", "stream", "opt-3"] {
            assert!(valid.command(bad, None).is_err());
        }
        let mut task = archive_spec();
        task.remove_subtitles.clear();
        for indexes in [vec![2, 2], vec![4, 1], vec![80], vec![]] {
            task.remove_audio = indexes;
            assert!(task.command(ARCHIVE_ID, None).is_err());
        }
        task.remove_audio = vec![0];
        task.container = "../output".into();
        assert!(task.command(ARCHIVE_ID, None).is_err());
        task.container = "mp4".into();
        task.resolution = Some("512x288".into());
        assert!(task.command(ARCHIVE_ID, None).is_err());
        task.video_codec = "custom".into();
        assert!(task.command(ARCHIVE_ID, None).is_err());
        assert!(serde_json::from_str::<Optimize>(
            r#"{"container":"mkv","video_codec":"copy","remove_audio":[1],"minimum_savings":15,"command":"ignored"}"#
        )
        .is_err());
    }

    #[test]
    fn encoders_use_the_selected_card_and_consistent_rate_units() {
        let request = Hls {
            video_bitrate: Some("5M".into()),
            ..Default::default()
        };
        for (vendor, engine) in [("Intel", "qsv"), ("AMD", "vaapi"), ("NVIDIA", "nvenc")] {
            let mut gpu = Gpu::new(vendor, "pci", vendor.into());
            gpu.render = Some("/dev/dri/renderD129".into());
            let cmd = recipe(&request, Some(&gpu)).unwrap();
            assert_eq!(option(&cmd, "-c:v").unwrap(), format!("h264_{engine}"));
            assert_eq!(option(&cmd, "-maxrate"), Some("5000k"));
            if engine == "nvenc" {
                assert_eq!(option(&cmd, "-cq"), Some("23"));
                assert_eq!(option(&cmd, "-rc"), Some("vbr"));
                assert_eq!(option(&cmd, "-b:v"), Some("0"));
            } else {
                assert_eq!(option(&cmd, "-b:v"), Some("5000k"));
                assert_eq!(option(&cmd, "-bufsize"), Some("10000k"));
            }
            if engine != "nvenc" {
                assert!(cmd.iter().any(|a| a.contains("renderD129")));
                assert!(option(&cmd, "-vf").unwrap().contains("hwupload"));
            } else {
                assert_eq!(option(&cmd, "-vf"), None);
            }
        }
        let cmd = recipe(&request, None).unwrap();
        assert_eq!(option(&cmd, "-c:v"), Some("libx264"));
        assert_eq!(option(&cmd, "-crf"), Some("23"));
        assert_eq!(option(&cmd, "-maxrate"), Some("5000k"));
        assert_eq!(option(&cmd, "-bufsize"), Some("10000k"));
        assert_eq!(option(&cmd, "-b:v"), None);
        assert_eq!(option(&cmd, "-protocol_whitelist"), Some("file"));
        assert_eq!(option(&cmd, "-i"), Some(CONTAINER_INPUT));
        assert_eq!(
            option(&cmd, "-hls_segment_filename"),
            Some("/temp/watch_%03d.ts")
        );
        assert_eq!(cmd.last().unwrap(), "/temp/watch.m3u8");
    }

    #[test]
    fn nvenc_uses_the_ceiling_with_the_host_quality_and_skips_copy() {
        let gpu = Gpu::new("NVIDIA", "pci", "NVIDIA".into());
        let mut job = Hls {
            video_bitrate: Some("30000k".into()),
            default_crf: Some(19),
            ..Default::default()
        };
        for codec in ["h264", "hevc", "av1"] {
            job.video_codec = Some(codec.into());
            let cmd = recipe(&job, Some(&gpu)).unwrap();
            assert_eq!(option(&cmd, "-cq"), Some("19"));
            assert_eq!(option(&cmd, "-maxrate"), Some("30000k"));
            assert_eq!(option(&cmd, "-b:v"), Some("0"));
        }
        job.video_codec = Some("copy".into());
        let cmd = recipe(&job, None).unwrap();
        assert_eq!(option(&cmd, "-maxrate"), None);
        assert_eq!(option(&cmd, "-crf"), None);
    }

    #[test]
    fn subtitles_force_encoding_after_tonemapping_and_before_upload() {
        let mut gpu = Gpu::new("AMD", "pci", "AMD".into());
        gpu.render = Some("/dev/dri/renderD128".into());
        let request = Hls {
            video_codec: Some("copy".into()),
            resolution: Some("1280x720".into()),
            burn_subtitles: true,
            subtitle_stream_index: Some(3),
            hdr_source: true,
            ..Default::default()
        };
        let cmd = recipe(&request, Some(&gpu)).unwrap();
        assert_eq!(option(&cmd, "-c:v"), Some("h264_vaapi"));
        let filters = option(&cmd, "-vf").unwrap();
        let indices = [
            "scale=1280:720",
            "tonemap=",
            "pad=1280:720",
            "subtitles='/tmp/streamarr-input':si=3",
            "hwupload",
        ]
        .map(|s| filters.find(s).unwrap());
        assert!(indices.windows(2).all(|p| p[0] < p[1]));
    }

    #[test]
    fn profile_5_maps_before_padding_and_subtitles_even_for_hevc() {
        let card = Gpu::new("NVIDIA", "pci", "gpu".into());
        let request = Hls {
            video_codec: Some("hevc".into()),
            dolby_vision_profile: Some(5),
            hdr_source: true,
            resolution: Some("1920x1080".into()),
            burn_subtitles: true,
            subtitle_stream_index: Some(0),
            ..Default::default()
        };
        let cmd = recipe(&request, Some(&card)).unwrap();
        assert_eq!(option(&cmd, "-init_hw_device"), Some("vulkan=vk:NVIDIA"));
        assert_eq!(option(&cmd, "-c:v"), Some("hevc_nvenc"));
        assert_eq!(option(&cmd, "-color_trc"), Some("bt709"));
        let filters = option(&cmd, "-vf").unwrap();
        assert!(filters.starts_with("libplacebo=apply_dolbyvision=1"));
        assert!(filters.contains(":w=1920:h=1080:"));
        assert!(filters.contains(",pad=1920:1080:(ow-iw)/2:(oh-ih)/2,subtitles="));
        assert!(!filters.contains("zscale"));
        let cmd = recipe(&request, None).unwrap();
        assert_eq!(option(&cmd, "-init_hw_device"), Some("vulkan=vk:0"));
        for (vendor, engine) in [("Intel", "qsv"), ("AMD", "vaapi")] {
            let mut gpu = Gpu::new(vendor, "pci", vendor.into());
            gpu.render = Some("/dev/dri/renderD129".into());
            let cmd = recipe(&request, Some(&gpu)).unwrap();
            assert!(cmd.iter().any(|a| a == "vulkan=vk@va"));
            assert!(option(&cmd, "-vf")
                .unwrap()
                .contains(&format!("derive_device={engine}")));
        }
    }

    #[test]
    fn hdr_mapping_depends_on_source_and_encoding_not_output_codec() {
        for codec in ["h264", "hevc", "vp9", "av1"] {
            let request = Hls {
                video_codec: Some(codec.into()),
                hdr_source: true,
                ..Default::default()
            };
            let cmd = recipe(&request, None).unwrap();
            assert!(option(&cmd, "-vf")
                .unwrap()
                .contains("tonemap=tonemap=hable"));
            assert_eq!(option(&cmd, "-colorspace"), Some("bt709"));
            assert_eq!(option(&cmd, "-init_hw_device"), None);
        }
    }

    #[test]
    fn copy_and_music_do_not_start_video_encoders() {
        let request = Hls {
            video_codec: Some("copy".into()),
            hdr_source: true,
            dolby_vision_profile: Some(5),
            audio_codec: Some("opus".into()),
            audio_stream_index: Some(1),
            ..Default::default()
        };
        let cmd = recipe(&request, None).unwrap();
        assert_eq!(option(&cmd, "-c:v"), Some("copy"));
        assert_eq!(option(&cmd, "-vf"), None);
        assert_eq!(option(&cmd, "-init_hw_device"), None);
        assert_eq!(option(&cmd, "-colorspace"), None);
        assert_eq!(option(&cmd, "-force_key_frames"), None);
        let audio = recipe(
            &Hls {
                audio_only: true,
                ..request
            },
            None,
        )
        .unwrap();
        assert_eq!(option(&audio, "-map"), Some("0:a:1?"));
        assert_eq!(option(&audio, "-c:a"), Some("libopus"));
        assert_eq!(option(&audio, "-c:v"), None);
        assert!(audio.contains(&"-vn".into()));
    }

    #[test]
    fn audio_validation_decodes_one_local_stream_without_creating_media() {
        let trailer: Analyze = serde_json::from_str(r#"{"kind":"check_trailer"}"#).unwrap();
        let (_, trailer_args, _) = trailer.command().unwrap();
        for stream in ["0:v:0", "0:a:0"] {
            assert!(trailer_args.iter().any(|arg| arg == stream));
        }
        let operation: Analyze = serde_json::from_str(r#"{"kind":"check_audio"}"#).unwrap();
        let (tool, args, seconds) = operation.command().unwrap();
        assert_eq!((tool, seconds), ("ffmpeg", 120));
        assert_eq!(option(&args, "-protocol_whitelist"), Some("file"));
        assert_eq!(option(&args, "-i"), Some(CONTAINER_INPUT));
        assert_eq!(option(&args, "-map"), Some("0:a:0"));
        assert_eq!(option(&args, "-progress"), Some("pipe:1"));
        assert_eq!(option(&args, "-af"), Some("asetpts=N/SR/TB"));
        assert_eq!(option(&args, "-f"), Some("null"));
        assert!(args.contains(&"-xerror".to_owned()));
        assert!(args.contains(&"-nostdin".to_owned()));
    }

    #[test]
    fn reject_invalid_specs_before_invoking_ffmpeg() {
        use serde_json::json;
        for invalid in [
            json!({"video_codec":"unknown"}),
            json!({"audio_codec":"-i"}),
            json!({"resolution":"1920x1081"}),
            json!({"start_position":-1.0}),
            json!({"audio_bitrate":"9000000000M"}),
            json!({"video_bitrate":"12k;test"}),
        ] {
            let hls = serde_json::from_value(invalid).unwrap();
            assert!(recipe(&hls, None).is_err());
        }
        assert!(serde_json::from_value::<Hls>(json!({"args":["-i"]})).is_err());
        assert!(Hls::default()
            .command("../watch", None, false, Path::new("/temp"))
            .is_err());
        assert!(sprite_folder("../sprites").is_err());
        assert!(Analyze::AudioSample {
            start: 0,
            duration: 1,
            id: "../audio".into()
        }
        .command()
        .is_err());
        let (tool, cmd, _) = Analyze::Cover { index: 3 }.command().unwrap();
        assert_eq!(tool, "ffmpeg");
        assert_eq!(option(&cmd, "-map"), Some("0:3"));
        assert_eq!(option(&cmd, "-protocol_whitelist"), Some("file"));
    }
}
