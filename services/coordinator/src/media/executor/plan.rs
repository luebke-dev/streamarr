//! Declarative requests shared with the runtime. No argv, environment,
//! device paths or output paths can be supplied over the socket.
use super::{Capture, Gpu, TIME_LIMIT};
use crate::media::recipe::{self, Analyze, Hls, Optimize};
use serde::{Deserialize, Serialize};
use std::collections::HashSet;
use std::path::Path;

#[derive(Clone, Deserialize, Serialize)]
#[serde(deny_unknown_fields)]
pub(in crate::media) enum Plan {
    Encoders,
    Codecs {
        compiled: HashSet<String>,
    },
    Analysis(Analyze),
    Hls {
        session: String,
        settings: Hls,
        fast: bool,
    },
    Optimize {
        session: String,
        settings: Optimize,
    },
    Sprites {
        key: String,
    },
}

impl Plan {
    pub(super) fn nvidia_capabilities(&self) -> &'static str {
        if matches!(self, Self::Hls { settings, .. } if settings.needs_dovi_mapping()) {
            "compute,video,utility,graphics"
        } else {
            "compute,video,utility"
        }
    }

    pub(super) fn input_required(&self) -> bool {
        !matches!(self, Self::Encoders | Self::Codecs { .. })
    }

    pub(super) fn writer(&self) -> Option<&str> {
        match self {
            Self::Hls { session, .. } | Self::Optimize { session, .. } => Some(session),
            Self::Sprites { key } => Some(key),
            _ => None,
        }
    }

    pub(super) fn command(
        &self,
        gpu: Option<&Gpu>,
    ) -> Result<(Vec<String>, Capture, u64), &'static str> {
        if gpu.is_some()
            && !matches!(
                self,
                Self::Codecs { .. } | Self::Hls { .. } | Self::Optimize { .. }
            )
        {
            return Err("Unexpected media GPU");
        }
        let (tool, args, capture, limit) = match self {
            Self::Encoders => (
                "ffmpeg",
                vec!["-hide_banner".into(), "-encoders".into()],
                Capture::Stdout,
                180,
            ),
            Self::Codecs { compiled } => (
                "codecs",
                gpu.ok_or("Missing GPU")?.probe_arguments(compiled),
                Capture::Stdout,
                75,
            ),
            Self::Analysis(analysis) => {
                let (tool, args, limit) = analysis.command()?;
                let capture = if matches!(analysis, Analyze::Blackdetect { .. }) {
                    Capture::Stderr
                } else {
                    Capture::Stdout
                };
                (tool, args, capture, limit)
            }
            Self::Hls {
                session,
                settings,
                fast,
            } => (
                "ffmpeg",
                settings.command(session, gpu, *fast, Path::new("/temp"))?,
                Capture::Log,
                TIME_LIMIT,
            ),
            Self::Optimize { session, settings } => (
                "optimize",
                settings.command(session, gpu)?,
                Capture::Log,
                TIME_LIMIT,
            ),
            Self::Sprites { key } => (
                "ffmpeg",
                recipe::sprites(&recipe::sprite_folder(key)?),
                Capture::Log,
                TIME_LIMIT,
            ),
        };
        let mut command = Vec::with_capacity(args.len() + 1);
        command.push(tool.into());
        command.extend(args);
        Ok((command, capture, limit))
    }
}
