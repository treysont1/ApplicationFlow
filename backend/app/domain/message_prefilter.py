import re


GMAIL_PREFILTER_TERMS = (
    "application",
    "applications",
    "applicant",
    "applicants",
    "apply",
    "applied",
    "applying",
    "candidate",
    "candidates",
    "candidacy",
    "intern",
    "interns",
    "internship",
    "internships",
    "recruit",
    "recruiter",
    "recruiters",
    "recruiting",
    "recruitment",
    "hiring",
    "interview",
    "interviews",
    "assessment",
    "assessments",
    "offer",
    "offers",
    "rejection",
    "rejections",
    "reject",
    "rejected",
    "withdraw",
    "withdrawal",
    "withdrawn",
    "withdrawing",
    "position",
    "positions",
    "opening",
    "openings",
    "career",
    "careers",
    "job",
    "jobs",
    "screen",
    "screens",
    "round",
    "rounds",
    "unfortunately",
)
GMAIL_PREFILTER_PHRASES = ("under review",)
_RECRUITING_SIGNAL = re.compile(
    r"\b(?:"
    + "|".join(re.escape(term) for term in GMAIL_PREFILTER_TERMS)
    + r")\b|\bunder\s+review\b",
    re.IGNORECASE,
)


def message_may_be_recruiting(message_text: str) -> bool:
    if not isinstance(message_text, str):
        raise TypeError("message_text must be a string")
    return _RECRUITING_SIGNAL.search(message_text) is not None
