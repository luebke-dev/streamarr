//! Translate one line to printable physical keys on the game session's XKB layout.
//! No host keyboard injection, clipboard, composition sequences or arbitrary events.
use super::js_code_to_linux;
use std::collections::HashMap;
use xkbcommon::xkb;

pub(crate) const MAX_CHARS: usize = 200;

fn key(code: &str) -> Option<xkb::Keycode> {
    // The XKB evdev keycodes start eight positions after the kernel's codes.
    js_code_to_linux(code).map(|id| xkb::Keycode::new(id + 8))
}

fn printable_codes() -> impl Iterator<Item = String> {
    ('A'..='Z')
        .map(|letter| format!("Key{letter}"))
        .chain(('0'..='9').map(|digit| format!("Digit{digit}")))
        .chain(
            [
                "Space",
                "Minus",
                "Equal",
                "BracketLeft",
                "BracketRight",
                "Semicolon",
                "Quote",
                "Backquote",
                "Backslash",
                "Comma",
                "Period",
                "Slash",
                "IntlBackslash",
            ]
            .into_iter()
            .map(str::to_owned),
        )
}

/// Resolve every character before admitting the first event. A layout without
/// the requested characters must not type a partial message or a different one.
pub(crate) fn strokes(layout: &str, text: &str) -> Option<Vec<Vec<String>>> {
    if text.is_empty()
        || text.chars().count() > MAX_CHARS
        || text
            .chars()
            .any(|c| c.is_control() || (c != ' ' && c.is_whitespace()))
    {
        return None;
    }
    let ctx = xkb::Context::new(xkb::CONTEXT_NO_ENVIRONMENT_NAMES);
    let map = xkb::Keymap::new_from_names(
        &ctx,
        "evdev",
        "pc105",
        layout,
        "",
        None,
        xkb::KEYMAP_COMPILE_NO_FLAGS,
    )?;
    let mut keys = HashMap::new();
    let altgr = xkb::State::new(&map)
        .key_get_one_sym(key("AltRight")?)
        .raw()
        == xkb::keysyms::KEY_ISO_Level3_Shift;
    for modifiers in [
        &[][..],
        &["ShiftLeft"],
        &["AltRight"],
        &["AltRight", "ShiftLeft"],
    ] {
        if !altgr && modifiers.contains(&"AltRight") {
            continue;
        }
        let mut state = xkb::State::new(&map);
        for modifier in modifiers {
            state.update_key(key(modifier)?, xkb::KeyDirection::Down);
        }
        for code in printable_codes() {
            let Some(ch) = char::from_u32(state.key_get_utf32(key(&code)?)) else {
                continue;
            };
            if ch.is_control() {
                continue;
            }
            keys.entry(ch).or_insert_with(|| {
                modifiers
                    .iter()
                    .map(|s| (*s).to_string())
                    .chain([code])
                    .collect::<Vec<_>>()
            });
        }
    }
    text.chars().map(|ch| keys.get(&ch).cloned()).collect()
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn types_a_german_chat_prefix_in_order_without_enter() {
        let line = strokes("de", "/g moin").unwrap();
        assert_eq!(line[0], ["ShiftLeft", "Digit7"]);
        assert_eq!(
            line[1..],
            [["KeyG"], ["Space"], ["KeyM"], ["KeyO"], ["KeyI"], ["KeyN"]]
        );
        let line = strokes("de", "ZyÜß@").unwrap();
        assert_eq!(line[0], ["ShiftLeft", "KeyY"]);
        assert_eq!(line[1], ["KeyZ"]);
        assert_eq!(line[2], ["ShiftLeft", "BracketLeft"]);
        assert_eq!(line[3], ["Minus"]);
        assert_eq!(line[4], ["AltRight", "KeyQ"]);
    }

    #[test]
    fn text_uses_the_configured_layout_and_preserves_spaces_and_repeats() {
        let us = strokes("us", "/gg A! ").unwrap();
        assert_eq!(us[0], ["Slash"]);
        assert_eq!(us[1], us[2]);
        assert_eq!(us[3], ["Space"]);
        assert_eq!(us[4], ["ShiftLeft", "KeyA"]);
        assert_eq!(us[5], ["ShiftLeft", "Digit1"]);
        assert_eq!(us[6], ["Space"]);
        assert_eq!(strokes("fr", "a").unwrap()[0], ["KeyQ"]);
        assert_eq!(strokes("ru", "я").unwrap()[0], ["KeyZ"]);
        assert_eq!(
            strokes("us", &"a".repeat(MAX_CHARS)).unwrap().len(),
            MAX_CHARS
        );
    }

    #[test]
    fn unsupported_characters_reject_the_whole_line() {
        for line in [
            "",
            "hi\n",
            "a\rb",
            "\t",
            "a\0",
            "go\u{1b}",
            "text\u{2028}",
            "hi🐾",
            "hiü",
            "hi\u{202e}",
        ] {
            assert!(strokes("us", line).is_none());
        }
        assert!(strokes("us", &"a".repeat(MAX_CHARS + 1)).is_none());
    }
}
