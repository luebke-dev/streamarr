use serde::{Deserialize, Serialize};

/// What kind of track this is.
#[derive(Debug, Clone, Copy, PartialEq, Eq, Serialize, Deserialize)]
pub enum TrackKind {
    Video,
    Audio,
    Subtitle,
}

impl TrackKind {
    pub fn from_mpv(value: &str) -> Option<Self> {
        match value {
            "video" => Some(Self::Video),
            "audio" => Some(Self::Audio),
            "sub" => Some(Self::Subtitle),
            _ => None,
        }
    }

    pub fn as_str(self) -> &'static str {
        match self {
            Self::Video => "video",
            Self::Audio => "audio",
            Self::Subtitle => "sub",
        }
    }
}

/// One track from mpv's `track-list`.
#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
pub struct Track {
    /// mpv's numeric track id, used to select it.
    pub id: i64,
    pub kind: TrackKind,
    /// Language code as stored in the file, if any.
    pub language: Option<String>,
    /// Human-readable title, if any.
    pub title: Option<String>,
    pub codec: Option<String>,
    /// Whether mpv currently has this track selected.
    pub selected: bool,
    /// Whether the track is external (a separate subtitle file).
    pub external: bool,
    /// `true` for mpv's synthetic "no subtitles" entry.
    pub is_default: bool,
}

impl Track {
    /// A label for the UI, preferring real information over placeholders.
    ///
    /// Order matters: a title is what the release group intended, a language is
    /// usually present but terse, and the codec is the last resort. Showing
    /// "Track 2" when the file says "German (AC3 5.1)" would be a needless loss.
    pub fn label(&self) -> String {
        if let Some(title) = self.title.as_deref().filter(|t| !t.trim().is_empty()) {
            return title.to_string();
        }
        if let Some(language) = self.language.as_deref().filter(|l| !l.trim().is_empty()) {
            return match &self.codec {
                Some(codec) => format!("{language} ({codec})"),
                None => language.to_string(),
            };
        }
        match &self.codec {
            Some(codec) => codec.clone(),
            None => format!("Spur {}", self.id),
        }
    }

    /// Whether the language matches a preference, e.g. `de` against `ger` or `deu`.
    pub fn matches_language(&self, wanted: &str) -> bool {
        match self.language.as_deref() {
            Some(actual) => languages_match(actual, wanted),
            None => false,
        }
    }
}

/// The tracks mpv currently knows about.
#[derive(Debug, Clone, Default, PartialEq, Eq, Serialize, Deserialize)]
pub struct TrackList {
    pub tracks: Vec<Track>,
}

impl TrackList {
    /// Parses mpv's `track-list` property.
    ///
    /// Unknown track types are skipped rather than treated as an error: mpv has more
    /// types than this player cares about, and failing on one would make a perfectly
    /// playable file report as broken.
    pub fn parse(value: &serde_json::Value) -> Self {
        let tracks = value
            .as_array()
            .map(|items| {
                items
                    .iter()
                    .filter_map(|item| {
                        let kind = TrackKind::from_mpv(item.get("type")?.as_str()?)?;
                        Some(Track {
                            id: item.get("id").and_then(serde_json::Value::as_i64)?,
                            kind,
                            language: string_field(item, "lang"),
                            title: string_field(item, "title"),
                            codec: string_field(item, "codec"),
                            selected: item
                                .get("selected")
                                .and_then(serde_json::Value::as_bool)
                                .unwrap_or(false),
                            external: item
                                .get("external")
                                .and_then(serde_json::Value::as_bool)
                                .unwrap_or(false),
                            is_default: item
                                .get("default")
                                .and_then(serde_json::Value::as_bool)
                                .unwrap_or(false),
                        })
                    })
                    .collect()
            })
            .unwrap_or_default();
        Self { tracks }
    }

    pub fn of_kind(&self, kind: TrackKind) -> Vec<&Track> {
        self.tracks.iter().filter(|t| t.kind == kind).collect()
    }

    pub fn audio(&self) -> Vec<&Track> {
        self.of_kind(TrackKind::Audio)
    }

    pub fn subtitles(&self) -> Vec<&Track> {
        self.of_kind(TrackKind::Subtitle)
    }

    pub fn selected(&self, kind: TrackKind) -> Option<&Track> {
        self.of_kind(kind).into_iter().find(|t| t.selected)
    }

    /// The track to select for a preferred language, if one matches.
    ///
    /// `None` means "no preference expressed or nothing matched", and the caller
    /// leaves mpv's own choice alone. Returning a default here would override mpv's
    /// decision — which is usually right, since it follows the file's default flags —
    /// with a guess.
    pub fn best_match(&self, kind: TrackKind, wanted: Option<&str>) -> Option<&Track> {
        let wanted = wanted?.trim();
        if wanted.is_empty() {
            return None;
        }
        self.of_kind(kind)
            .into_iter()
            // A track with the right language and a title beats a bare one.
            .filter(|t| t.matches_language(wanted))
            .max_by_key(|t| (t.title.is_some() as u8, !t.external as u8))
    }
}

/// ISO 639-1 code to its ISO 639-2 forms (bibliographic and terminological).
///
/// A table, not a prefix comparison. The prefix idea is appealing — `eng`/`en`,
/// `ita`/`it` and `por`/`pt` do share their first two letters — but it was **wrong**,
/// which a test caught: German is `ger`/`deu` for `de`, French `fre`/`fra` for `fr`,
/// Spanish `spa` for `es`. Worse, it silently merged languages that must stay apart:
/// `sl` (Slovenian) and `slk` (Slovak) share a prefix and are not the same language.
///
/// Files carry whichever form their authoring tool produced, so both directions are
/// resolved: a two-letter preference matches a three-letter track and vice versa.
/// Codes absent from the table are compared exactly, which fails closed — showing the
/// wrong audio track is worse than showing none.
pub(super) const LANGUAGE_ALIASES: &[(&str, &[&str])] = &[
    ("af", &["afr"]),
    ("am", &["amh"]),
    ("ar", &["ara"]),
    ("az", &["aze"]),
    ("be", &["bel"]),
    ("bg", &["bul"]),
    ("bn", &["ben"]),
    ("bo", &["tib", "bod"]),
    ("bs", &["bos"]),
    ("ca", &["cat"]),
    ("cs", &["cze", "ces"]),
    ("cy", &["wel", "cym"]),
    ("da", &["dan"]),
    ("de", &["ger", "deu"]),
    ("el", &["gre", "ell"]),
    ("en", &["eng"]),
    ("es", &["spa"]),
    ("et", &["est"]),
    ("eu", &["baq", "eus"]),
    ("fa", &["per", "fas"]),
    ("fi", &["fin"]),
    ("fo", &["fao"]),
    ("fr", &["fre", "fra"]),
    ("ga", &["gle"]),
    ("gd", &["gla"]),
    ("gl", &["glg"]),
    ("he", &["heb"]),
    ("hi", &["hin"]),
    ("hr", &["hrv"]),
    ("hu", &["hun"]),
    ("hy", &["arm", "hye"]),
    ("id", &["ind"]),
    ("is", &["ice", "isl"]),
    ("it", &["ita"]),
    ("ja", &["jpn"]),
    ("ka", &["geo", "kat"]),
    ("kk", &["kaz"]),
    ("km", &["khm"]),
    ("ko", &["kor"]),
    ("ky", &["kir"]),
    ("lb", &["ltz"]),
    ("lo", &["lao"]),
    ("lt", &["lit"]),
    ("lv", &["lav"]),
    ("mi", &["mao", "mri"]),
    ("mk", &["mac", "mkd"]),
    ("ml", &["mal"]),
    ("mn", &["mon"]),
    ("ms", &["may", "msa"]),
    ("mt", &["mlt"]),
    ("my", &["bur", "mya"]),
    ("ne", &["nep"]),
    ("nl", &["dut", "nld"]),
    ("no", &["nor"]),
    ("pl", &["pol"]),
    ("pt", &["por"]),
    ("ro", &["rum", "ron"]),
    ("ru", &["rus"]),
    ("si", &["sin"]),
    ("sk", &["slo", "slk"]),
    ("sl", &["slv"]),
    ("so", &["som"]),
    ("sq", &["alb", "sqi"]),
    ("sr", &["srp"]),
    ("sv", &["swe"]),
    ("sw", &["swa"]),
    ("ta", &["tam"]),
    ("te", &["tel"]),
    ("th", &["tha"]),
    ("tl", &["tgl"]),
    ("tr", &["tur"]),
    ("uk", &["ukr"]),
    ("ur", &["urd"]),
    ("uz", &["uzb"]),
    ("vi", &["vie"]),
    ("zh", &["chi", "zho"]),
    ("zu", &["zul"]),
];

/// Reduces a language tag to its base code.
///
/// Strips a regional or script suffix, so `de-DE`, `de_DE` and `de` are one language.
/// A file tagged `pt-BR` should satisfy a `pt` preference.
fn normalise_language(code: &str) -> String {
    code.trim()
        .to_ascii_lowercase()
        .split(['-', '_'])
        .next()
        .unwrap_or_default()
        .to_string()
}

/// Whether two language tags denote the same language.
pub fn languages_match(a: &str, b: &str) -> bool {
    let a = normalise_language(a);
    let b = normalise_language(b);
    if a.is_empty() || b.is_empty() {
        return false;
    }
    if a == b {
        return true;
    }
    // Resolve both to the set of tags they denote and look for an overlap. Handles
    // both directions, so a `de` preference finds a `ger` track and a `ger` preference
    // finds a `de` track.
    for (short, longs) in LANGUAGE_ALIASES {
        let group = std::iter::once(*short).chain(longs.iter().copied());
        let contains_a = group.clone().any(|c| c == a);
        if !contains_a {
            continue;
        }
        if group.into_iter().any(|c| c == b) {
            return true;
        }
    }
    false
}

fn string_field(value: &serde_json::Value, key: &str) -> Option<String> {
    value
        .get(key)
        .and_then(serde_json::Value::as_str)
        .map(str::to_string)
        .filter(|s| !s.trim().is_empty())
}
