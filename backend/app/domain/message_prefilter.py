import re


_RECRUITING_SIGNAL = re.compile(
    r"\b(?:applications?|applicants?|apply|applied|applying|"
    r"candidates?|candidacy|intern(?:ship)?s?|"
    r"recruit(?:er|ers|ing|ment)?|hiring|interviews?|assessments?|"
    r"offers?|rejections?|reject(?:ed)?|withdraw(?:al|n|ing)?|"
    r"positions?|openings?|careers?|jobs?|screens?|rounds?)\b|"
    r"\bunfortunately\b|\bunder\s+review\b",
    re.IGNORECASE,
)


def message_may_be_recruiting(message_text: str) -> bool:
    if not isinstance(message_text, str):
        raise TypeError("message_text must be a string")
    return _RECRUITING_SIGNAL.search(message_text) is not None
