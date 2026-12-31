use std::path::PathBuf;
use streamarr_downloader_common::config::{env_or, env_parse};

#[derive(Debug, Clone)]
pub struct Config {
    pub torrent: TorrentConfig,
    pub download: DownloadConfig,
}

#[derive(Debug, Clone)]
pub struct TorrentConfig {
    pub enable_dht: bool,
    pub listen_port: u16,
    pub seed_ratio: f64,
}

#[derive(Debug, Clone)]
pub struct DownloadConfig {
    pub directory: PathBuf,
    pub db_path: PathBuf,
    pub max_concurrent_jobs: usize,
}

impl Config {
    pub fn from_env() -> Result<Self, String> {
        Ok(Self {
            torrent: TorrentConfig {
                enable_dht: env_parse("ENABLE_DHT", true)?,
                listen_port: env_parse("LISTEN_PORT", 6881)?,
                seed_ratio: env_parse("SEED_RATIO", 0.0)?,
            },
            download: DownloadConfig {
                directory: PathBuf::from(env_or("DOWNLOAD_DIR", "/downloads")),
                db_path: PathBuf::from(env_or("DATABASE_PATH", "/data/torrent-downloader.db")),
                max_concurrent_jobs: env_parse("MAX_CONCURRENT_DOWNLOADS", 5)?,
            },
        })
    }
}
