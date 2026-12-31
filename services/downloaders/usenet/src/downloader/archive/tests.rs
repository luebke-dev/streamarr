use super::*;
use uuid::Uuid;

fn zip(text: &str) -> io::Result<Manifest> {
    Manifest::parse(Format::Zip, text, 1)
}

#[test]
fn rejects_excessive_or_ambiguous_manifests_before_extraction() {
    let big = format!("Path = clip\nSize = {}", MAX_BYTES + 1);
    assert!(Manifest::parse(Format::Zip, &big, u64::MAX).is_err());
    assert!(zip("Path = a\nSize = 100\n\nPath = b\nSize = 101").is_err());
    assert!(zip("Path = a\nSize = 100\n\nPath = a\nSize = 100").is_err());
    assert!(zip("Path = a\nSize = 200").is_ok());
    let many: String = (0..=MAX_ENTRIES)
        .map(|n| format!("Path = a{n}\nSize = 1\n\n"))
        .collect();
    assert!(Manifest::parse(Format::Zip, &many, 9999).is_err());
    for name in [
        "/absolute",
        "../parent",
        "dir/../sibling",
        "dir\\..\\item",
        "a:b",
        "a//b",
    ] {
        assert!(zip(&format!("Path = {name}\nSize = 1")).is_err());
    }
    assert!(zip("Path = a\nSize = 2\nSymbolic Link = b").is_err());
    assert!(Manifest::parse(Format::Rar, "Name: a\nType: Unix symbolic link\nSize: 1", 1).is_err());
}

#[test]
fn rar_volumes_are_counted_once_and_require_a_complete_sequence() {
    let start = "Name: film\nType: File\nSize: 8\nRatio: -->\n\n";
    let end = "Name: film\nType: File\nSize: 8\nRatio: <--\nCRC32: 01020304\n";
    for part in [start, end] {
        assert!(Manifest::parse(Format::Rar, part, 1).is_err());
    }
    let full = Manifest::parse(Format::Rar, &format!("{start}{end}"), 1).unwrap();
    assert_eq!(full.files.len(), 1);
    assert_eq!(full.bytes, 8);
    assert_eq!(full.files[0].crc, Some(0x01020304));
    assert!(first_rar("sample.part001.rar"));
    assert!(!first_rar("sample.part02.rar"));
    assert!(in_volume_set("file.rar", "file.r00"));
    assert!(in_volume_set("file.part01.rar", "file.part02.rar"));
    assert!(!in_volume_set("file.part01.rar", "other.part02.rar"));
    assert!(!in_volume_set("file.rar", "file.par2"));
}

#[tokio::test]
async fn verifies_actual_lengths_and_checksums_before_publication() -> io::Result<()> {
    let dir = std::env::temp_dir().join(Uuid::new_v4().to_string());
    let stage = dir.join(STAGE);
    fs::create_dir(&dir).await?;
    let list = "Path = series\nFolder = +\n\nPath = series/e1\nSize = 3\nCRC = 352441C2\n\nPath = e2\nSize = 2\n";
    for mut bytes in [&b"ab"[..], b"abc123", b"xyz12"] {
        fs::create_dir(&stage).await?;
        assert!(
            write_stream(&mut bytes, zip(list)?, &stage, &Processing::new())
                .await
                .is_err()
        );
        assert!(!dir.join("e2").exists());
        reset(&dir).await?;
    }
    fs::create_dir(&stage).await?;
    let progress = Processing::new();
    write_stream(&mut &b"abc12"[..], zip(list)?, &stage, &progress).await?;
    assert_eq!(
        progress.snapshot(),
        Phase::Extracting {
            processed_bytes: 5,
            total_bytes: 5
        }
    );
    fs::write(dir.join("e2"), "sidecar").await?;
    assert!(publish(&dir).await.is_err());
    assert!(!dir.join("series").exists());
    assert_eq!(fs::read(dir.join("e2")).await?, b"sidecar");
    fs::remove_file(dir.join("e2")).await?;
    publish(&dir).await?;
    assert_eq!(fs::read(dir.join("series/e1")).await?, b"abc");
    assert_eq!(fs::read(dir.join("e2")).await?, b"12");
    fs::remove_dir_all(dir).await
}
