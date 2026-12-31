//! Parse the technical listing in the C locale. The decompressor only writes
//! to stdout. Output locations, file boundaries and byte budgets belong to us.
use std::collections::HashSet;
use std::io;
use std::path::PathBuf;

use super::{invalid, Format, MAX_BYTES, MAX_ENTRIES, MAX_RATIO};

#[derive(Debug)]
pub(super) struct Member {
    pub path: PathBuf,
    pub size: u64,
    pub crc: Option<u32>,
}

#[derive(Debug, Default)]
pub(super) struct Manifest {
    pub files: Vec<Member>,
    pub bytes: u64,
}

fn relative(value: &str) -> io::Result<PathBuf> {
    let path = value.replace('\\', "/");
    if path.len() > 4096
        || path.chars().any(|c| c.is_control() || c == ':')
        || path.split('/').count() > 32
        || path
            .split('/')
            .any(|p| matches!(p, "." | ".." | "") || p.len() > 255)
    {
        return Err(invalid("Unsafe archive member name"));
    }
    Ok(path.into())
}

#[derive(Default)]
struct Record<'a> {
    name: &'a str,
    directory: bool,
    size: Option<u64>,
    crc: Option<u32>,
    continues: bool,
    continuation: bool,
}

impl<'a> Record<'a> {
    fn field(&mut self, key: &str, value: &'a str, kind: Format) -> io::Result<()> {
        match (kind, key, value) {
            (Format::Rar, "Type", "Directory") | (Format::SevenZip, "Folder", "+") => {
                self.directory = true
            }
            (Format::Rar, "Type", "File") => (),
            (Format::Rar, "Type", _) | (Format::SevenZip, "Symbolic Link" | "Hard Link", _) => {
                return Err(invalid("Unsupported archive member type"))
            }
            (_, "Size", _) => {
                self.size = Some(
                    value
                        .parse()
                        .map_err(|_| invalid("Invalid archive member size"))?,
                )
            }
            (_, "CRC32" | "CRC", _) if !value.is_empty() => {
                self.crc = Some(
                    u32::from_str_radix(value, 16)
                        .map_err(|_| invalid("Invalid archive checksum"))?,
                );
            }
            (Format::Rar, "Ratio", _) => {
                self.continuation = value.starts_with('<');
                self.continues = value.ends_with('>');
            }
            // Older p7zip builds may omit the Folder field.
            (Format::SevenZip, "Attributes", attrs) if attrs.starts_with('D') => {
                self.directory = true
            }
            _ => (),
        }
        Ok(())
    }
}

impl Manifest {
    pub fn parse(kind: Format, listing: &str, input_bytes: u64) -> io::Result<Self> {
        let (separator, field) = match kind {
            Format::Rar => (": ", "Name"),
            Format::SevenZip => (" = ", "Path"),
        };
        let budget = MAX_BYTES.min(input_bytes.saturating_mul(MAX_RATIO));
        let mut result = Self::default();
        let mut names = HashSet::new();
        let mut current = None;
        let mut split = false;
        for line in listing.lines().chain(std::iter::once("")) {
            let pair = line.trim_start().split_once(separator);
            if line.trim().is_empty() || pair.is_some_and(|(key, _)| key == field) {
                if let Some(record) = current.take() {
                    split = result.append(record, &mut names, split, budget)?;
                }
            }
            if let Some((key, value)) = pair {
                if key == field {
                    current = Some(Record {
                        name: value,
                        ..Record::default()
                    });
                } else if let Some(record) = current.as_mut() {
                    record.field(key, value, kind)?;
                }
            }
        }
        if split || result.files.is_empty() || result.bytes == 0 {
            return Err(invalid("Empty or incomplete archive"));
        }
        Ok(result)
    }

    fn append(
        &mut self,
        record: Record<'_>,
        names: &mut HashSet<PathBuf>,
        split: bool,
        budget: u64,
    ) -> io::Result<bool> {
        let path = relative(record.name.trim_end_matches('/'))?;
        if split != record.continuation {
            return Err(invalid("Incomplete archive volume sequence"));
        }
        if !split && (!names.insert(path.clone()) || names.len() > MAX_ENTRIES) {
            return Err(invalid("Too many or duplicate archive entries"));
        }
        if record.directory && !split && !record.continues {
            return Ok(false);
        }
        let size = record
            .size
            .ok_or_else(|| invalid("Missing archive member size"))?;
        if split {
            let last = self
                .files
                .last_mut()
                .ok_or_else(|| invalid("Missing first archive volume"))?;
            if last.path != path || last.size != size {
                return Err(invalid("Inconsistent archive volumes"));
            }
            last.crc = record.crc;
        } else {
            self.bytes = self
                .bytes
                .checked_add(size)
                .filter(|n| *n <= budget)
                .ok_or_else(|| invalid("Archive exceeds the size or expansion limit"))?;
            self.files.push(Member {
                path,
                size,
                crc: record.crc,
            });
        }
        Ok(record.continues)
    }
}
