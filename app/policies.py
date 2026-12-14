"""Policy rules for intent transitions, auto-reply, hostility, off-topic, and customer choices."""

import re
from typing import Optional

# Action Commitment Phrases
ACTION_INTENT_PATTERNS = [
    r"\b(ok\s*,?\s+)?(let'?s\s+do\s+it)\b",
    r"\bgo\s+ahead\b",
    r"\bdo\s+it\b",
    r"\bi\s+want\s+to\s+join\b",
    r"\bsend\s+(it|the\s+abstract|the\s+draft|the\s+checklist|the\s+guide|me\s+the)\b",
    r"\bproceed\b",
    r"\bwhat'?s\s+next\b",
    r"\bconfirm\b",
    r"\byes\s*,?\s*(please\s+)?(send|draft|schedule|do|publish|prepare|share|approve|renew|queue)\b",
    r"\byes\s+please\b",
    r"\bsure\s*,?\s*(send|do|let'?s|go\s+ahead)\b",
    r"\bsounds\s+good\b",
    r"\bpublish\s+(it|now)\b",
    r"\bschedule\s+it\b",
]

# Auto-Reply Phrasing
AUTO_REPLY_PATTERNS = [
    r"thank\s+you\s+for\s+contacting",
    r"our\s+team\s+will\s+respond\s+shortly",
    r"we\s+have\s+received\s+your\s+message",
    r"automated\s+(response|reply|message)",
    r"outside\s+(our\s+)?business\s+hours",
    r"business\s+hours",
    r"will\s+get\s+back\s+to\s+you",
    r"thanks\s+for\s+reaching\s+out",
    r"auto-?reply",
    r"currently\s+unavailable",
    r"away\s+from\s+(the\s+|my\s+)?phone",
    r"reply\s+as\s+soon\s+as\s+possible",
]

# Hostile / Opt-out Phrasing
HOSTILE_PATTERNS = [
    r"\bstop\b",
    r"\bdo\s*n'?t\s+(message|text|contact|bother)\b",
    r"\bdo\s+not\s+(message|text|contact|bother)\b",
    r"\bnot\s+interested\b",
    r"\bremove\s+me\b",
    r"\buseless\s+spam\b",
    r"\bstop\s+(sending|messaging|spamming)\b",
    r"\bwhy\s+are\s+you\s+bothering\b",
    r"\bunsubscribe\b",
    r"\bspam\b",
    r"\bleave\s+me\s+alone\b",
    r"\bopt\s*out\b",
]

# Off-topic / Curveball Phrasing -> (pattern, domain_label, specialist_role)
OFF_TOPIC_RULES = [
    (r"\bgst\b|\bincome\s+tax\b|\btax\s+filing\b|\btax\b|\baccounting\b|\btds\b", "GST and tax filing", "your CA"),
    (r"\bloan\b|\bcredit\s+line\b|\bmortgage\b|\bfunding\b", "business financing and loans", "your bank or financial advisor"),
    (r"\bfssai\s+licen|\blegal\s+notice\b|\blawsuit\b|\bcourt\b", "legal and licensing compliance", "your legal advisor"),
    (r"\bweather\b|\bcricket\s+score\b|\bstock\s+market\b|\bcrypto\b", "general off-topic queries", "a dedicated resource"),
]


def detect_action_intent(text: str) -> bool:
    """Returns True if message represents explicit merchant commitment/action intent."""
    lower = (text or "").lower().strip()
    if lower in ("1", "yes", "ok", "okay", "yep", "haan", "ha"):
        return True
    for pat in ACTION_INTENT_PATTERNS:
        if re.search(pat, lower):
            return True
    return False


def detect_auto_reply(text: str) -> bool:
    """Returns True if message matches canned WhatsApp business auto-reply."""
    lower = (text or "").lower()
    for pat in AUTO_REPLY_PATTERNS:
        if re.search(pat, lower):
            return True
    return False


def detect_hostile_or_optout(text: str) -> bool:
    """Returns True if message is opt-out or hostile."""
    lower = (text or "").lower()
    for pat in HOSTILE_PATTERNS:
        if re.search(pat, lower):
            return True
    return False


def detect_off_topic(text: str) -> Optional[str]:
    """Returns a descriptive off-topic string if detected, else None."""
    lower = (text or "").lower()
    for pat, label, _ in OFF_TOPIC_RULES:
        if re.search(pat, lower):
            return label
    return None


def detect_off_topic_with_advisor(text: str) -> Optional[tuple[str, str]]:
    """Returns (domain_label, specialist_role) if off-topic, else None."""
    lower = (text or "").lower()
    for pat, label, advisor in OFF_TOPIC_RULES:
        if re.search(pat, lower):
            return (label, advisor)
    return None


def detect_numeric_or_binary_choice(text: str) -> Optional[str]:
    """Extracts clean choice token ('1', '2', 'confirm', 'cancel') when short reply is sent."""
    clean = (text or "").strip().lower()
    if clean in ("1", "option 1", "one"):
        return "1"
    if clean in ("2", "option 2", "two", "skip", "later", "no"):
        return "2"
    if clean in ("confirm", "confirmed", "yes confirm"):
        return "confirm"
    if clean in ("cancel", "cancelled"):
        return "cancel"
    return None
