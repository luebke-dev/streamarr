//! Persist the network policy with this service's queue. The API encrypts
//! the profile before it reaches us. Authenticate the required flag too.
use super::{
    profile::{Profile, MAX_PROFILE},
    tunnel::offline,
};
use crate::{auth::ServiceAuth, database};
use base64::{
    engine::general_purpose::{STANDARD, URL_SAFE_NO_PAD},
    Engine,
};
use ring::{
    aead::{Aad, LessSafeKey, Nonce},
    hmac,
};
use rusqlite::Connection;
use std::{
    fs::{self, File},
    io,
    path::PathBuf,
    sync::{Arc, Mutex},
};
use zeroize::Zeroizing;

pub(super) struct Store {
    db: Arc<Mutex<Connection>>,
    marker: Option<PathBuf>,
    cipher: LessSafeKey,
    signing: hmac::Key,
    identity: hmac::Key,
}

#[derive(Clone, PartialEq, Eq)]
pub(super) struct Policy {
    pub enabled: bool,
    pub sealed: Option<Vec<u8>>,
}

impl Policy {
    pub const BLOCKED: Self = Self {
        enabled: true,
        sealed: None,
    };
}

impl Store {
    pub fn open(db: Arc<Mutex<Connection>>, auth: &ServiceAuth) -> io::Result<Self> {
        let marker = {
            let conn = database::lock(&db).map_err(io::Error::other)?;
            conn.path()
                .filter(|s| !s.is_empty())
                .map(|p| PathBuf::from(format!("{p}.vpn-required")))
        };
        let store = Self {
            db,
            marker,
            cipher: auth.profile_key(),
            signing: auth.policy_key(),
            identity: auth.network_key(b"streamarr/network/device/v1"),
        };
        {
            let conn = database::lock(&store.db).map_err(io::Error::other)?;
            let tx = conn.unchecked_transaction().map_err(io::Error::other)?;
            let exists: bool = tx.query_row("SELECT EXISTS(SELECT 1 FROM sqlite_master WHERE type='table' AND name='wireguard_policy')", [], |row| row.get(0)).map_err(io::Error::other)?;
            if !exists {
                tx.execute_batch(
                    "CREATE TABLE wireguard_policy (
                        singleton INTEGER PRIMARY KEY CHECK(singleton=1),
                        record BLOB NOT NULL, tag BLOB NOT NULL
                    )",
                )
                .map_err(io::Error::other)?;
                // Never bootstrap direct after the queue is recreated while
                // this data directory still has a mandatory VPN.
                if !store.required() {
                    store.write(
                        &tx,
                        &Policy {
                            enabled: false,
                            sealed: None,
                        },
                    )?;
                }
            }
            tx.commit().map_err(io::Error::other)?;
        }
        Ok(store)
    }

    fn required(&self) -> bool {
        self.marker
            .as_ref()
            .is_some_and(|p| p.try_exists().unwrap_or(true))
    }

    pub fn read(&self) -> io::Result<Policy> {
        let db = database::lock(&self.db).map_err(io::Error::other)?;
        let (record,tag): (Vec<u8>,Vec<u8>) = db.query_row(
            "SELECT record, tag FROM wireguard_policy WHERE singleton=1 AND length(record)<=? AND length(tag)=32",
            [MAX_PROFILE as i64 + 29], |row| Ok((row.get(0)?,row.get(1)?))
        ).map_err(io::Error::other)?;
        hmac::verify(&self.signing, &record, &tag).map_err(|_| offline())?;
        let (&flag, body) = record.split_first().ok_or_else(offline)?;
        if flag > 1 || (flag == 0 && self.required()) {
            return Err(offline());
        }
        Ok(Policy {
            enabled: flag == 1,
            sealed: (!body.is_empty()).then(|| body.to_vec()),
        })
    }

    fn write(&self, db: &Connection, policy: &Policy) -> io::Result<()> {
        let mut record = vec![u8::from(policy.enabled)];
        if let Some(raw) = &policy.sealed {
            record.extend_from_slice(raw);
        }
        let tag = hmac::sign(&self.signing, &record);
        db.execute(
            "INSERT OR REPLACE INTO wireguard_policy VALUES(1,?,?)",
            [record.as_slice(), tag.as_ref()],
        )
        .map_err(io::Error::other)?;
        Ok(())
    }

    pub fn save(&self, policy: &Policy) -> io::Result<()> {
        // Set the independent safety marker BEFORE enabling. Remove it only
        // AFTER committing an explicitly confirmed return to direct mode.
        if let Some(path) = self.marker.as_ref().filter(|_| policy.enabled) {
            if !path.try_exists()? {
                File::create_new(path)?.sync_all()?;
                File::open(path.parent().ok_or_else(offline)?)?.sync_all()?;
            }
        }
        {
            let db = database::lock(&self.db).map_err(io::Error::other)?;
            self.write(&db, policy)?;
        }
        if let Some(path) = self.marker.as_ref().filter(|_| !policy.enabled) {
            if path.try_exists()? {
                fs::remove_file(path)?;
                File::open(path.parent().ok_or_else(offline)?)?.sync_all()?;
            }
        }
        Ok(())
    }

    // Only the authenticated coordinator sees this correlation value. Never
    // include an actual WireGuard key in the status or error response.
    pub fn device(&self, profile: &Profile) -> String {
        let public = boringtun::x25519::PublicKey::from(&profile.private);
        URL_SAFE_NO_PAD.encode(hmac::sign(&self.identity, public.as_bytes()))
    }

    pub fn import(value: &str) -> Result<Vec<u8>, &'static str> {
        if value.len() > ((MAX_PROFILE + 28).div_ceil(3)) * 4 {
            return Err("invalid_profile");
        }
        STANDARD.decode(value).map_err(|_| "invalid_profile")
    }

    pub fn unseal(&self, policy: &Policy) -> Result<Profile, &'static str> {
        let raw = policy.sealed.as_ref().ok_or("profile_required")?;
        if raw.len() <= 28 || raw.len() > MAX_PROFILE + 28 {
            return Err("unreadable_profile");
        }
        let (nonce, ciphertext) = raw.split_at(12);
        let mut bytes = Zeroizing::new(ciphertext.to_vec());
        let nonce = Nonce::try_assume_unique_for_key(nonce).map_err(|_| "unreadable_profile")?;
        let body = self
            .cipher
            .open_in_place(nonce, Aad::empty(), &mut bytes)
            .map_err(|_| "unreadable_profile")?;
        Profile::parse(std::str::from_utf8(body).map_err(|_| "invalid_profile")?)
    }
}
