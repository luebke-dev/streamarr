use std::env;
use std::path::PathBuf;
use streamarr_downloader_common::config::{env_or, env_parse};

#[derive(Debug, Clone)]
pub struct Config {
    pub usenet: UsenetConfig,
    pub backup_servers: Vec<UsenetConfig>,
    pub nntp: NntpConfig,
    pub download: DownloadConfig,
    pub database_path: PathBuf,
}

#[derive(Debug, Clone, PartialEq)]
pub struct UsenetConfig {
    pub host: String,
    pub port: u16,
    pub tls: bool,
    pub username: String,
    pub password: String,
    pub connections: usize,
    /// Server retention in days. 0 = unlimited.
    pub retention_days: u64,
    /// Selection order: lower value = tried first. Primary defaults to 0,
    /// backups to their 1-based index (SABnzbd server "priority" levels).
    pub priority: u8,
    /// Optional servers auto-deactivate when too many connections go bad;
    /// required servers (the primary) are only temporarily blocked and
    /// auto-resume. Primary defaults to required, backups to optional.
    pub optional: bool,
}

#[derive(Debug, Clone)]
pub struct DownloadConfig {
    pub directory: PathBuf,
    pub temp_directory: PathBuf,
    pub max_concurrent_jobs: usize,
    /// Seconds to wait before downloading a newly added NZB.
    /// Gives articles time to propagate across usenet servers.
    pub propagation_delay_secs: u64,
    /// If true, start unrar as soon as part01 arrives (in parallel with download).
    /// Off by default: a missing/corrupt volume crashes unrar before PAR2 can repair,
    /// turning a recoverable download into a failed one. Matches SABnzbd default.
    pub direct_unpack: bool,
    /// Global decoded-segment RAM budget in MiB. Fetch tasks block once this
    /// much undelivered data is buffered, so peak memory is bounded by this
    /// value regardless of release size (SABnzbd articlecache analog).
    pub article_cache_mb: usize,
    /// Global download speed cap in KiB/s. 0 = unlimited. Overridable at
    /// runtime via the API.
    pub speed_limit_kbps: u64,
}

#[derive(Debug, Clone)]
pub struct NntpConfig {
    /// Timeout for individual NNTP read/write operations in seconds.
    pub timeout_secs: u64,
    /// Number of pipelined BODY requests per connection.
    pub pipeline_requests: usize,
}

impl Config {
    pub fn from_env() -> Result<Self, String> {
        // Parse backup servers from BACKUP_SERVER_1_HOST, BACKUP_SERVER_1_PORT, etc.
        let mut backup_servers = Vec::new();
        for i in 1..=5 {
            let prefix = format!("BACKUP_SERVER_{}", i);
            if let Ok(host) = env::var(format!("{}_HOST", prefix)) {
                backup_servers.push(UsenetConfig::from_env(&prefix, host, i)?);
            }
        }

        Ok(Self {
            usenet: UsenetConfig::from_env("USENET", env_or("USENET_HOST", ""), 0)?,
            backup_servers,
            nntp: NntpConfig {
                timeout_secs: env_parse("NNTP_TIMEOUT_SECS", 60)?,
                pipeline_requests: env_parse("NNTP_PIPELINE_REQUESTS", 2)?,
            },
            download: DownloadConfig {
                directory: PathBuf::from(env_or("DOWNLOAD_DIR", "/downloads")),
                temp_directory: PathBuf::from(env_or("DOWNLOAD_TEMP_DIR", "/downloads/.tmp")),
                max_concurrent_jobs: env_parse("DOWNLOAD_MAX_CONCURRENT_JOBS", 3)?,
                propagation_delay_secs: env_parse("PROPAGATION_DELAY_SECS", 0)?,
                direct_unpack: env_parse("DIRECT_UNPACK", false)?,
                article_cache_mb: env_parse("ARTICLE_CACHE_MB", 500)?,
                speed_limit_kbps: env_parse("SPEED_LIMIT_KBPS", 0)?,
            },
            database_path: PathBuf::from(env_or("DATABASE_PATH", "/data/usenet.db")),
        })
    }
}

#[derive(Default, serde::Deserialize)]
pub struct JobSettings {
    pipeline_requests: Option<usize>,
    max_concurrent_jobs: Option<usize>,
    direct_unpack: Option<bool>,
}

impl JobSettings {
    pub fn apply(&self, config: &mut Config, defaults: &Config) {
        config.nntp.pipeline_requests = self
            .pipeline_requests
            .unwrap_or(defaults.nntp.pipeline_requests);
        config.download.max_concurrent_jobs = self
            .max_concurrent_jobs
            .unwrap_or(defaults.download.max_concurrent_jobs);
        config.download.direct_unpack = self
            .direct_unpack
            .unwrap_or(defaults.download.direct_unpack);
    }
}

#[derive(serde::Deserialize)]
struct Provider {
    #[serde(flatten)]
    settings: JobSettings,
    host: String,
    port: u16,
    username: String,
    password: String,
    tls: bool,
    connections: usize,
}

impl UsenetConfig {
    fn from_env(prefix: &str, host: String, index: u8) -> Result<Self, String> {
        let primary = index == 0;
        Ok(Self {
            host,
            port: env_parse(&format!("{prefix}_PORT"), 563)?,
            tls: env_parse(&format!("{prefix}_TLS"), true)?,
            username: env_or(&format!("{prefix}_USERNAME"), ""),
            password: env_or(&format!("{prefix}_PASSWORD"), ""),
            connections: env_parse(
                &format!("{prefix}_CONNECTIONS"),
                if primary { 20 } else { 4 },
            )?,
            retention_days: env_parse(&format!("{prefix}_RETENTION_DAYS"), 0)?,
            priority: env_parse(&format!("{prefix}_PRIORITY"), index)?,
            optional: env_parse(&format!("{prefix}_OPTIONAL"), !primary)?,
        })
    }

    // The setup file is atomically replaced by the admin API. Legacy
    // environment settings remain in force until the first explicit save.
    pub fn provider(&self) -> Option<(Self, JobSettings)> {
        self.provider_at(std::path::Path::new("/run/streamarr-nntp/provider.json"))
    }

    fn provider_at(&self, path: &std::path::Path) -> Option<(Self, JobSettings)> {
        let (config, settings) = match std::fs::read(path) {
            Ok(raw) => {
                let p: Provider = serde_json::from_slice(&raw).ok()?;
                (
                    Self {
                        host: p.host,
                        port: p.port,
                        tls: p.tls,
                        username: p.username,
                        password: p.password,
                        connections: p.connections,
                        ..self.clone()
                    },
                    p.settings,
                )
            }
            Err(e) if e.kind() == std::io::ErrorKind::NotFound => {
                (self.clone(), JobSettings::default())
            }
            Err(_) => return None,
        };
        if config.host.is_empty()
            || config.username.is_empty()
            || config.password.is_empty()
            || config.port == 0
            || config.connections == 0
            || settings
                .pipeline_requests
                .is_some_and(|n| !(1..=16).contains(&n))
            || settings
                .max_concurrent_jobs
                .is_some_and(|n| !(1..=16).contains(&n))
        {
            return None;
        }
        Some((config, settings))
    }
}

#[cfg(test)]
mod provider_tests {
    use super::*;

    #[test]
    fn settings_can_be_added_and_replaced_without_restarting() {
        let file = std::env::temp_dir().join(uuid::Uuid::new_v4().to_string());
        let defaults = UsenetConfig {
            host: String::new(),
            port: 563,
            tls: true,
            username: String::new(),
            password: String::new(),
            connections: 10,
            retention_days: 0,
            priority: 0,
            optional: false,
        };
        assert!(defaults.provider_at(&file).is_none());
        for connections in [5, 12] {
            let data = serde_json::json!({
                "host": "news.example.org", "port": 563, "tls": true,
                "username": "demo", "password": "test", "connections": connections
            });
            std::fs::write(&file, data.to_string()).unwrap();
            let (provider, settings) = defaults.provider_at(&file).unwrap();
            assert!(settings.pipeline_requests.is_none());
            assert_eq!(provider.connections, connections);
            assert!(provider.tls);
        }
        let mut data = serde_json::json!({
            "host": "news.example.org", "port": 563, "tls": true,
            "username": "demo", "password": "test", "connections": 10,
            "pipeline_requests": 4, "max_concurrent_jobs": 2, "direct_unpack": true
        });
        std::fs::write(&file, data.to_string()).unwrap();
        let (_, settings) = defaults.provider_at(&file).unwrap();
        assert_eq!(settings.pipeline_requests, Some(4));
        assert_eq!(settings.max_concurrent_jobs, Some(2));
        assert_eq!(settings.direct_unpack, Some(true));
        data["pipeline_requests"] = 0.into();
        std::fs::write(&file, data.to_string()).unwrap();
        assert!(defaults.provider_at(&file).is_none());
        std::fs::write(&file, "{}").unwrap();
        assert!(defaults.provider_at(&file).is_none());
        std::fs::remove_file(file).unwrap();
    }
}
