//! Public, verified software from the shared cache. The request names a digest,
//! never a host path. Only that one directory is visible to the session.
use anyhow::{ensure, Result};

pub(super) const MOUNT: &str = "/run/streamarr-packages";
const KEYS: [(&str, &str); 3] = [
    ("STREAMARR_RUNNER_PACKAGE", "runner"),
    ("STREAMARR_PROTON_PACKAGE", "proton"),
    ("STREAMARR_RUNTIME_PACKAGE", "runtime"),
];

#[derive(Debug)]
pub(super) struct Package {
    pub slot: &'static str,
    pub directory: String,
}

pub(crate) fn is_package_key(key: &str) -> bool {
    KEYS.iter().any(|(name, _)| key == *name)
}

pub(super) fn valid_key(key: &str) -> bool {
    key.len() == 64
        && key
            .bytes()
            .all(|c| c.is_ascii_digit() || (b'a'..=b'f').contains(&c))
}

pub(super) fn requested(env: &[String]) -> Result<Vec<Package>> {
    let mut result = Vec::new();
    for (name, slot) in KEYS {
        let mut values = env
            .iter()
            .filter_map(|s| s.split_once('='))
            .filter_map(|(key, value)| (key == name).then_some(value));
        if let Some(key) = values.next() {
            ensure!(
                values.next().is_none() && valid_key(key),
                "Invalid runner package identity"
            );
            result.push(Package {
                slot,
                directory: format!("runner-packages/{key}"),
            });
        }
    }
    Ok(result)
}

#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn only_digests_are_accepted_once_per_slot() {
        let env = |key: &str| format!("STREAMARR_RUNNER_PACKAGE={key}");
        let good = "1234abcd".repeat(8);
        for bad in [
            "",
            "/tmp/file",
            "../other",
            &"Z".repeat(64),
            &".".repeat(64),
            &"a".repeat(65),
        ] {
            assert!(requested(&[env(bad)]).is_err());
        }
        assert!(requested(&[env(&good), env(&good)]).is_err());
        let selected = requested(&[env(&good), "SOMETHING_ELSE=/tmp".into()]).unwrap();
        assert_eq!(selected.len(), 1);
        assert_eq!(selected[0].slot, "runner");
        assert_eq!(selected[0].directory, format!("runner-packages/{good}"));
    }
}
