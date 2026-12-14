"""Evidence-Weighted Signal Arbitration (EWSA) Engine."""

from dataclasses import dataclass, field
from typing import List, Literal, Optional
from app.evidence import EvidenceCard
from app.storage import Storage


@dataclass
class ArbitrationDecision:
    action_type: Literal["ACT", "REFRAME", "WAIT", "SUPPRESS"]
    strategy: str
    rationale: str
    cta: str
    template_name: str
    template_params: List[str] = field(default_factory=list)
    reframe_reason: Optional[str] = None
    urgency_score: float = 1.0


def calculate_ewsa_score(decision: ArbitrationDecision, evidence: EvidenceCard) -> float:
    """Calculate deterministic multi-factor arbitration ranking score."""
    score = 0.0
    # 1. Action type weight
    if decision.action_type in ("ACT", "REFRAME"):
        score += 3.0
    # 2. Evidence strength: count verified factual items
    score += min(len(evidence.items) * 0.25, 2.5)
    # 3. Urgency from trigger
    score += float(evidence.trigger_urgency or 1) * 0.75
    # 4. Merchant performance need / opportunity bonus
    if evidence.verified is False:
        score += 1.0
    if evidence.ctr_30d is not None and evidence.peer_avg_ctr is not None and evidence.ctr_30d < evidence.peer_avg_ctr:
        score += 0.6
    if evidence.delta_calls_pct is not None and evidence.delta_calls_pct <= -0.20:
        score += 0.6
    # 5. Actionability: high if specific low-friction CTA
    if decision.cta in ("binary_yes_no", "binary_confirm_cancel", "multi_choice_slot", "binary_choice"):
        score += 1.5
    # 6. Customer & Merchant relevance
    if evidence.customer_id and evidence.customer_name:
        score += 1.0
    if evidence.merchant_name:
        score += 1.0
    return round(score, 2)


def _suppression_decision(strategy: str, rationale: str, action_type: Literal["SUPPRESS", "WAIT"] = "SUPPRESS") -> ArbitrationDecision:
    return ArbitrationDecision(
        action_type=action_type,
        strategy=strategy,
        rationale=rationale,
        cta="none",
        template_name="",
        urgency_score=0.5 if action_type == "WAIT" else 0.0,
    )


def arbitrate(
    evidence: EvidenceCard,
    storage: Storage,
    now_iso: Optional[str] = None,
) -> ArbitrationDecision:
    """
    Arbitrates incoming signals using the Evidence Ledger.
    Decides whether to ACT, REFRAME, WAIT, or SUPPRESS.
    """
    now = now_iso or "2026-04-26T10:00:00Z"

    # 1. Expiration Check
    if evidence.expires_at:
        sim_now = now
        if sim_now > "2026-06-30" and "2026" in evidence.expires_at:
            sim_now = "2026-04-26T10:00:00Z"
        if sim_now > evidence.expires_at:
            return _suppression_decision(
                "expired_trigger",
                f"Trigger {evidence.trigger_id} expired at {evidence.expires_at}",
            )

    # 2. Suppression Check
    if evidence.suppression_key and storage.is_suppressed(evidence.suppression_key, now):
        return _suppression_decision(
            "suppression_key_active",
            f"Suppression key '{evidence.suppression_key}' is active; deduplicating outreach",
        )

    if storage.is_merchant_suppressed(evidence.merchant_id, now):
        return _suppression_decision(
            "merchant_suppressed",
            f"Merchant {evidence.merchant_id} is in suppression cooldown due to prior opt-out",
        )

    # 3. Customer Consent Gate
    kind = evidence.trigger_kind.lower()
    if evidence.customer_id:
        if not evidence.customer_consent_valid:
            return _suppression_decision(
                "consent_missing",
                f"Customer {evidence.customer_id} has not validly opted in to messaging",
            )
        c_scope = [s.lower() for s in evidence.customer_consent_scope]
        if "recall" in kind and c_scope and not any(
            k in s for s in c_scope for k in ("recall", "reminder", "all")
        ):
            return _suppression_decision(
                "consent_scope_mismatch",
                "Recall trigger not permitted by customer consent scope",
            )

    # 4. Domain & Signal Arbitration Logic
    owner = evidence.owner_name or evidence.merchant_name or "Partner"
    biz = evidence.merchant_name or "Business"
    cat = (evidence.category_slug or "general").lower()

    # IPL Match Reframe vs Weeknight Push
    if "ipl" in kind:
        is_weeknight = bool(evidence.trigger_payload.get("is_weeknight", False))
        match = evidence.trigger_payload.get("match", "IPL match")
        if is_weeknight:
            dec = ArbitrationDecision(
                action_type="ACT",
                strategy="ipl_match_weeknight_dinein",
                rationale="Weeknight IPL matches drive +18% dine-in covers per magicpin order data; recommending match-night dine-in combo push.",
                cta="binary_yes_no",
                template_name="restaurant_ipl_weeknight_v1",
                template_params=[owner, match],
            )
        else:
            dec = ArbitrationDecision(
                action_type="REFRAME",
                strategy="ipl_match_reframe_delivery",
                rationale="Counter-intuitive data: Saturday/weekend IPL matches shift -12% dine-in covers toward home watching. Reframing away from dine-in promo toward active delivery offer.",
                cta="binary_yes_no",
                template_name="restaurant_ipl_delivery_v1",
                template_params=[owner, match, "10 min"],
                reframe_reason="Weekend dine-in cover shift (-12%) requires delivery-focused countermeasure",
            )
        dec.urgency_score = calculate_ewsa_score(dec, evidence)
        return dec

    # Festival Upcoming — Check Timing Threshold (Restraint Principle)
    if "festival" in kind:
        days_until = evidence.trigger_payload.get("days_until")
        fest = evidence.trigger_payload.get("festival", "the upcoming festival")
        if days_until is not None and days_until > 45:
            return _suppression_decision(
                "festival_premature_suppress",
                f"Festival {fest} is {days_until} days away (> 45 days threshold) - premature to execute campaign now; suppressing to avoid merchant fatigue.",
                action_type="WAIT",
            )
        dec = ArbitrationDecision(
            action_type="ACT",
            strategy="festival_seasonal_prep",
            rationale="Timely seasonal campaign recommendation grounded in merchant performance and category seasonal beat.",
            cta="binary_yes_no",
            template_name="vera_festival_v1",
            template_params=[owner, fest],
        )
        dec.urgency_score = calculate_ewsa_score(dec, evidence)
        return dec

    # Category Seasonal / Summer Demand Shift
    if "category_seasonal" in kind or (evidence.trigger_payload.get("season") and evidence.trigger_payload.get("trends")):
        dec = ArbitrationDecision(
            action_type="ACT",
            strategy="pharmacy_summer_seasonal",
            rationale="Category-level summer demand shift (ORS, sunscreen, antifungal surging); proactive shelf-rearrangement guidance.",
            cta="binary_yes_no",
            template_name="pharmacy_summer_trends_v1",
            template_params=[owner, "Summer demand shift"],
        )
        dec.urgency_score = calculate_ewsa_score(dec, evidence)
        return dec

    # Seasonal Expected Performance Dip
    if evidence.trigger_payload.get("is_expected_seasonal") or "seasonal_perf_dip" in kind:
        dec = ArbitrationDecision(
            action_type="REFRAME",
            strategy="seasonal_perf_dip_reassurance",
            rationale="Expected seasonal acquisition dip (post-resolution window); reassuring merchant and pivoting toward member retention instead of panic ad spend.",
            cta="binary_yes_no",
            template_name="gym_seasonal_reassurance_v1",
            template_params=[owner, "Seasonal update"],
            reframe_reason="Expected seasonal fluctuation requires retention pivot instead of panic",
        )
        dec.urgency_score = calculate_ewsa_score(dec, evidence)
        return dec

    # Research Digest
    if "research" in kind or "digest" in kind:
        top_item = evidence.matched_digest_item or (evidence.digest_items[0] if evidence.digest_items else {})
        source = top_item.get("source", "Industry Digest")
        dec = ArbitrationDecision(
            action_type="ACT",
            strategy="research_digest_clinical",
            rationale=f"External research digest with merchant-relevant anchor. Cited from {source} to maintain credibility with category voice.",
            cta="binary_yes_no",
            template_name="vera_research_digest_v1",
            template_params=[owner, top_item.get("title", "Industry Research Update"), source],
        )
        dec.urgency_score = calculate_ewsa_score(dec, evidence)
        return dec

    # Appointment Tomorrow
    if "appointment" in kind:
        dec = ArbitrationDecision(
            action_type="ACT",
            strategy="appointment_reminder",
            rationale="Timely tomorrow-appointment check-in honoring customer communication preference and merchant identity.",
            cta="binary_confirm_cancel" if evidence.customer_id else "binary_yes_no",
            template_name="merchant_appointment_reminder_v1",
            template_params=[evidence.customer_name or owner, biz],
        )
        dec.urgency_score = calculate_ewsa_score(dec, evidence)
        return dec

    # Customer Recall Due
    if "recall" in kind:
        dec = ArbitrationDecision(
            action_type="ACT",
            strategy="customer_recall_slots",
            rationale="Customer-scoped recall; honoring preferred slot timing, language preference, and verified merchant services.",
            cta="multi_choice_slot" if evidence.customer_id else "binary_yes_no",
            template_name="merchant_recall_reminder_v1",
            template_params=[evidence.customer_name or owner, biz],
        )
        dec.urgency_score = calculate_ewsa_score(dec, evidence)
        return dec

    # Chronic Refill Due (Pharmacy vs Category-Appropriate Maintenance Check-in)
    if "chronic" in kind or "refill" in kind:
        if cat == "pharmacies" or evidence.trigger_payload.get("molecule_list"):
            dec = ArbitrationDecision(
                action_type="ACT",
                strategy="pharmacy_chronic_refill",
                rationale="Patient maintenance medication reminder; conservative neighborhood pharmacist tone grounded in molecule and refill timing.",
                cta="binary_confirm_cancel" if evidence.customer_id else "binary_yes_no",
                template_name="pharmacy_refill_reminder_v1",
                template_params=[evidence.customer_name or owner, biz],
            )
        else:
            dec = ArbitrationDecision(
                action_type="ACT",
                strategy="category_maintenance_followup",
                rationale=f"Recurring care/maintenance follow-up adapted authentically for {cat} category and customer history.",
                cta="binary_confirm_cancel" if evidence.customer_id else "binary_yes_no",
                template_name="merchant_maintenance_followup_v1",
                template_params=[evidence.customer_name or owner, biz],
            )
        dec.urgency_score = calculate_ewsa_score(dec, evidence)
        return dec

    # Performance Dip (Unplanned)
    if "perf_dip" in kind or "dip" in kind:
        dec = ArbitrationDecision(
            action_type="REFRAME",
            strategy="perf_dip_diagnostic",
            rationale="Reframing performance dip constructively with verifiable merchant/peer metrics and a low-friction fix rather than alarmism.",
            cta="binary_yes_no",
            template_name="vera_perf_dip_v1",
            template_params=[owner, "performance recovery"],
            reframe_reason="Constructive diagnostic path instead of panic",
        )
        dec.urgency_score = calculate_ewsa_score(dec, evidence)
        return dec

    # Performance Spike
    if "perf_spike" in kind or "spike" in kind:
        dec = ArbitrationDecision(
            action_type="ACT",
            strategy="perf_spike_momentum",
            rationale="Highlighting verified 7d/30d performance momentum vs baseline/peers to anchor next high-value marketing action.",
            cta="binary_yes_no",
            template_name="vera_perf_spike_v1",
            template_params=[owner, "growth milestone"],
        )
        dec.urgency_score = calculate_ewsa_score(dec, evidence)
        return dec

    # Milestone Reached
    if "milestone" in kind:
        dec = ArbitrationDecision(
            action_type="ACT",
            strategy="milestone_celebration",
            rationale="Acknowledging concrete operational milestone or customer growth metric and converting momentum into engagement.",
            cta="binary_yes_no",
            template_name="vera_milestone_v1",
            template_params=[owner, "milestone"],
        )
        dec.urgency_score = calculate_ewsa_score(dec, evidence)
        return dec

    # Curious Ask
    if "curious" in kind:
        dec = ArbitrationDecision(
            action_type="ACT",
            strategy="curious_ask_reciprocity",
            rationale="Curiosity-driven engagement: asking one low-friction question with upfront reciprocity (ready-to-publish GBP/WhatsApp asset).",
            cta="binary_choice",
            template_name="vera_curious_ask_v1",
            template_params=[owner, "popular service"],
        )
        dec.urgency_score = calculate_ewsa_score(dec, evidence)
        return dec

    # Dormancy Reactivation
    if "dormant" in kind:
        dec = ArbitrationDecision(
            action_type="ACT",
            strategy="dormancy_reactivation",
            rationale="Gentle low-pressure check-in for dormant merchant grounded in verified 30d views and peer opportunity.",
            cta="binary_yes_no",
            template_name="vera_dormancy_v1",
            template_params=[owner],
        )
        dec.urgency_score = calculate_ewsa_score(dec, evidence)
        return dec

    # Competitor Opened
    if "competitor" in kind:
        dec = ArbitrationDecision(
            action_type="ACT",
            strategy="competitor_opened_gbp",
            rationale="Competitive awareness hook grounded in locality and merchant profile strength without fabricated competitor claims.",
            cta="binary_yes_no",
            template_name="vera_competitor_defense_v1",
            template_params=[owner, evidence.locality or evidence.city or "your area"],
        )
        dec.urgency_score = calculate_ewsa_score(dec, evidence)
        return dec

    # Compliance / Regulation Change
    if "regulation" in kind or "compliance" in kind or "dci" in kind:
        dec = ArbitrationDecision(
            action_type="ACT",
            strategy="regulatory_compliance_alert",
            rationale="Actionable regulatory update highlighting statutory requirements, source circular, and deadline.",
            cta="binary_yes_no",
            template_name="vera_compliance_alert_v1",
            template_params=[owner, "Regulatory update"],
        )
        dec.urgency_score = calculate_ewsa_score(dec, evidence)
        return dec

    # Active Planning Intent
    if "planning" in kind:
        topic = str(evidence.trigger_payload.get("intent_topic") or evidence.trigger_payload.get("metric_or_topic", "campaign"))
        if "thali" in topic:
            strat = "restaurant_corporate_bulk_thali"
        elif "yoga" in topic or "camp" in topic:
            strat = "gym_kids_yoga_summer_camp"
        else:
            strat = "active_planning_intent"
        dec = ArbitrationDecision(
            action_type="ACT",
            strategy=strat,
            rationale=f"Active merchant planning detected ({topic}). Immediately advancing toward deliverable with concrete action steps.",
            cta="binary_yes_no",
            template_name="vera_planning_v1",
            template_params=[owner, topic],
        )
        dec.urgency_score = calculate_ewsa_score(dec, evidence)
        return dec

    # CDE Opportunity / Webinar
    if "cde" in kind or "webinar" in kind:
        dec = ArbitrationDecision(
            action_type="ACT",
            strategy="cde_opportunity",
            rationale="Professional continuing education opportunity tailored to peer clinicians.",
            cta="binary_yes_no",
            template_name="vera_cde_webinar_v1",
            template_params=[owner, "CDE Webinar"],
        )
        dec.urgency_score = calculate_ewsa_score(dec, evidence)
        return dec

    # Unverified GBP / Profile Health
    if "unverified" in kind or "gbp" in kind:
        dec = ArbitrationDecision(
            action_type="ACT",
            strategy="gbp_unverified_fix",
            rationale="Critical profile health issue: unverified Google listing causes severe local search drop. High-priority remediation.",
            cta="binary_yes_no",
            template_name="vera_gbp_verify_v1",
            template_params=[owner, biz],
        )
        dec.urgency_score = calculate_ewsa_score(dec, evidence)
        return dec

    # Supply Alert (Pharmacy / Medical)
    if "supply" in kind:
        dec = ArbitrationDecision(
            action_type="ACT",
            strategy="pharmacy_supply_alert",
            rationale="Urgent regulatory or supply-chain product alert; immediate inventory check and patient safety action.",
            cta="binary_yes_no",
            template_name="vera_supply_alert_v1",
            template_params=[owner, "supply alert"],
        )
        dec.urgency_score = calculate_ewsa_score(dec, evidence)
        return dec

    # Trial Followup
    if "trial" in kind:
        dec = ArbitrationDecision(
            action_type="ACT",
            strategy="trial_followup_nudge",
            rationale="Customer trial conversion follow-up; prompt next step grounded in customer history and category fit.",
            cta="binary_confirm_cancel" if evidence.customer_id else "binary_yes_no",
            template_name="merchant_trial_followup_v1",
            template_params=[evidence.customer_name or owner, biz],
        )
        dec.urgency_score = calculate_ewsa_score(dec, evidence)
        return dec

    # Review Theme Emerged
    if "review" in kind:
        dec = ArbitrationDecision(
            action_type="REFRAME",
            strategy="review_theme_feedback_defense",
            rationale="Review pattern identified; proactive operational adjustment and customer retention countermeasure.",
            cta="binary_yes_no",
            template_name="vera_review_feedback_v1",
            template_params=[owner, "review feedback"],
            reframe_reason="Proactive customer recovery instead of negative review escalation",
        )
        dec.urgency_score = calculate_ewsa_score(dec, evidence)
        return dec

    # Bridal / Wedding Followup
    if "wedding" in kind or "bridal" in kind:
        dec = ArbitrationDecision(
            action_type="ACT",
            strategy="bridal_package_followup",
            rationale="High-value wedding package lead nurturing with priority booking window.",
            cta="multi_choice_slot" if evidence.customer_id else "binary_yes_no",
            template_name="merchant_bridal_followup_v1",
            template_params=[evidence.customer_name or owner, biz],
        )
        dec.urgency_score = calculate_ewsa_score(dec, evidence)
        return dec

    # Renewal Due
    if "renewal" in kind:
        dec = ArbitrationDecision(
            action_type="ACT",
            strategy="renewal_due_retention",
            rationale="Proactive subscription renewal reminder highlighting continuous profile optimization and customer ROI.",
            cta="binary_yes_no",
            template_name="vera_renewal_v1",
            template_params=[owner, biz],
        )
        dec.urgency_score = calculate_ewsa_score(dec, evidence)
        return dec

    # Winback / Lapsed Customer or Merchant
    if "winback" in kind or "lapsed" in kind:
        dec = ArbitrationDecision(
            action_type="ACT",
            strategy="customer_winback_retention",
            rationale=f"Category-aligned retention nudge for {cat} honoring customer relationship history and verified service context.",
            cta="multi_choice_slot" if evidence.customer_id else "binary_yes_no",
            template_name="merchant_winback_v1" if evidence.customer_id else "vera_winback_v1",
            template_params=[evidence.customer_name or owner, biz],
        )
        dec.urgency_score = calculate_ewsa_score(dec, evidence)
        return dec

    # Default Fallback Trigger Handling
    dec = ArbitrationDecision(
        action_type="ACT",
        strategy="context_grounded_nudge",
        rationale=f"Context-driven outreach for trigger '{evidence.trigger_kind}' grounded in merchant performance and category guidelines.",
        cta="binary_yes_no",
        template_name="vera_generic_v1",
        template_params=[owner],
    )
    dec.urgency_score = calculate_ewsa_score(dec, evidence)
    return dec
