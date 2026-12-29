// Run by tools/release/test_desktop.py with an isolated TLS fixture.
use super::{verify_target, UpdateError};
use std::path::PathBuf;
use tauri_plugin_updater::UpdaterExt;

#[test]
#[ignore = "requires the local signed HTTPS release fixture"]
fn signed_upgrade() {
    let dir = PathBuf::from(std::env::var_os("STREAMARR_UPDATE_FIXTURE").unwrap());
    let endpoint = std::env::var("STREAMARR_UPDATE_TEST_URL").unwrap();
    let target = std::env::var("STREAMARR_UPDATE_TEST_TARGET").unwrap();
    assert!(matches!(
        target.as_str(),
        "linux-x86_64-portable" | "linux-x86_64-appimage"
    ));
    assert!(endpoint.starts_with("https://127.0.0.1:"));
    // The test may update only a dummy file, never a package installed on the host.
    assert!(tauri::utils::platform::bundle_type().is_none());
    let installed = dir.join("installed");
    let original = std::fs::read(&installed).unwrap();
    let mut context = tauri::test::mock_context(tauri::test::noop_assets());
    let config: serde_json::Value =
        serde_json::from_str(include_str!("../../../tauri.conf.json")).unwrap();
    context
        .config_mut()
        .plugins
        .0
        .insert("updater".into(), config["plugins"]["updater"].clone());
    context.package_info_mut().version = "2026.12.0-beta.2".parse().unwrap();
    let app = tauri::test::mock_builder()
        .plugin(tauri_plugin_updater::Builder::new().build())
        .build(context)
        .unwrap();
    let public = std::fs::read_to_string(dir.join("fixture.key.pub")).unwrap();
    tauri::async_runtime::block_on(async {
        for case in ["older", "mismatch", "corrupt", "wrongTarget", "latest"] {
            let client = app
                .updater_builder()
                .executable_path(&installed)
                .pubkey(public.trim())
                .target(target.clone())
                .endpoints(vec![format!("{endpoint}/{case}.json").parse().unwrap()])
                .unwrap()
                .configure_client(|c| c.https_only(true).no_proxy())
                .build()
                .unwrap();
            let update = client.check().await.unwrap();
            if case == "older" {
                assert!(update.is_none());
                continue;
            }
            let update = update.unwrap();
            let bytes = update.download(|_, _| {}, || {}).await;
            if matches!(case, "mismatch" | "corrupt") {
                assert!(bytes.is_err(), "{case}");
                continue;
            }
            let bytes = bytes.unwrap();
            if case == "wrongTarget" {
                assert_eq!(verify_target(&update), Err(UpdateError::Verification));
                continue;
            }
            verify_target(&update).unwrap();
            assert_eq!(std::fs::read(&installed).unwrap(), original);
            assert_ne!(original, bytes);
            update.install(&bytes).unwrap();
            assert_eq!(std::fs::read(&installed).unwrap(), bytes);
        }
    });
}
