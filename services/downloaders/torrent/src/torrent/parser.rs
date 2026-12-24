use crate::error::AppError;
use librqbit::{torrent_from_bytes, Magnet};
use url::Url;

pub struct ParsedMagnet {
    pub info_hash: String,
    pub display_name: Option<String>,
}

pub struct ParsedTorrent {
    pub info_hash: String,
    pub name: String,
}

pub(super) fn magnet(uri: &str) -> Result<Magnet, AppError> {
    let invalid = || AppError::InvalidTorrent("Invalid magnet link".into());
    let url = Url::parse(uri).map_err(|_| invalid())?;
    if url.scheme() != "magnet" {
        return Err(invalid());
    }
    // rqbit expands select-only ranges eagerly. Bound that expansion before
    // parsing a magnet supplied by an indexer.
    let mut budget = 65536;
    for (_, selected) in url.query_pairs().filter(|(k, _)| k == "so") {
        for range in selected.split(',') {
            let count = match range.split_once('-') {
                Some((a, b)) => {
                    let a = a.parse::<usize>().map_err(|_| invalid())?;
                    let b = b.parse::<usize>().map_err(|_| invalid())?;
                    b.checked_sub(a)
                        .and_then(|n| n.checked_add(1))
                        .ok_or_else(invalid)?
                }
                None => 1,
            };
            if count > budget {
                return Err(invalid());
            }
            budget -= count;
        }
    }
    Magnet::parse(url.as_str()).map_err(|_| invalid())
}

pub fn parse_magnet(uri: &str) -> Result<ParsedMagnet, AppError> {
    let magnet = magnet(uri)?;
    let hash = magnet
        .as_id20()
        .ok_or_else(|| AppError::InvalidTorrent("Missing v1 info hash".into()))?;
    Ok(ParsedMagnet {
        info_hash: hash.as_string(),
        display_name: magnet.name,
    })
}

pub fn parse_torrent_file(bytes: &[u8]) -> Result<ParsedTorrent, AppError> {
    let invalid = || AppError::InvalidTorrent("Invalid torrent file".into());
    let torrent = torrent_from_bytes(bytes).map_err(|_| invalid())?;
    let info_hash = torrent.info_hash.as_string();
    let info = torrent.info.data.validate().map_err(|_| invalid())?;
    let name = info
        .name()
        .map(|n| n.into_owned())
        .unwrap_or_else(|| info_hash.clone());
    Ok(ParsedTorrent { info_hash, name })
}
