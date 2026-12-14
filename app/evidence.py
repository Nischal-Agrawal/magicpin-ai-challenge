"""Evidence Ledger and Normalization for Vera EWSA."""

from dataclasses import dataclass, field
from datetime import datetime
from typing import Any, Dict, List, Optional


def _parse_iso_date(date_str: Optional[str]) -> Optional[datetime]:
    if not date_str:
        return None
    clean = str(date_str).strip()
    try:
        if len(clean) >= 10:
            return datetime.strptime(clean[:10], "%Y-%m-%d")
    except ValueError:
        return None
    return None


@dataclass
class EvidenceItem:
    layer: str  # "category" | "merchant" | "trigger" | "customer"
    key: str
    value: Any
    display: str


@dataclass
class EvidenceCard:
    category_slug: str
    merchant_id: str
    trigger_id: str
    customer_id: Optional[str] = None

    # Merchant Facts
    merchant_name: str = ""
    owner_name: str = ""
    city: str = ""
    locality: str = ""
    verified: bool = True
    established_year: Optional[int] = None
    languages: List[str] = field(default_factory=list)
    subscription_plan: str = "Pro"
    subscription_status: str = "active"
    subscription_days_remaining: int = 0
    subscription_days_since_expiry: Optional[int] = None
    views_30d: Optional[int] = None
    calls_30d: Optional[int] = None
    directions_30d: Optional[int] = None
    leads_30d: Optional[int] = None
    ctr_30d: Optional[float] = None
    delta_views_pct: Optional[float] = None
    delta_calls_pct: Optional[float] = None
    delta_ctr_pct: Optional[float] = None
    active_offers: List[Dict[str, Any]] = field(default_factory=list)
    expired_offers: List[Dict[str, Any]] = field(default_factory=list)
    merchant_signals: List[str] = field(default_factory=list)
    merchant_services: List[str] = field(default_factory=list)
    review_themes: List[Dict[str, Any]] = field(default_factory=list)
    conversation_history: List[Dict[str, Any]] = field(default_factory=list)
    total_unique_customers: Optional[int] = None
    lapsed_customers: Optional[int] = None
    retention_pct: Optional[float] = None

    # Category Facts
    category_display_name: str = ""
    voice_tone: str = ""
    voice_register: str = ""
    code_mix: str = ""
    vocab_allowed: List[str] = field(default_factory=list)
    vocab_taboo: List[str] = field(default_factory=list)
    salutation_examples: List[str] = field(default_factory=list)
    tone_examples: List[str] = field(default_factory=list)
    offer_catalog: List[Dict[str, Any]] = field(default_factory=list)
    peer_avg_ctr: Optional[float] = None
    peer_avg_rating: Optional[float] = None
    peer_avg_reviews: Optional[int] = None
    peer_avg_views_30d: Optional[int] = None
    peer_avg_calls_30d: Optional[int] = None
    peer_avg_directions_30d: Optional[int] = None
    digest_items: List[Dict[str, Any]] = field(default_factory=list)
    patient_content_library: List[Dict[str, Any]] = field(default_factory=list)
    seasonal_beats: List[Dict[str, Any]] = field(default_factory=list)
    trend_signals: List[Dict[str, Any]] = field(default_factory=list)
    regulatory_authorities: List[str] = field(default_factory=list)
    professional_journals: List[str] = field(default_factory=list)

    # Trigger Facts
    trigger_kind: str = ""
    trigger_source: str = ""
    trigger_scope: str = "merchant"
    trigger_urgency: int = 1
    trigger_payload: Dict[str, Any] = field(default_factory=dict)
    is_placeholder_trigger: bool = False
    suppression_key: str = ""
    expires_at: Optional[str] = None

    # Extended Merchant Aggregate Facts
    high_risk_adult_count: Optional[int] = None
    chronic_rx_count: Optional[int] = None
    total_active_members: Optional[int] = None
    monthly_churn_pct: Optional[float] = None
    repeat_customer_pct: Optional[float] = None
    delivery_orders_30d: Optional[int] = None
    dine_in_orders_30d: Optional[int] = None
    matched_digest_item: Optional[Dict[str, Any]] = None
    review_count: Optional[int] = None

    # Customer Facts (when scope == "customer")
    customer_name: Optional[str] = None
    customer_language_pref: Optional[str] = None
    customer_age_band: Optional[str] = None
    customer_senior_citizen: bool = False
    customer_state: Optional[str] = None
    customer_first_visit: Optional[str] = None
    customer_last_visit: Optional[str] = None
    customer_visits_total: Optional[int] = None
    customer_lifetime_value: Optional[int] = None
    customer_services: List[str] = field(default_factory=list)
    customer_favourite_dish: Optional[str] = None
    customer_chronic_conditions: List[str] = field(default_factory=list)
    customer_preferred_slots: Optional[str] = None
    customer_preferred_stylist: Optional[str] = None
    customer_training_focus: Optional[str] = None
    customer_health_focus: Optional[str] = None
    customer_channel: Optional[str] = None
    customer_delivery_address: Optional[str] = None
    customer_wedding_date: Optional[str] = None
    customer_family_size: Optional[int] = None
    customer_office_nearby: Optional[bool] = None
    customer_reminder_opt_in: bool = True
    customer_consent_scope: List[str] = field(default_factory=list)
    customer_consent_valid: bool = True

    # Provenance-derived comparative metrics
    views_vs_peer_pct: Optional[float] = None
    calls_vs_peer_pct: Optional[float] = None
    ctr_vs_peer_pp: Optional[float] = None
    days_since_last_visit_calc: Optional[int] = None
    days_to_wedding_calc: Optional[int] = None

    # Atomic items list
    items: List[EvidenceItem] = field(default_factory=list)

    def pick_best_active_offer(self) -> Optional[Dict[str, Any]]:
        """Selects the most relevant active merchant offer for the current trigger/customer."""
        if not self.active_offers:
            return None
        kind = self.trigger_kind.lower()
        for off in self.active_offers:
            title = (off.get("title") or "").lower()
            aud = (off.get("audience") or "").lower()
            if self.customer_senior_citizen and ("senior" in title or aud == "senior"):
                return off
            if ("ipl" in kind or "delivery" in kind) and ("delivery" in title or "bogo" in title or "pizza" in title):
                return off
            if ("bridal" in kind or "wedding" in kind) and "bridal" in title:
                return off
            if ("refill" in kind or "chronic" in kind) and ("delivery" in title or "refill" in title):
                return off
            if "thali" in str(self.trigger_payload).lower() and "thali" in title:
                return off
        return self.active_offers[0]

    def pick_suggested_catalog_offer(self) -> Optional[Dict[str, Any]]:
        """Selects a benchmark category offer when merchant has no active offers (for suggestion only)."""
        if not self.offer_catalog:
            return None
        kind = self.trigger_kind.lower()
        for off in self.offer_catalog:
            title = (off.get("title") or "").lower()
            aud = (off.get("audience") or "").lower()
            if self.customer_senior_citizen and ("senior" in title or aud == "senior"):
                return off
            if ("bridal" in kind or "wedding" in kind) and "bridal" in title:
                return off
            if ("refill" in kind or "chronic" in kind) and ("delivery" in title or "refill" in title):
                return off
            if ("winback" in kind or "lapsed" in kind) and aud == "repeat_user":
                return off
        return self.offer_catalog[0]

    def get_allowed_numbers(self) -> set[str]:
        """Extracts all verified numeric tokens present in the contexts for hallucination checks."""
        nums: set[str] = set()

        def _collect(obj: Any) -> None:
            if obj is None or isinstance(obj, bool):
                return
            if isinstance(obj, (int, float)):
                nums.add(str(int(obj)) if float(obj).is_integer() else str(obj))
                nums.add(f"{int(round(float(obj) * 100))}")
                nums.add(f"{abs(int(round(float(obj) * 100)))}")
                if abs(float(obj)) >= 1000:
                    nums.add(f"{int(round(float(obj))):,}")
            elif isinstance(obj, str):
                import re
                for m in re.findall(r"\d+(?:,\d+)*(?:\.\d+)?", obj):
                    nums.add(m)
                    nums.add(m.replace(",", ""))
            elif isinstance(obj, dict):
                for v in obj.values():
                    _collect(v)
            elif isinstance(obj, (list, tuple)):
                for v in obj:
                    _collect(v)

        for field_val in (
            self.views_30d,
            self.calls_30d,
            self.directions_30d,
            self.leads_30d,
            self.ctr_30d,
            self.delta_views_pct,
            self.delta_calls_pct,
            self.subscription_days_remaining,
            self.subscription_days_since_expiry,
            self.total_unique_customers,
            self.lapsed_customers,
            self.retention_pct,
            self.high_risk_adult_count,
            self.chronic_rx_count,
            self.total_active_members,
            self.peer_avg_ctr,
            self.peer_avg_rating,
            self.peer_avg_reviews,
            self.peer_avg_views_30d,
            self.peer_avg_calls_30d,
            self.active_offers,
            self.offer_catalog,
            self.trigger_payload,
            self.matched_digest_item,
            self.trend_signals,
            self.review_themes,
            self.customer_visits_total,
            self.customer_lifetime_value,
            self.customer_last_visit,
            self.days_since_last_visit_calc,
            self.days_to_wedding_calc,
        ):
            _collect(field_val)
        return nums

    def to_compact_dict(self) -> Dict[str, Any]:
        """Compact summary designed for bounded LLM context without noise."""
        d: Dict[str, Any] = {
            "merchant": {
                "name": self.merchant_name,
                "owner_first_name": self.owner_name or self.merchant_name,
                "location": f"{self.locality}, {self.city}" if self.locality else self.city,
                "verified": self.verified,
                "languages": self.languages,
                "plan": self.subscription_plan,
                "subscription_status": self.subscription_status,
                "days_remaining": self.subscription_days_remaining,
                "days_since_expiry": self.subscription_days_since_expiry,
                "performance": {
                    "views_30d": self.views_30d,
                    "calls_30d": self.calls_30d,
                    "directions_30d": self.directions_30d,
                    "ctr": f"{self.ctr_30d * 100:.1f}%" if self.ctr_30d is not None else None,
                    "delta_7d": {
                        "views_pct": f"{self.delta_views_pct * 100:+.0f}%" if self.delta_views_pct is not None else None,
                        "calls_pct": f"{self.delta_calls_pct * 100:+.0f}%" if self.delta_calls_pct is not None else None,
                    },
                    "views_vs_peer_pct": f"{self.views_vs_peer_pct:+.0f}%" if self.views_vs_peer_pct is not None else None,
                    "calls_vs_peer_pct": f"{self.calls_vs_peer_pct:+.0f}%" if self.calls_vs_peer_pct is not None else None,
                },
                "active_offers": [o.get("title") for o in self.active_offers if o.get("title")],
                "signals": self.merchant_signals,
                "review_themes": self.review_themes[:3],
                "customer_stats": {
                    "total_unique": self.total_unique_customers,
                    "lapsed": self.lapsed_customers,
                    "retention": f"{self.retention_pct * 100:.0f}%" if self.retention_pct is not None else None,
                    "high_risk_adults": self.high_risk_adult_count,
                    "chronic_rx_count": self.chronic_rx_count,
                    "active_members": self.total_active_members,
                },
            },
            "category": {
                "slug": self.category_slug,
                "display_name": self.category_display_name,
                "tone": self.voice_tone,
                "register": self.voice_register,
                "vocab_allowed": self.vocab_allowed[:8],
                "vocab_taboo": self.vocab_taboo,
                "peer_median_ctr": f"{self.peer_avg_ctr * 100:.1f}%" if self.peer_avg_ctr is not None else None,
                "peer_avg_views_30d": self.peer_avg_views_30d,
                "peer_avg_calls_30d": self.peer_avg_calls_30d,
                "matched_digest": self.matched_digest_item or (self.digest_items[0] if self.digest_items else None),
                "top_trend": self.trend_signals[0] if self.trend_signals else None,
                "suggested_catalog_offer": (self.pick_suggested_catalog_offer() or {}).get("title"),
            },
            "trigger": {
                "id": self.trigger_id,
                "kind": self.trigger_kind,
                "urgency": self.trigger_urgency,
                "payload": self.trigger_payload,
            },
        }
        if self.customer_id:
            d["customer"] = {
                "id": self.customer_id,
                "name": self.customer_name,
                "language_pref": self.customer_language_pref,
                "senior_citizen": self.customer_senior_citizen,
                "channel": self.customer_channel,
                "state": self.customer_state,
                "last_visit": self.customer_last_visit,
                "visits_total": self.customer_visits_total,
                "preferred_slots": self.customer_preferred_slots,
                "preferred_stylist": self.customer_preferred_stylist,
                "favourite_dish": self.customer_favourite_dish,
                "training_focus": self.customer_training_focus,
                "services": self.customer_services[-4:],
                "consent_scope": self.customer_consent_scope,
            }
        return d


def extract_evidence(
    category: Optional[Dict[str, Any]],
    merchant: Optional[Dict[str, Any]],
    trigger: Optional[Dict[str, Any]],
    customer: Optional[Dict[str, Any]] = None,
    now_iso: Optional[str] = None,
) -> EvidenceCard:
    """Normalize 4 raw contexts into an EvidenceCard with verified atomic items."""
    cat = category or {}
    merch = merchant or {}
    trg = trigger or {}
    cust = customer or {}

    c_slug = cat.get("slug") or merch.get("category_slug") or "general"
    m_id = merch.get("merchant_id") or trg.get("merchant_id") or "unknown_merchant"
    t_id = trg.get("id") or "unknown_trigger"
    cust_id = cust.get("customer_id") or trg.get("customer_id")

    card = EvidenceCard(category_slug=c_slug, merchant_id=m_id, trigger_id=t_id, customer_id=cust_id)
    items: List[EvidenceItem] = []

    # Merchant extraction
    ident = merch.get("identity") or {}
    card.merchant_name = ident.get("name", "")
    card.owner_name = ident.get("owner_first_name", "")
    card.city = ident.get("city", "")
    card.locality = ident.get("locality", "")
    card.verified = ident.get("verified", True)
    card.established_year = ident.get("established_year")
    card.languages = ident.get("languages", ["en"])
    if card.merchant_name:
        items.append(EvidenceItem("merchant", "identity.name", card.merchant_name, f"Merchant: {card.merchant_name}"))
    if card.owner_name:
        items.append(EvidenceItem("merchant", "identity.owner_first_name", card.owner_name, f"Owner: {card.owner_name}"))

    sub = merch.get("subscription") or {}
    card.subscription_plan = sub.get("plan", "Pro")
    card.subscription_status = sub.get("status", "active")
    card.subscription_days_remaining = sub.get("days_remaining") or 0
    card.subscription_days_since_expiry = sub.get("days_since_expiry")

    perf = merch.get("performance") or {}
    card.views_30d = perf.get("views")
    card.calls_30d = perf.get("calls")
    card.directions_30d = perf.get("directions")
    card.leads_30d = perf.get("leads")
    card.ctr_30d = perf.get("ctr")
    d7 = perf.get("delta_7d") or {}
    card.delta_views_pct = d7.get("views_pct")
    card.delta_calls_pct = d7.get("calls_pct")
    card.delta_ctr_pct = d7.get("ctr_pct")
    card.review_count = perf.get("reviews") or perf.get("review_count")
    if card.views_30d is not None:
        items.append(EvidenceItem("merchant", "performance.views", card.views_30d, f"Views (30d): {card.views_30d:,}"))
    if card.calls_30d is not None:
        items.append(EvidenceItem("merchant", "performance.calls", card.calls_30d, f"Calls (30d): {card.calls_30d}"))
    if card.ctr_30d is not None:
        items.append(EvidenceItem("merchant", "performance.ctr", card.ctr_30d, f"CTR: {card.ctr_30d * 100:.1f}%"))

    # Offers (active vs expired)
    raw_offers = merch.get("offers") or []
    for off in raw_offers:
        if isinstance(off, dict):
            if off.get("status") in ("active", None):
                card.active_offers.append(off)
                items.append(EvidenceItem("merchant", f"offer.{off.get('id', '')}", off.get("title"), f"Active Offer: {off.get('title')}"))
            elif off.get("status") == "expired":
                card.expired_offers.append(off)

    # Signals, services, review themes, conversation history
    card.merchant_signals = merch.get("signals") or []
    for sig in card.merchant_signals:
        items.append(EvidenceItem("merchant", f"signal.{sig}", sig, f"Signal: {sig}"))

    card.merchant_services = merch.get("services") or []
    card.review_themes = merch.get("review_themes") or []
    card.conversation_history = merch.get("conversation_history") or []

    # Customer aggregates
    c_agg = merch.get("customer_aggregate") or {}
    card.total_unique_customers = c_agg.get("total_unique_ytd")
    card.lapsed_customers = c_agg.get("lapsed_180d_plus") or c_agg.get("lapsed_90d_plus")
    card.retention_pct = c_agg.get("retention_6mo_pct") or c_agg.get("retention_3mo_pct")
    card.high_risk_adult_count = c_agg.get("high_risk_adult_count")
    card.chronic_rx_count = c_agg.get("chronic_rx_count")
    card.total_active_members = c_agg.get("total_active_members")
    card.monthly_churn_pct = c_agg.get("monthly_churn_pct")
    card.repeat_customer_pct = c_agg.get("repeat_customer_pct")
    card.delivery_orders_30d = c_agg.get("delivery_orders_30d")
    card.dine_in_orders_30d = c_agg.get("dine_in_orders_30d")

    # Category extraction
    card.category_display_name = cat.get("display_name", "")
    voice = cat.get("voice") or {}
    card.voice_tone = voice.get("tone", "professional")
    card.voice_register = voice.get("register", "")
    card.code_mix = voice.get("code_mix", "")
    card.vocab_allowed = voice.get("vocab_allowed") or []
    card.vocab_taboo = voice.get("vocab_taboo") or voice.get("taboos") or []
    card.salutation_examples = voice.get("salutation_examples") or []
    card.tone_examples = voice.get("tone_examples") or []
    card.offer_catalog = cat.get("offer_catalog") or []

    p_stats = cat.get("peer_stats") or {}
    card.peer_avg_ctr = p_stats.get("avg_ctr")
    card.peer_avg_rating = p_stats.get("avg_rating")
    card.peer_avg_reviews = p_stats.get("avg_review_count") or p_stats.get("avg_reviews")
    card.peer_avg_views_30d = p_stats.get("avg_views_30d")
    card.peer_avg_calls_30d = p_stats.get("avg_calls_30d")
    card.peer_avg_directions_30d = p_stats.get("avg_directions_30d")
    if card.peer_avg_ctr is not None:
        items.append(EvidenceItem("category", "peer_stats.avg_ctr", card.peer_avg_ctr, f"Peer Avg CTR: {card.peer_avg_ctr * 100:.1f}%"))

    card.digest_items = cat.get("digest") or []
    card.patient_content_library = cat.get("patient_content_library") or []
    card.seasonal_beats = cat.get("seasonal_beats") or []
    card.trend_signals = cat.get("trend_signals") or []
    card.regulatory_authorities = cat.get("regulatory_authorities") or []
    card.professional_journals = cat.get("professional_journals") or []

    # Derived comparative metrics (100% provenance-grounded)
    if card.views_30d is not None and card.peer_avg_views_30d:
        card.views_vs_peer_pct = round(((card.views_30d - card.peer_avg_views_30d) / card.peer_avg_views_30d) * 100, 1)
    if card.calls_30d is not None and card.peer_avg_calls_30d:
        card.calls_vs_peer_pct = round(((card.calls_30d - card.peer_avg_calls_30d) / card.peer_avg_calls_30d) * 100, 1)
    if card.ctr_30d is not None and card.peer_avg_ctr is not None:
        card.ctr_vs_peer_pp = round((card.ctr_30d - card.peer_avg_ctr) * 100, 2)

    # Trigger extraction
    card.trigger_kind = trg.get("kind", "")
    card.trigger_source = trg.get("source", "internal")
    card.trigger_scope = trg.get("scope", "merchant")
    card.trigger_urgency = trg.get("urgency", 1)
    card.trigger_payload = trg.get("payload") or {}
    card.is_placeholder_trigger = bool(card.trigger_payload.get("placeholder"))
    card.suppression_key = trg.get("suppression_key") or f"{card.trigger_kind}:{card.merchant_id}"
    card.expires_at = trg.get("expires_at")
    items.append(EvidenceItem("trigger", "kind", card.trigger_kind, f"Trigger Kind: {card.trigger_kind}"))

    # Match exact digest item from category if specified in trigger payload, or best kind match
    top_item_id = (
        card.trigger_payload.get("top_item_id")
        or card.trigger_payload.get("digest_item_id")
        or card.trigger_payload.get("alert_id")
        or card.trigger_payload.get("item_id")
    )
    for d in card.digest_items:
        if top_item_id and d.get("id") == top_item_id:
            card.matched_digest_item = d
            break

    if not card.matched_digest_item and card.digest_items:
        tk = card.trigger_kind.lower()
        kind_priority = []
        if "research" in tk or "digest" in tk:
            kind_priority = ["research", "trend", "tech"]
        elif "compliance" in tk or "regulation" in tk or "dci" in tk:
            kind_priority = ["compliance", "alert"]
        elif "cde" in tk or "webinar" in tk:
            kind_priority = ["cde", "tech"]
        elif "supply" in tk:
            kind_priority = ["alert", "supply"]
        elif "ipl" in tk or "seasonal" in tk:
            kind_priority = ["seasonal", "trend"]
        elif "competitor" in tk:
            kind_priority = ["compete", "trend"]

        for target_dk in kind_priority:
            for d in card.digest_items:
                if (d.get("kind") or "").lower() == target_dk:
                    card.matched_digest_item = d
                    break
            if card.matched_digest_item:
                break

        if not card.matched_digest_item and any(k in tk for k in ("research", "digest", "compliance", "cde", "supply")):
            card.matched_digest_item = card.digest_items[0]

    # Customer extraction
    if cust:
        c_ident = cust.get("identity") or {}
        card.customer_name = c_ident.get("name")
        card.customer_language_pref = c_ident.get("language_pref") or c_ident.get("preferred_language") or "en"
        card.customer_age_band = c_ident.get("age_band")
        card.customer_senior_citizen = bool(c_ident.get("senior_citizen"))
        card.customer_state = cust.get("state")

        c_rel = cust.get("relationship") or {}
        card.customer_first_visit = c_rel.get("first_visit")
        card.customer_last_visit = c_rel.get("last_visit")
        card.customer_visits_total = c_rel.get("visits_total")
        card.customer_lifetime_value = c_rel.get("lifetime_value")
        card.customer_services = c_rel.get("services_received") or []
        card.customer_favourite_dish = c_rel.get("favourite_dish")
        card.customer_chronic_conditions = c_rel.get("chronic_conditions") or []

        c_pref = cust.get("preferences") or {}
        card.customer_preferred_slots = c_pref.get("preferred_slots")
        card.customer_preferred_stylist = c_pref.get("preferred_stylist")
        card.customer_training_focus = c_pref.get("training_focus")
        card.customer_health_focus = c_pref.get("health_focus")
        card.customer_channel = c_pref.get("channel")
        card.customer_delivery_address = c_pref.get("delivery_address")
        card.customer_wedding_date = c_pref.get("wedding_date") or card.trigger_payload.get("wedding_date")
        card.customer_family_size = c_pref.get("family_size")
        card.customer_office_nearby = c_pref.get("office_nearby")
        card.customer_reminder_opt_in = c_pref.get("reminder_opt_in", True)

        c_cons = cust.get("consent") or {}
        card.customer_consent_scope = c_cons.get("scope") or []
        card.customer_consent_valid = bool(c_cons.get("opted_in_at")) and (card.customer_reminder_opt_in is not False)
        if card.customer_name:
            items.append(EvidenceItem("customer", "identity.name", card.customer_name, f"Customer: {card.customer_name}"))

        # Derived date calculations (anchor to 2026-04-26 if now_iso not provided)
        ref_dt = _parse_iso_date(now_iso) or datetime(2026, 4, 26)
        lv_dt = _parse_iso_date(card.customer_last_visit)
        if lv_dt and ref_dt >= lv_dt:
            card.days_since_last_visit_calc = (ref_dt - lv_dt).days
        wed_dt = _parse_iso_date(card.customer_wedding_date)
        if wed_dt and wed_dt >= ref_dt:
            card.days_to_wedding_calc = (wed_dt - ref_dt).days

    card.items = items
    return card
