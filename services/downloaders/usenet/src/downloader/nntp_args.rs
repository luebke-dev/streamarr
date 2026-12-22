//! Validate once at import and again on the wire, including restored jobs.
use crate::error::AppError;

pub(super) fn message_id(value: &str) -> Result<&str, AppError> {
    let id = value
        .strip_prefix('<')
        .and_then(|v| v.strip_suffix('>'))
        .unwrap_or(value);
    // RFC 3977 includes the enclosing angle brackets in 250 octets.
    if !(1..=248).contains(&id.len())
        || !id
            .bytes()
            .all(|b| b.is_ascii_graphic() && b != b'<' && b != b'>')
    {
        return Err(AppError::InvalidNzb("Invalid message identifier".into()));
    }
    Ok(id)
}

pub(super) fn group(value: &str) -> Result<&str, AppError> {
    if !(1..=504).contains(&value.len())
        || !value
            .bytes()
            .all(|b| b.is_ascii_graphic() && !matches!(b, b',' | b'<' | b'>'))
    {
        return Err(AppError::InvalidNzb("Invalid newsgroup".into()));
    }
    Ok(value)
}

pub(super) fn command(line: &str) -> Result<(), AppError> {
    if line.len() > 510 || line.bytes().any(|b| b.is_ascii_control()) {
        return Err(AppError::Nntp("Invalid NNTP command arguments".into()));
    }
    Ok(())
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn article_ids_are_single_tokens_with_one_envelope() {
        for v in ["example@news.test", "<example@news.test>"] {
            assert_eq!(message_id(v).unwrap(), "example@news.test");
        }
        assert!(message_id(&"a".repeat(248)).is_ok());
        assert!(message_id(&"a".repeat(249)).is_err());
        for v in [
            "",
            "<>",
            "unclosed>",
            "<nested<>",
            "a b",
            "a\tb",
            "a\nb",
            "a\rb",
            "ä",
        ] {
            assert!(message_id(v).is_err());
        }
    }

    #[test]
    fn invalid_fields_are_refused_before_sending() {
        assert!(group("alt.binaries.example").is_ok());
        assert!(group("a b").is_err());
        assert!(group("a\nb").is_err());
        assert!(command("AUTHINFO PASS contains spaces").is_ok());
        assert!(command("a\rb").is_err());
        assert!(command(&"x".repeat(511)).is_err());
    }
}
