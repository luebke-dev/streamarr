//! Only a single matching archive can supply a missing video title.
//! The importer also compares this name with the release selected by Streamarr.
use std::path::Path;
use streamarr_downloader_common::webhooks::ArchiveSource;

use super::{first_rar, in_volume_set};
use crate::models::nzb::ParsedNzb;

pub(in crate::downloader) fn opaque_video(name: &str) -> bool {
    let Some((stem, ext)) = name.rsplit_once('.') else {
        return false;
    };
    matches!(stem.len(), 32 | 40 | 64)
        && stem.bytes().all(|b| b.is_ascii_hexdigit())
        && matches!(
            ext.to_ascii_lowercase().as_str(),
            "mkv" | "mp4" | "avi" | "mov" | "wmv" | "flv" | "m4v" | "ts" | "m2ts" | "webm"
        )
}

fn single_archive(nzb: &ParsedNzb, stem: &str) -> bool {
    let prefix = format!("{stem}.");
    let mut archives = nzb
        .files
        .iter()
        .map(|part| part.filename.to_ascii_lowercase())
        .filter(|file| first_rar(file) || file.ends_with(".zip") || file.ends_with(".7z.001"));
    let Some(base) = archives.next() else {
        return false;
    };
    let Some(ext) = base.strip_prefix(&prefix) else {
        return false;
    };
    let first_part = ext
        .strip_prefix("part")
        .and_then(|s| s.strip_suffix(".rar"))
        .is_some_and(|s| s.bytes().all(|b| b.is_ascii_digit()) && s.parse::<u32>() == Ok(1));
    (matches!(ext, "rar" | "zip" | "7z.001") || first_part)
        && archives.next().is_none()
        && nzb.files.iter().all(|part| {
            let file = part.filename.to_ascii_lowercase();
            file.starts_with(&prefix) && (part.is_par2() || in_volume_set(&base, &file))
        })
}

/// PAR2 renames damaged inputs to `<volume>.1`, `<volume>.2` and so on.
/// Only narrow the import list after verifying the single video.
/// Repair copies remain on disk. Ambiguous outputs keep the full list.
pub(in crate::downloader) async fn import_files(
    nzb: &ParsedNzb,
    files: Vec<String>,
    destination: &Path,
) -> (Vec<String>, Option<ArchiveSource>) {
    let candidate = without_repair_copies(nzb, &files);
    if let Some(source) = video_source(nzb, candidate, destination).await {
        return (candidate.to_vec(), Some(source));
    }
    (files, None)
}

fn without_repair_copies<'a>(nzb: &ParsedNzb, files: &'a [String]) -> &'a [String] {
    if files.len() <= 1 || !nzb.files.iter().any(|part| part.is_par2()) {
        return files;
    }
    let parts: std::collections::HashSet<_> = nzb
        .files
        .iter()
        .filter(|part| !part.is_par2())
        .map(|part| part.filename.as_str())
        .collect();
    let mut outputs = files.iter().filter(|name| {
        let Some((part, suffix)) = name.rsplit_once('.') else {
            return true;
        };
        !parts.contains(part)
            || suffix.is_empty()
            || suffix.starts_with('0')
            || !suffix.bytes().all(|c| c.is_ascii_digit())
    });
    match (outputs.next(), outputs.next()) {
        (Some(video), None) => std::slice::from_ref(video),
        _ => files,
    }
}

async fn video_source(
    nzb: &ParsedNzb,
    files: &[String],
    destination: &Path,
) -> Option<ArchiveSource> {
    let [file] = files else { return None };
    let title = nzb.name.as_deref()?;
    if !opaque_video(file)
        || title.is_empty()
        || title.len() > 512
        || title.contains(['/', '\\', ':'])
        || title.chars().any(char::is_control)
    {
        return None;
    }
    let stem = file.split_once('.')?.0.to_ascii_lowercase();
    if !single_archive(nzb, &stem) {
        return None;
    }
    let metadata = tokio::fs::symlink_metadata(destination.join(file))
        .await
        .ok()?;
    (metadata.is_file() && metadata.len() > 0).then(|| ArchiveSource {
        title: title.to_owned(),
        size: metadata.len(),
    })
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::downloader::nzb_parser::parse_nzb;
    use crate::downloader::worker::DownloadWorker;
    use tokio::fs;

    const STEM: &str = "0123456789abcdef0123456789abcdef";
    const TITLE: &str = "Example.Series.S02E04.2160p.WEB-DL";
    fn descriptor(meta: &str, names: &[&str]) -> ParsedNzb {
        let mut xml = format!("<nzb><head><meta type=\"password\">private</meta>{meta}</head>");
        for name in names {
            xml += &format!(
                r#"<file subject="&quot;{name}&quot; yEnc (1/1)"><groups><group>example.binaries</group></groups><segments><segment bytes="50" number="1">example@test.invalid</segment></segments></file>"#
            );
        }
        xml += "</nzb>";
        parse_nzb(&xml).unwrap()
    }

    #[tokio::test]
    async fn only_one_archive_one_video_and_one_unambiguous_name_can_attest_the_title() {
        let dir = std::env::temp_dir().join(uuid::Uuid::new_v4().to_string());
        fs::create_dir(&dir).await.unwrap();
        let mkv = format!("{STEM}.mkv");
        let files = vec![mkv.clone()];
        let path = dir.join(&mkv);
        fs::write(&path, b"example video").await.unwrap();
        let meta = format!(r#"<meta type="name">{TITLE}</meta>"#);
        let one = format!("{STEM}.part01.rar");
        let two = format!("{STEM}.part02.rar");
        let par = format!("{STEM}.vol0000+004.par2");
        let nzb = descriptor(&meta, &[&one, &two, &par]);
        assert_eq!(nzb.password.as_deref(), Some("private"));
        DownloadWorker::deobfuscate_files(&dir, "not-a-title").await;
        let evidence = video_source(&nzb, &files, &dir).await.unwrap();
        assert_eq!(evidence.title, TITLE);
        assert_eq!(evidence.size, 13);
        assert!(video_source(&nzb, &[mkv.clone(), "other.mp4".into()], &dir)
            .await
            .is_none());
        for bad in [
            descriptor("", &[&one]),
            descriptor(&meta.repeat(2), &[&one]),
            descriptor(&format!(r#"{meta}<meta type="name"/>"#), &[&one]),
            descriptor(r#"<meta type="name"><b>unverified</b></meta>"#, &[&one]),
            descriptor(r#"<meta type="name">A<!-- split -->B</meta>"#, &[&one]),
            descriptor(r#"<meta type="name">../wrong</meta>"#, &[&one]),
            descriptor(&meta, &[&two]),
            descriptor(&meta, &[&par]),
            descriptor(&meta, &[&one, "different.part02.rar"]),
            descriptor(&meta, &[&one, "other.mkv"]),
            descriptor(&meta, &[&one, &format!("{STEM}.zip")]),
            descriptor(&meta, &[&mkv]),
        ] {
            assert!(video_source(&bad, &files, &dir).await.is_none());
        }
        for ext in ["rar", "zip"] {
            let single = descriptor(&meta, &[&format!("{STEM}.{ext}")]);
            assert!(video_source(&single, &files, &dir).await.is_some());
        }
        fs::remove_file(&path).await.unwrap();
        assert!(video_source(&nzb, &files, &dir).await.is_none());
        fs::write(&path, b"").await.unwrap();
        assert!(video_source(&nzb, &files, &dir).await.is_none());
        fs::remove_dir_all(&dir).await.unwrap();
    }

    #[test]
    fn one_multipart_release_with_parity_can_identify_its_video() {
        let meta = format!(r#"<meta type="name">{TITLE}</meta>"#);
        let mut files: Vec<_> = (1..=43)
            .map(|n| format!("{STEM}.part{n:02}.rar"))
            .chain((0..12).map(|n| format!("{STEM}.vol{n:04}+01.par2")))
            .collect();
        files.reverse();
        let names: Vec<_> = files.iter().map(String::as_str).collect();
        let nzb = descriptor(&meta, &names);
        assert!(single_archive(&nzb, STEM));
        assert_eq!(nzb.name.as_deref(), Some(TITLE));
        assert!(!single_archive(&nzb, "another"));
    }

    #[tokio::test]
    async fn only_repair_copies_of_known_volumes_may_accompany_the_verified_video() {
        let dir = std::env::temp_dir().join(uuid::Uuid::new_v4().to_string());
        fs::create_dir(&dir).await.unwrap();
        let mkv = format!("{STEM}.mkv");
        let meta = format!(r#"<meta type="name">{TITLE}</meta>"#);
        let one = format!("{STEM}.part01.rar");
        let two = format!("{STEM}.part02.rar");
        let par = format!("{STEM}.par2");
        let copy = format!("{two}.1");
        fs::write(dir.join(&mkv), b"video").await.unwrap();
        fs::write(dir.join(&copy), b"damaged").await.unwrap();
        let nzb = descriptor(&meta, &[&one, &two, &par]);
        let files = vec![copy.clone(), mkv.clone()];
        let (reported, evidence) = import_files(&nzb, files.clone(), &dir).await;
        assert_eq!(reported, std::slice::from_ref(&mkv));
        let source = evidence.unwrap();
        assert_eq!((source.title.as_str(), source.size), (TITLE, 5));
        assert_eq!(fs::read(dir.join(&copy)).await.unwrap(), b"damaged");

        for extra in [
            format!("{STEM}.part03.rar.1"),
            format!("{two}.001"),
            format!("{two}.0"),
            format!("{two}.1.mkv"),
            format!("{par}.1"),
            format!("subdir/{copy}"),
            "other.mkv".to_owned(),
        ] {
            let outputs = vec![mkv.clone(), extra, copy.clone()];
            let (reported, evidence) = import_files(&nzb, outputs.clone(), &dir).await;
            assert_eq!(reported, outputs);
            assert!(evidence.is_none());
        }
        for bad in [
            descriptor("", &[&one, &two, &par]),
            descriptor(&meta, &[&one, &two]),
            descriptor(&meta, &[&one, &par]),
        ] {
            let (reported, evidence) = import_files(&bad, files.clone(), &dir).await;
            assert_eq!(reported, files);
            assert!(evidence.is_none());
        }
        fs::remove_dir_all(dir).await.unwrap();
    }

    #[test]
    fn only_a_plain_opaque_video_basename_is_eligible() {
        for name in [
            format!("{STEM}.mkv"),
            format!("{}.MP4", STEM.to_uppercase()),
        ] {
            assert!(opaque_video(&name));
        }
        for name in [
            "sample.mkv".to_owned(),
            format!("folder/{STEM}.mkv"),
            format!("{STEM}.srt"),
            format!("{STEM}.mkv.exe"),
            format!("{STEM}z.mkv"),
        ] {
            assert!(!opaque_video(&name));
        }
    }
}
