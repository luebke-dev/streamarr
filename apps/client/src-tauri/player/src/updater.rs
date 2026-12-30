//! Release selection for the desktop application's two update channels.
//!
//! Match the CalVer ranges in tools/release/version.py. A stable release sorts
//! after the numbered betas and release candidates of the same version.

use serde::{Deserialize, Serialize};

#[derive(Debug, Clone, Copy, PartialEq, Eq, Serialize, Deserialize)]
#[serde(rename_all = "lowercase")]
pub enum Channel {
    Stable,
    Beta,
}

impl Channel {
    pub fn accepts(self, release: Channel) -> bool {
        self == Self::Beta || release == Self::Stable
    }
}

#[derive(Debug, Clone, Copy, PartialEq, Eq, PartialOrd, Ord)]
pub struct Version {
    year: u16,
    month: u8,
    patch: u8,
    sequence: u8,
}

impl Version {
    const FINAL: u8 = 200;

    pub fn parse(text: &str) -> Option<Self> {
        fn number(part: &str) -> Option<u16> {
            if part.len() > 1 && part.starts_with('0') || !part.bytes().all(|c| c.is_ascii_digit())
            {
                return None;
            }
            part.parse().ok()
        }
        let text = text.strip_prefix('v').unwrap_or(text);
        let (version, sequence) = match text.split_once('-') {
            Some((v, suffix)) => {
                let (stage, n) = suffix.split_once('.')?;
                let n = u8::try_from(number(n)?)
                    .ok()
                    .filter(|n| (1..100).contains(n))?;
                let sequence = match stage {
                    "beta" => n,
                    "rc" => 100 + n,
                    _ => return None,
                };
                (v, sequence)
            }
            None => (text, Self::FINAL),
        };
        let mut parts = version.split('.');
        let year = number(parts.next()?)?;
        let month = u8::try_from(number(parts.next()?)?).ok()?;
        let patch = u8::try_from(number(parts.next()?)?).ok()?;
        if parts.next().is_some()
            || !(2000..2100).contains(&year)
            || !(1..=12).contains(&month)
            || patch > 99
        {
            return None;
        }
        Some(Self {
            year,
            month,
            patch,
            sequence,
        })
    }

    pub fn channel(self) -> Channel {
        if self.sequence == Self::FINAL {
            Channel::Stable
        } else {
            Channel::Beta
        }
    }
}

/// Only version constraints may come from the connected server.
#[derive(Clone, Debug, Deserialize)]
pub struct ServerVersions {
    pub minimum: String,
    pub recommended: String,
}

pub struct UpdatePolicy {
    minimum: Version,
    recommended: Version,
    current: Version,
    channel: Channel,
}

impl UpdatePolicy {
    pub fn new(current: &str, channel: Channel, server: &ServerVersions) -> Option<Self> {
        let minimum = Version::parse(&server.minimum)?;
        let recommended = Version::parse(&server.recommended)?;
        if minimum > recommended {
            return None;
        }
        Some(Self {
            minimum,
            recommended,
            current: Version::parse(current)?,
            channel,
        })
    }

    pub fn below_minimum(&self) -> bool {
        self.current < self.minimum
    }

    pub fn can_upgrade(&self) -> bool {
        self.current < self.recommended
    }

    pub fn allows(&self, version: Version) -> bool {
        version > self.current
            && self.channel.accepts(version.channel())
            && (self.minimum..=self.recommended).contains(&version)
    }

    /// The release flag and the tag must agree, even on the beta channel.
    pub fn eligible(&self, version: &str, prerelease: bool) -> Option<Version> {
        let version = Version::parse(version)?;
        let channel = version.channel();
        (self.allows(version) && (channel == Channel::Beta) == prerelease).then_some(version)
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    fn span(minimum: &str, recommended: &str) -> ServerVersions {
        ServerVersions {
            minimum: minimum.into(),
            recommended: recommended.into(),
        }
    }

    fn policy(current: &str, channel: Channel) -> Option<UpdatePolicy> {
        UpdatePolicy::new(current, channel, &span("2026.1.0", "2027.1.0"))
    }

    #[test]
    fn restrict_candidates_to_the_connected_servers_supported_range() {
        let server = span("2026.12.0-beta.3", "2026.12.0-beta.10");
        let p = UpdatePolicy::new("2026.11.0", Channel::Beta, &server).unwrap();
        assert!(p.below_minimum());
        assert!(p.can_upgrade());
        assert!(p.eligible("2026.12.0-beta.2", true).is_none());
        assert!(p.eligible("2026.12.0-beta.3", true).is_some());
        assert!(p.eligible("2026.12.0-beta.10", true).is_some());
        assert!(p.eligible("2026.12.0-beta.11", true).is_none());
        assert!(p.eligible("2026.12.0", false).is_none());
        let stable = UpdatePolicy::new("2026.11.0", Channel::Stable, &server).unwrap();
        assert!(stable.eligible("2026.12.0-beta.3", true).is_none());
        for installed in ["2026.12.0-beta.10", "2026.12.0"] {
            let p = UpdatePolicy::new(installed, Channel::Beta, &server).unwrap();
            assert!(!p.can_upgrade());
            assert!(!p.below_minimum());
        }
    }

    #[test]
    fn invalid_server_constraints_do_not_enable_unrestricted_upgrades() {
        for server in [
            span("2026.11.0", "unknown"),
            span("broken", "2026.12.0"),
            span("2027.1.0", "2026.11.0"),
        ] {
            assert!(UpdatePolicy::new("2026.11.0", Channel::Beta, &server).is_none());
        }
    }

    #[test]
    fn stable_skips_prereleases_even_if_mislabeled() {
        let p = policy("2026.9.0", Channel::Stable).unwrap();
        assert!(p.eligible("2026.10.0-beta.1", true).is_none());
        assert!(p.eligible("2026.10.0-beta.1", false).is_none());
        assert!(p.eligible("2026.10.0", true).is_none());
        assert!(p.eligible("2026.10.0", false).is_some());
    }

    #[test]
    fn channel_changes_never_downgrade_or_reinstall() {
        for channel in [Channel::Stable, Channel::Beta] {
            let p = policy("2026.12.0-beta.2", channel).unwrap();
            assert!(p.eligible("2026.12.0-beta.1", true).is_none());
            assert!(p.eligible("2026.12.0-beta.2", true).is_none());
            assert!(p.eligible("2026.11.99", false).is_none());
            assert!(p.eligible("2026.12.0", false).is_some());
            assert!(p.eligible("2027.1.0", false).is_some());
        }
        let p = policy("2026.12.0", Channel::Beta).unwrap();
        assert!(p.eligible("2026.12.0", false).is_none());
        assert!(p.eligible("2026.12.0-beta.99", true).is_none());
        assert!(p.eligible("2026.12.1-beta.1", true).is_some());
        assert!(p.eligible("2026.12.1", false).is_some());
    }

    #[test]
    fn candidates_follow_betas_and_respect_the_selected_channel() {
        let span = span("2026.12.0-beta.2", "2026.12.0-rc.10");
        let preview = UpdatePolicy::new("2026.12.0-beta.99", Channel::Beta, &span).unwrap();
        let first = preview.eligible("2026.12.0-rc.1", true).unwrap();
        let later = preview.eligible("2026.12.0-rc.10", true).unwrap();
        assert!(first < later);
        assert!(preview.eligible("2026.12.0-rc.1", false).is_none());
        assert!(preview.eligible("2026.12.0-rc.11", true).is_none());
        let stable = UpdatePolicy::new("2026.12.0-beta.6", Channel::Stable, &span).unwrap();
        assert!(stable.eligible("2026.12.0-rc.1", true).is_none());
        let rc = policy("2026.12.0-rc.99", Channel::Beta).unwrap();
        assert!(rc.eligible("2026.12.0-beta.99", true).is_none());
        assert!(rc.eligible("2026.12.0", false).is_some());
    }

    #[test]
    fn numbered_betas_and_months_advance_in_numeric_order() {
        let p = policy("v2026.9.0-beta.2", Channel::Beta).unwrap();
        let a = p.eligible("2026.9.0-beta.10", true).unwrap();
        let b = p.eligible("2026.9.0", false).unwrap();
        let c = p.eligible("2026.10.0-beta.1", true).unwrap();
        assert!(a < b && b < c);
    }

    #[test]
    fn rejects_non_release_versions_and_channels() {
        for value in [
            "",
            "1.2",
            "2026.00.0",
            "2026.13.1",
            "2026.01.1",
            "2026.12.00",
            "2026.12.100",
            "2026.12.1-rc.0",
            "2026.12.1-rc.01",
            "2026.12.1-rc.100",
            "2026.12.1-alpha.1",
            "2026.12.1-beta.0",
            "2026.12.1-beta.01",
            "2026.12.1-beta.100",
            "2026.12.0-beta.+1",
            "2026.12.1.extra",
            "2026.12.2/extra",
            "vv2026.12.0",
            "2026.12.0+build",
        ] {
            assert_eq!(Version::parse(value), None, "{value}");
        }
        assert!(policy("broken", Channel::Stable).is_none());
        assert!(serde_json::from_str::<Channel>(r#""preview""#).is_err());
    }
}
