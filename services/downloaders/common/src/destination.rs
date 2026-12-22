use std::io::ErrorKind;
use std::path::{Component, Path, PathBuf};

/// Resolve output below a trusted mount. Existing subdirectories must be real
/// directories, including when a later part of the path doesn't exist yet.
/// A display name, if used as a fallback, can only be one normal component.
pub fn resolve(
    root: &Path,
    requested: Option<&str>,
    fallback: Option<&str>,
) -> Result<PathBuf, String> {
    let base = root
        .canonicalize()
        .map_err(|e| format!("Cannot access download root: {e}"))?;
    let relative = match requested.filter(|s| !s.is_empty()) {
        Some(s) if Path::new(s).is_absolute() => Path::new(s)
            .strip_prefix(root)
            .or_else(|_| Path::new(s).strip_prefix(&base))
            .map_err(|_| "Destination outside download root")?,
        Some(s) => Path::new(s),
        None => match fallback {
            Some(name) if Path::new(name).file_name() == Some(name.as_ref()) => Path::new(name),
            Some(_) => return Err("Invalid output folder name".into()),
            None => return Ok(base),
        },
    };

    let mut path = base;
    for component in relative.components() {
        let Component::Normal(folder) = component else {
            return Err("Invalid destination component".into());
        };
        path.push(folder);
        match path.symlink_metadata() {
            Ok(meta) if !meta.is_dir() => return Err("Output path is not a directory".into()),
            Ok(_) => {}
            Err(e) if e.kind() == ErrorKind::NotFound => {}
            Err(e) => return Err(format!("Cannot inspect output directory: {e}")),
        }
    }
    Ok(path)
}

#[cfg(test)]
mod tests {
    use super::*;
    use std::fs;

    #[test]
    fn only_directories_below_the_mount_and_simple_names_are_allowed() {
        let root = std::env::temp_dir().join(uuid::Uuid::new_v4().to_string());
        fs::create_dir(&root).unwrap();
        let base = root.canonicalize().unwrap();
        let dest = base.join("album");
        assert_eq!(resolve(&root, None, None).unwrap(), base);
        assert_eq!(resolve(&root, None, Some("album")).unwrap(), dest);
        assert_eq!(resolve(&root, dest.to_str(), None).unwrap(), dest);
        assert_eq!(
            resolve(&root, Some("music/disc"), None).unwrap(),
            base.join("music/disc")
        );
        for invalid in ["", ".", "..", "music/disc", "music/", "/album"] {
            assert!(resolve(&root, None, Some(invalid)).is_err());
        }
        assert!(resolve(&root, Some("music/../disc"), None).is_err());
        assert!(resolve(&root, root.parent().unwrap().to_str(), None).is_err());
        #[cfg(unix)]
        {
            std::os::unix::fs::symlink(&base, root.join("alias")).unwrap();
            assert!(resolve(&root, Some("alias/new"), None).is_err());
            assert!(resolve(&root, None, Some("alias")).is_err());
        }
        fs::remove_dir_all(&root).unwrap();
    }
}
