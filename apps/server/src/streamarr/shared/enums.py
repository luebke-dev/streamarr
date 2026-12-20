from enum import StrEnum


class CaseInsensitiveStrEnum(StrEnum):
    """StrEnum that accepts values case-insensitively."""

    @classmethod
    def _missing_(cls, value):
        if isinstance(value, str):
            upper = value.upper()
            for member in cls:
                if member.value == upper:
                    return member
        return None
