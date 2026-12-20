use std::io::{self, ErrorKind};
use std::path::Path;
use tokio::fs;

fn invalid(message: &str) -> io::Error {
    io::Error::new(ErrorKind::InvalidData, message)
}

/// Validate the entire unpacked tree before moving any payload. Both roots
/// already exist and the worker removes the temporary tree only on success.
pub(super) async fn move_completed(source: &Path, destination: &Path) -> io::Result<Vec<String>> {
    let source = fs::canonicalize(source).await?;
    let destination = fs::canonicalize(destination).await?;
    if destination.starts_with(&source) || source.starts_with(&destination) {
        return Err(invalid("Overlapping download directories"));
    }
    let mut pending = vec![(source, destination.clone())];
    let mut files = Vec::new();
    let mut has_data = false;
    while let Some((dir, target)) = pending.pop() {
        let mut entries = fs::read_dir(dir).await?;
        while let Some(entry) = entries.next_entry().await? {
            let dst = target.join(entry.file_name());
            let kind = entry.file_type().await?;
            match fs::symlink_metadata(&dst).await {
                Ok(meta) if kind.is_dir() && meta.is_dir() => {}
                Ok(_) => return Err(invalid("Download destination already occupied")),
                Err(e) if e.kind() == ErrorKind::NotFound => {}
                Err(e) => return Err(e),
            }
            if kind.is_dir() {
                pending.push((entry.path(), dst));
            } else if kind.is_file() {
                has_data |= entry.metadata().await?.len() > 0;
                files.push((entry.path(), dst));
            } else {
                return Err(invalid("Unexpected link or special file in download"));
            }
        }
    }
    if !has_data {
        return Err(invalid("Download contains no non-empty files"));
    }
    let mut produced = Vec::with_capacity(files.len());
    for (src, dst) in files {
        let relative = dst
            .strip_prefix(&destination)
            .map_err(|_| invalid("Invalid target"))?;
        produced.push(relative.to_string_lossy().into_owned());
        fs::create_dir_all(dst.parent().unwrap()).await?;
        match fs::rename(&src, &dst).await {
            Ok(()) => {}
            Err(e) if e.kind() == ErrorKind::CrossesDevices => {
                fs::copy(&src, &dst).await?;
                fs::remove_file(src).await?;
            }
            Err(e) => return Err(e),
        }
    }
    Ok(produced)
}

#[cfg(test)]
mod tests {
    use super::*;

    #[tokio::test]
    async fn validates_and_preserves_nested_output() -> io::Result<()> {
        let root = std::env::temp_dir().join(uuid::Uuid::new_v4().to_string());
        let src = root.join("temp");
        let dst = root.join("books");
        fs::create_dir_all(src.join("author/title")).await?;
        fs::create_dir(&dst).await?;
        fs::write(src.join("empty"), b"").await?;
        assert_eq!(
            move_completed(&src, &dst).await.unwrap_err().kind(),
            ErrorKind::InvalidData
        );
        fs::write(src.join("author/title/book.pdf"), b"%PDF").await?;
        #[cfg(unix)]
        {
            fs::symlink(&root, dst.join("author")).await?;
            assert!(move_completed(&src, &dst).await.is_err());
            fs::remove_file(dst.join("author")).await?;
        }
        fs::write(dst.join("unrelated"), b"old").await?;
        let mut files = move_completed(&src, &dst).await?;
        files.sort();
        assert_eq!(files, ["author/title/book.pdf", "empty"]);
        assert_eq!(fs::read(dst.join("author/title/book.pdf")).await?, b"%PDF");
        assert!(dst.join("empty").is_file());
        fs::remove_dir_all(root).await
    }
}
