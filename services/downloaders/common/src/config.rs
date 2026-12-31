//! Settings shared by the standalone downloaders.
use std::env;
use std::str::FromStr;

pub fn env_or(key: &str, default: &str) -> String {
    env::var(key).unwrap_or_else(|_| default.to_owned())
}

pub fn env_parse<T: FromStr>(key: &str, default: T) -> Result<T, String>
where
    T::Err: std::fmt::Display,
{
    match env::var(key) {
        Ok(value) => value
            .parse()
            .map_err(|e| format!("Invalid value for {key}: {e}")),
        Err(_) => Ok(default),
    }
}

pub fn server_address() -> Result<String, String> {
    let host = env_or("SERVER_HOST", "0.0.0.0");
    let port = env_parse("SERVER_PORT", 3000_u16)?;
    Ok(format!("{host}:{port}"))
}
