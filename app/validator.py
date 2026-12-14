"""Deterministic Grounding & Anti-Hallucination Validator for Vera messages."""

import re
from typing import List, Optional, Set, Tuple
from app.evidence import EvidenceCard

URL_PATTERN = re.compile(
    r"https?://\S+|www\.\S+|\b[a-zA-Z0-9.-]+\.(?:com|org|io|in|ai|net|co\.in)(?:/\S*)?",
    re.IGNORECASE,
)

# Internal engineering / schema jargon that must NEVER leak to merchants or customers
INTERNAL_JARGON_REPLACEMENTS = [
    (re.compile(r"\b(?:trigger_id|suppression_key|category_slug|merchant_id|customer_id|evidencecard|ewsa)\b", re.IGNORECASE), ""),
    (re.compile(r"\b(?:lapsed_soft|lapsed_hard|curious_ask_due|perf_dip|perf_spike|merchant_on_behalf)\b", re.IGNORECASE), "update"),
    (re.compile(r"\b(?:send_as|placeholder)\b", re.IGNORECASE), ""),
]

# Small/universal conversational numbers (Reply 1/2, 5 min, 10am, 24h, 48-72h, 30-day, 100%, etc.)
_COMMON_CONV_NUMBERS: Set[str] = {
    "1", "2", "3", "4", "5", "6", "7", "8", "10", "12", "14", "15", "20", "24", "30", "48", "60", "72", "90", "100",
    "2025", "2026",
}


def _normalize_taboo(raw_taboo: str) -> str:
    # Strip parenthetical guidance such as "FDA-approved (use only when actually applicable)"
    return re.sub(r"\s*\([^)]*\)", "", raw_taboo).strip()


def _extract_numbers(text: str) -> Set[str]:
    nums: Set[str] = set()
    for m in re.findall(r"\d+(?:,\d+)*(?:\.\d+)?", text or ""):
        nums.add(m)
        nums.add(m.replace(",", ""))
    return nums


class GroundingValidator:
    @staticmethod
    def validate_and_repair(
        body: str,
        evidence: EvidenceCard,
        past_bodies: Optional[List[str]] = None,
    ) -> Tuple[bool, str, List[str]]:
        """
        Deterministically inspects and repairs message body.
        Enforces:
        - URL prohibition (strips any URLs)
        - Vocab taboos (replaces prohibited claims like 'guaranteed' or 'cure')
        - Internal jargon sanitization
        - Anti-repetition prohibition (exact + near-duplicate detection)
        """
        repairs: List[str] = []
        cleaned = (body or "").strip()

        # 1. URL Check and Removal (Strict Failure Prevention)
        if URL_PATTERN.search(cleaned):
            cleaned = URL_PATTERN.sub("", cleaned).strip()
            cleaned = re.sub(r"\s{2,}", " ", cleaned)
            cleaned = re.sub(r"\s+([.,!?])", r"\1", cleaned)
            repairs.append("Removed prohibited URL from message body")

        # 2. Taboo Words Check and Replacement
        raw_taboos = evidence.vocab_taboo or ["guaranteed", "cure", "100% safe", "miracle"]
        for raw_taboo in raw_taboos:
            taboo = _normalize_taboo(raw_taboo).lower()
            if not taboo or len(taboo) < 3:
                continue
            pattern = re.compile(rf"\b{re.escape(taboo)}\b", re.IGNORECASE)
            if pattern.search(cleaned):
                replacement = "effective"
                if "cure" in taboo:
                    replacement = "care"
                elif "safe" in taboo:
                    replacement = "tested"
                elif "best" in taboo:
                    replacement = "trusted"
                elif "miracle" in taboo:
                    replacement = "proven"
                elif "shred" in taboo or "weight loss" in taboo:
                    replacement = "fitness progress"
                cleaned = pattern.sub(replacement, cleaned)
                repairs.append(f"Replaced prohibited taboo word '{taboo}' with '{replacement}'")

        # 3. Internal Jargon Leak Sanitization
        for jargon_pat, rep in INTERNAL_JARGON_REPLACEMENTS:
            if jargon_pat.search(cleaned):
                cleaned = jargon_pat.sub(rep, cleaned)
                cleaned = re.sub(r"\s{2,}", " ", cleaned).strip()
                repairs.append("Sanitized internal technical jargon")

        # 4. Cleanup accidental duplicate consecutive words or double punctuation
        cleaned = re.sub(r"\.\.+", ".", cleaned)
        cleaned = re.sub(r"\s{2,}", " ", cleaned).strip()

        # 5. Anti-Repetition Check (Exact or near-verbatim)
        if past_bodies:
            cleaned_tokens = set(re.findall(r"\w+", cleaned.lower()))
            for past in past_bodies:
                past_norm = past.strip().lower()
                if past_norm == cleaned.lower():
                    cleaned = f"Following up on our earlier note: {cleaned}"
                    repairs.append("Adjusted verbatim repeated message body")
                    break
                past_tokens = set(re.findall(r"\w+", past_norm))
                if cleaned_tokens and past_tokens:
                    jaccard = len(cleaned_tokens & past_tokens) / len(cleaned_tokens | past_tokens)
                    if jaccard > 0.92:
                        cleaned = f"Quick follow-up — {cleaned}"
                        repairs.append("Adjusted near-duplicate repeated message body")
                        break

        return True, cleaned, repairs

    @staticmethod
    def verify_llm_grounding(
        baseline_draft: str,
        llm_candidate: str,
        evidence: EvidenceCard,
    ) -> Tuple[bool, str]:
        """
        Verifies that an LLM-rewritten message did not hallucinate unsupported numbers,
        URLs, or drop key provenance names/sources present in the baseline draft.
        Returns (is_safe, reason).
        """
        if not llm_candidate or len(llm_candidate.strip()) < 20:
            return False, "LLM output too short"
        if URL_PATTERN.search(llm_candidate):
            return False, "LLM introduced prohibited URL"

        allowed_nums = evidence.get_allowed_numbers() | _extract_numbers(baseline_draft) | _COMMON_CONV_NUMBERS
        candidate_nums = _extract_numbers(llm_candidate)
        novel_nums = candidate_nums - allowed_nums
        if novel_nums:
            return False, f"LLM invented ungrounded numbers: {sorted(novel_nums)}"

        # Check key persona name preservation if in baseline
        for required_name in (evidence.customer_name, evidence.owner_name):
            if required_name:
                first_tok = required_name.split("(")[0].strip().split()[0]
                if len(first_tok) >= 3 and first_tok.lower() in baseline_draft.lower():
                    if first_tok.lower() not in llm_candidate.lower():
                        return False, f"LLM dropped key name '{first_tok}'"

        return True, "ok"
