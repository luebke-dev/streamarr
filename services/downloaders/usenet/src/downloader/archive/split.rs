//! Only a contiguous set of specifically named 7z volumes is an archive.
//! A bare .001 can be a game asset or part of an unrelated file.
use super::invalid;
use std::collections::HashSet;
use std::io;
use std::path::{Path, PathBuf};
use tokio::fs;

pub(super) fn volume(name: &str) -> Option<(&str, &str)> {
    let (base, number) = name.rsplit_once('.')?;
    let (stem, ext) = base.rsplit_once('.')?;
    (ext.eq_ignore_ascii_case("7z")
        && number.len() >= 3
        && number.bytes().all(|b| b.is_ascii_digit()))
    .then_some((stem, number))
}

pub(in crate::downloader) struct Split7z<'a> {
    first: &'a str,
    parts: HashSet<&'a str>,
}

impl<'a> Split7z<'a> {
    pub(in crate::downloader) fn from_names(
        names: impl Iterator<Item = &'a str>,
    ) -> io::Result<Option<Self>> {
        let mut parts = HashSet::new();
        let mut first = None;
        let mut mixed = false;
        for name in names {
            if let Some((_, suffix)) = volume(name) {
                if suffix == "001" {
                    first = Some(name);
                }
                if !parts.insert(name) {
                    return Err(invalid("Duplicate 7z volume"));
                }
            } else {
                let lower = name.to_ascii_lowercase();
                mixed |= [".rar", ".zip", ".7z"]
                    .iter()
                    .any(|ext| lower.ends_with(ext));
            }
        }
        if parts.is_empty() {
            return Ok(None);
        }
        let first = first.ok_or_else(|| invalid("Missing first 7z volume"))?;
        let prefix = &first[..first.len() - 3];
        if mixed || (1..=parts.len()).any(|n| !parts.contains(format!("{prefix}{n:03}").as_str())) {
            return Err(invalid("Incomplete or ambiguous split 7z archive"));
        }
        Ok(Some(Self { first, parts }))
    }

    pub(in crate::downloader) fn contains(&self, name: &str) -> bool {
        self.parts.contains(name)
    }

    /// Check the repaired inputs against the original NZB. 7z opens sibling
    /// volumes itself, so no additional or linked parts may be present.
    pub(super) async fn first_on_disk(&self, directory: &Path) -> io::Result<PathBuf> {
        let mut entries = fs::read_dir(directory).await?;
        let mut found = 0;
        while let Some(entry) = entries.next_entry().await? {
            let name = entry.file_name();
            let name = name.to_string_lossy();
            if volume(&name).is_none() {
                continue;
            }
            if !self.contains(&name)
                || !entry.file_type().await?.is_file()
                || entry.metadata().await?.len() == 0
            {
                return Err(invalid("Invalid 7z volume"));
            }
            found += 1;
        }
        if found != self.parts.len() {
            return Err(invalid("Missing 7z volume"));
        }
        Ok(directory.join(self.first))
    }
}
