# ISO 639-1 <-> ISO 639-2 mapping for common languages
# Maps both bibliographic (B) and terminological (T) codes
_ISO_MAP: dict[str, set[str]] = {
    "de": {"ger", "deu"},
    "en": {"eng"},
    "fr": {"fre", "fra"},
    "es": {"spa"},
    "it": {"ita"},
    "ja": {"jpn"},
    "ko": {"kor"},
    "zh": {"zho", "chi"},
    "pt": {"por"},
    "ru": {"rus"},
    "pl": {"pol"},
    "nl": {"nld", "dut"},
    "sv": {"swe"},
    "no": {"nor", "nob", "nno"},
    "da": {"dan"},
    "fi": {"fin"},
    "cs": {"ces", "cze"},
    "hu": {"hun"},
    "tr": {"tur"},
    "ar": {"ara"},
    "hi": {"hin"},
    "th": {"tha"},
    "uk": {"ukr"},
    "el": {"ell", "gre"},
    "he": {"heb"},
    "ro": {"ron", "rum"},
}


def match_language(stream_lang: str, preferred: str) -> bool:
    """Match a stream language tag against a user preference.

    Handles the mismatch between ISO 639-1 codes stored in user preferences
    (e.g. 'de', 'en', 'ja') and ISO 639-2 codes used by ffprobe/MKV files
    (e.g. 'ger'/'deu', 'eng', 'jpn').
    """
    if not stream_lang or not preferred:
        return False

    stream_lang = stream_lang.lower()
    preferred = preferred.lower()

    # Direct match or prefix match (e.g. 'de' matches 'deu', 'en' matches 'eng')
    if stream_lang.startswith(preferred) or preferred.startswith(stream_lang):
        return True

    return stream_lang in _ISO_MAP.get(preferred, ()) or preferred in _ISO_MAP.get(
        stream_lang, ()
    )


LANGUAGE_CODES = frozenset(_ISO_MAP)
_CODES = {key: key for key in _ISO_MAP} | {
    alias: key for key, aliases in _ISO_MAP.items() for alias in aliases
}


def language_code(tag: str | None) -> str | None:
    """Only unambiguous ISO tags can authorize removing an audio stream."""
    return _CODES.get((tag or "").strip().lower().replace("_", "-").split("-")[0])


def metadata_language(tag: object) -> str:
    """Canonical provider language, including locales outside the audio preference list."""
    if not isinstance(tag, str):
        return ""
    code = tag.strip().replace("_", "-").split("-", 1)[0].lower()
    if not (code.isascii() and code.isalpha() and len(code) in {2, 3}) or code in {
        "und",
        "zxx",
        "mul",
    }:
        return ""
    return language_code(code) or code
