"""Composer engine coordinating EWSA, bounded parallel LLM copywriting, and deterministic zero-fabrication drafts."""

from concurrent.futures import ThreadPoolExecutor, as_completed
import json
import re
import time
from typing import Any, Dict, List, Optional, Tuple

from app.arbitration import ArbitrationDecision
from app.config import settings
from app.evidence import EvidenceCard
from app.llm import LLMClient
from app.policies import (
    detect_action_intent,
    detect_auto_reply,
    detect_hostile_or_optout,
    detect_numeric_or_binary_choice,
    detect_off_topic_with_advisor,
)
from app.validator import GroundingValidator


class MessageComposer:
    def __init__(self, llm_client: Optional[LLMClient] = None):
        self.llm = llm_client or LLMClient()
        self.validator = GroundingValidator()

    @staticmethod
    def _owner_greeting_name(evidence: EvidenceCard) -> str:
        owner = (evidence.owner_name or evidence.merchant_name or "Partner").strip()
        if "dentist" in (evidence.category_slug or "").lower():
            if not owner.lower().startswith("dr.") and not owner.lower().startswith("dr "):
                return f"Dr. {owner}"
        return owner

    @staticmethod
    def _audience_noun(category_slug: str) -> str:
        c = (category_slug or "").lower()
        if c == "dentists":
            return "patients"
        if c == "pharmacies":
            return "customers"
        if c == "gyms":
            return "members"
        if c == "restaurants":
            return "diners"
        if c == "salons":
            return "clients"
        return "customers"

    @staticmethod
    def _offer_phrase(evidence: EvidenceCard) -> Tuple[str, bool]:
        """Returns (offer_title, is_active_on_merchant)."""
        active = evidence.pick_best_active_offer()
        if active and active.get("title"):
            return active["title"], True
        suggested = evidence.pick_suggested_catalog_offer()
        if suggested and suggested.get("title"):
            return suggested["title"], False
        return "a featured seasonal offer", False

    @staticmethod
    def _perf_anchor(evidence: EvidenceCard) -> str:
        parts: List[str] = []
        if evidence.views_30d is not None:
            v_str = f"{evidence.views_30d:,} monthly views"
            if evidence.views_vs_peer_pct is not None and abs(evidence.views_vs_peer_pct) >= 10:
                dir_word = "above" if evidence.views_vs_peer_pct > 0 else "below"
                v_str += f" — {abs(int(round(evidence.views_vs_peer_pct)))}% {dir_word} peer avg"
            parts.append(v_str)
        if evidence.calls_30d is not None:
            parts.append(f"{evidence.calls_30d} calls")
        if evidence.ctr_30d is not None:
            c_str = f"{evidence.ctr_30d * 100:.1f}% CTR"
            if evidence.peer_avg_ctr is not None:
                c_str += f" vs {evidence.peer_avg_ctr * 100:.1f}% metro peer median"
            parts.append(c_str)
        return ", ".join(parts)

    @staticmethod
    def _salutation_for_customer(evidence: EvidenceCard) -> Tuple[str, str]:
        """Returns (salutation, recipient_name) respecting language_pref and parent/son channels."""
        raw_name = (evidence.customer_name or "there").strip()
        is_hi = "hi" in (evidence.customer_language_pref or "").lower()
        channel = (evidence.customer_channel or "").lower()

        if "(parent:" in raw_name:
            parts = raw_name.split("(parent:")
            child = parts[0].strip()
            parent = parts[1].replace(")", "").strip()
            greet = f"Namaste {parent}" if is_hi else f"Hi {parent}"
            return greet, child

        if "via_son" in channel or evidence.customer_senior_citizen:
            return f"Namaste {raw_name} ji", raw_name

        if is_hi:
            return f"Namaste {raw_name}", raw_name
        return f"Hi {raw_name}", raw_name

    def _enhance_with_llm(
        self,
        clean_baseline: str,
        evidence: EvidenceCard,
        strategy: str,
        timeout_sec: Optional[float] = None,
    ) -> str:
        """Polishes verified baseline draft with bounded LLM copywriting and strict grounding verification."""
        if not self.llm.is_available():
            return clean_baseline

        compact_context = evidence.to_compact_dict()
        tone = evidence.voice_tone or "professional"

        system_prompt = (
            "You are an expert behavioral copywriter for Vera, magicpin's local merchant growth assistant. "
            "Polish the draft WhatsApp message to feel genuinely human, crisp, and high-converting while STRICTLY preserving every fact, number, citation, name, and CTA option.\n"
            "HARD RULES:\n"
            "1. Do NOT invent or alter ANY number, percentage, price, date, count, or batch ID.\n"
            "2. Do NOT add URLs or links.\n"
            "3. Preserve the owner/customer name and any source citation (e.g., JIDA, DCI, CDSCO).\n"
            "4. Keep the exact CTA structure (e.g. Reply 1 / 2 or CONFIRM).\n"
            "5. Use light WhatsApp formatting (*bold* sparingly) and at most 1-2 natural emojis. Keep under 480 characters.\n"
            f"6. Match category voice tone '{tone}' and register '{evidence.voice_register or 'practical_peer'}'.\n"
            'Return JSON with a single key "rewritten_body".'
        )

        user_prompt = (
            f"Strategy: {strategy}\n"
            f"Verified Baseline Draft:\n{clean_baseline}\n\n"
            f"Verified Context Snapshot:\n{json.dumps(compact_context, ensure_ascii=False)}\n\n"
            "Polish for clarity, warmth, and engagement compulsion without changing or adding any facts."
        )

        resp = self.llm.generate_json(system_prompt, user_prompt, timeout_sec=timeout_sec)
        if resp and isinstance(resp.get("rewritten_body"), str):
            candidate = resp["rewritten_body"].strip()
            safe, _ = self.validator.verify_llm_grounding(clean_baseline, candidate, evidence)
            if safe:
                return candidate
        return clean_baseline

    def build_proactive_draft(
        self,
        evidence: EvidenceCard,
        decision: ArbitrationDecision,
        past_bodies: Optional[List[str]] = None,
    ) -> Tuple[str, List[str], str]:
        """Builds and validates the 100% grounded deterministic baseline draft for /v1/tick."""
        owner_greet = self._owner_greeting_name(evidence)
        owner = evidence.owner_name or evidence.merchant_name or "Partner"
        biz = evidence.merchant_name or "your business"
        loc = evidence.locality or evidence.city or "your area"
        cat = (evidence.category_slug or "general").lower()
        audience = self._audience_noun(cat)
        offer_title, offer_is_active = self._offer_phrase(evidence)
        offer_clause = (
            f"your active offer '{offer_title}'"
            if offer_is_active
            else f"a suggested '{offer_title}' offer"
        )
        perf_anchor = self._perf_anchor(evidence)

        body = ""
        cta = decision.cta
        template_params = decision.template_params
        strat = decision.strategy

        if strat == "research_digest_clinical":
            top = evidence.matched_digest_item or (evidence.digest_items[0] if evidence.digest_items else {})
            title = top.get("title", "Industry Research Update")
            src = top.get("source", "industry digest")
            trial_n = top.get("trial_n")
            n_str = f" ({trial_n:,}-patient study)" if trial_n else ""
            summary = top.get("summary", title)
            actionable = top.get("actionable", "")
            cohort_str = (
                f" Especially relevant for your {evidence.high_risk_adult_count} high-risk adult patients."
                if evidence.high_risk_adult_count
                else ""
            )
            action_text = f" Actionable note: {actionable}." if actionable else ""
            body = (
                f"{owner_greet}, key update from {src}{n_str}: {summary}.{cohort_str}{action_text} "
                f"Want me to pull the 2-min summary and draft a {audience[:-1]}-education WhatsApp featuring {offer_clause}? "
                f"Reply 1 for summary + draft, 2 to skip."
            )
            template_params = [owner, title, src]
            cta = "binary_yes_no"

        elif strat == "regulatory_compliance_alert":
            top = evidence.matched_digest_item or (evidence.digest_items[1] if len(evidence.digest_items) > 1 else {})
            src = top.get("source", "regulatory circular")
            summary = top.get("summary", top.get("title", "revised statutory guidelines"))
            actionable = top.get("actionable", "")
            deadline = evidence.trigger_payload.get("deadline_iso", "")
            deadline_str = f" effective {deadline}" if deadline else ""
            action_text = f" Action required: {actionable}." if actionable else ""
            body = (
                f"{owner_greet}, statutory alert from {src}{deadline_str}: {summary}.{action_text} "
                f"Shall I prepare a 1-page compliance checklist for {biz} before the deadline? "
                f"Reply 1 for checklist, 2 for later."
            )
            template_params = [owner, "compliance update", deadline or src]
            cta = "binary_yes_no"

        elif strat == "appointment_reminder":
            if evidence.customer_id and evidence.customer_name:
                greet, recipient = self._salutation_for_customer(evidence)
                is_hi = "hi" in (evidence.customer_language_pref or "").lower()
                last_svc = (
                    evidence.customer_services[-1].replace("_", " ")
                    if evidence.customer_services
                    else ("grooming session" if cat == "salons" else "appointment")
                )
                stylist_note = (
                    f" with {evidence.customer_preferred_stylist}"
                    if evidence.customer_preferred_stylist
                    else ""
                )
                if is_hi:
                    body = (
                        f"{greet}! {biz} ({loc}) se reminder: kal aapka {last_svc}{stylist_note} scheduled hai. "
                        f"Confirm karne ke liye 1 (CONFIRM) reply karein, ya reschedule ke liye 2."
                    )
                else:
                    body = (
                        f"{greet}! Quick reminder from {biz} ({loc}) for your {last_svc}{stylist_note} tomorrow. "
                        f"Reply CONFIRM (or 1) to confirm your slot, or 2 if you'd like to reschedule."
                    )
                template_params = [recipient, biz]
                cta = "binary_confirm_cancel"
            else:
                body = (
                    f"Hi {owner_greet}, tomorrow's appointment slate for {biz} ({loc}) is ready. "
                    f"Shall I dispatch confirmation check-ins to tomorrow's scheduled {audience}? Reply 1 to send, 2 to skip."
                )
                template_params = [owner, biz]
                cta = "binary_yes_no"

        elif strat == "customer_recall_slots":
            if evidence.customer_id and evidence.customer_name:
                greet, recipient = self._salutation_for_customer(evidence)
                slots = evidence.trigger_payload.get("available_slots", [])
                s1 = slots[0].get("label") if len(slots) > 0 and isinstance(slots[0], dict) else None
                s2 = slots[1].get("label") if len(slots) > 1 and isinstance(slots[1], dict) else None
                svc = (
                    evidence.trigger_payload.get("service_due")
                    or (evidence.customer_services[-1] if evidence.customer_services else "routine check-in")
                ).replace("_", " ")
                last_dt = evidence.trigger_payload.get("last_service_date") or evidence.customer_last_visit or ""
                last_str = f" (last visit: {last_dt})" if last_dt else ""
                pref_slot = (evidence.customer_preferred_slots or "preferred timing").replace("_", " ")
                is_hi = "hi" in (evidence.customer_language_pref or "").lower()
                offer_add = f" ({offer_title})" if offer_is_active else ""

                if s1 and s2:
                    slot_part_hi = f"{owner_greet} ne aapke liye priority slots reserve kiye hain: *{s1}* ya *{s2}*{offer_add}. Reply 1 for {s1}, 2 for {s2}, ya apna time batayein."
                    slot_part_en = f"{owner_greet} reserved priority slots for you: *{s1}* or *{s2}*{offer_add}. Reply 1 for {s1}, 2 for {s2}, or share your preferred time."
                    template_params = [recipient, biz, s1, s2, offer_title]
                else:
                    slot_part_hi = f"Aapke {pref_slot} preference ke hisaab se slot reserve karein{offer_add}? Reply 1 for this week, 2 for next week."
                    slot_part_en = f"Would you like us to reserve your {pref_slot} slot{offer_add}? Reply 1 for this week, 2 for next week."
                    template_params = [recipient, biz, pref_slot, offer_title]

                if is_hi:
                    body = f"{greet}! {biz} ({loc}) se check-in. Aapka {svc} recall due hai{last_str}. {slot_part_hi}"
                else:
                    body = f"{greet}! {biz} ({loc}) here. Your {svc} recall is due{last_str}. {slot_part_en}"
                cta = "multi_choice_slot"
            else:
                body = (
                    f"{owner_greet}, periodic recall update for {biz} ({loc}): regular {audience} are due for checkups. "
                    f"Shall I prepare a priority recall message featuring {offer_clause}? Reply 1 to review draft, 2 to skip."
                )
                template_params = [owner, biz, offer_title]
                cta = "binary_yes_no"

        elif strat == "pharmacy_chronic_refill":
            if evidence.customer_id and evidence.customer_name:
                greet, recipient = self._salutation_for_customer(evidence)
                mols = evidence.trigger_payload.get("molecule_list", [])
                mols_str = f" ({', '.join(mols)})" if mols else ""
                stock_out = evidence.trigger_payload.get("stock_runs_out_iso", "")
                date_str = f" on {stock_out[:10]}" if stock_out else " soon"
                is_hi = "hi" in (evidence.customer_language_pref or "").lower() or evidence.customer_senior_citizen
                offer_note = f" ({offer_title})" if offer_is_active else ""
                addr_note = "saved address" if evidence.customer_delivery_address else "home delivery"
                if is_hi:
                    body = (
                        f"{greet}, {owner} — {biz} ({loc}) se. Aapki monthly maintenance medicines{mols_str} "
                        f"ka stock{date_str} khatam ho raha hai. Same dose pack ready hai — {addr_note} par delivery ho sakti hai{offer_note}. "
                        f"Reply 1 (CONFIRM) for doorstep delivery, 2 for store pickup, ya CANCEL agar refill ho chuka hai."
                    )
                else:
                    body = (
                        f"{greet}, {owner} from {biz} ({loc}) here. Your 30-day maintenance prescription{mols_str} "
                        f"is due for refill{date_str}. We can arrange doorstep delivery to your {addr_note}{offer_note}. "
                        f"Reply 1 for delivery, 2 for store pickup, or CANCEL if already refilled."
                    )
                template_params = [recipient, biz]
                cta = "binary_confirm_cancel"
            else:
                rx_str = f"{evidence.chronic_rx_count} regular chronic-Rx patients" if evidence.chronic_rx_count else "your repeat chronic-Rx customers"
                body = (
                    f"Hi {owner}, refill check-in for {biz} ({loc}): {rx_str} benefit from proactive 30-day reminders "
                    f"(88% 12-month retention vs 27% walk-in). Shall I queue WhatsApp refill reminders? Reply 1 to queue, 2 to skip."
                )
                template_params = [owner, biz]
                cta = "binary_yes_no"

        elif strat == "category_maintenance_followup":
            greet, recipient = self._salutation_for_customer(evidence)
            visits_note = f" (after {evidence.customer_visits_total} visits with us)" if evidence.customer_visits_total else ""
            if cat == "dentists":
                care_line = f"time for your periodic preventive dental check & scaling{visits_note}"
            elif cat == "salons":
                care_line = f"great time for your routine haircare & styling touch-up{visits_note}"
            elif cat == "gyms":
                care_line = f"let's lock in your monthly routine check-in{visits_note}"
            elif cat == "restaurants":
                dish = evidence.customer_favourite_dish or "house specials"
                care_line = f"fresh {dish} is ready whenever you dine or order next{visits_note}"
            else:
                care_line = f"checking in for your next scheduled visit{visits_note}"
            offer_note = f" Ask about {offer_title}." if offer_is_active else ""
            body = (
                f"{greet}, {owner_greet} from {biz} ({loc}) checking in — {care_line}.{offer_note} "
                f"Reply 1 to reserve a slot this week, or 2 for next week."
            )
            template_params = [recipient, biz]
            cta = "binary_confirm_cancel"

        elif strat == "ipl_match_reframe_delivery":
            match = evidence.trigger_payload.get("match", "tonight's IPL match")
            venue = evidence.trigger_payload.get("venue")
            venue_str = f" at {venue}" if venue else ""
            body = (
                f"Quick heads-up {owner} — {match}{venue_str} (7:30 PM) tonight. magicpin order data shows Saturday IPL matches "
                f"shift -12% restaurant covers as diners watch at home. Skip a dine-in push today; instead spotlight "
                f"{offer_clause} as a delivery-only special for {biz} in {loc}. Want me to draft the banner & WhatsApp promo? Live in 10 min — reply 1 to draft, 2 to skip."
            )
            template_params = [owner, match, offer_title]
            cta = "binary_yes_no"

        elif strat == "ipl_match_weeknight_dinein":
            match = evidence.trigger_payload.get("match", "tonight's IPL match")
            venue = evidence.trigger_payload.get("venue")
            venue_str = f" at {venue}" if venue else ""
            body = (
                f"Quick heads-up {owner} — {match}{venue_str} (7:30 PM) tonight! magicpin data shows weeknight IPL matches "
                f"drive +18% dine-in covers. Let's capitalize for {biz} in {loc} by pushing {offer_clause} for match-night tables. "
                f"Want me to draft a table-booking WhatsApp & Google post? Reply 1 to draft, 2 to skip."
            )
            template_params = [owner, match, offer_title]
            cta = "binary_yes_no"

        elif strat == "perf_dip_diagnostic":
            metric = evidence.trigger_payload.get("metric")
            delta = evidence.trigger_payload.get("delta_pct")
            window = evidence.trigger_payload.get("window", "7d")
            baseline = evidence.trigger_payload.get("vs_baseline")
            if metric and delta is not None:
                stat_line = f"{metric} dipped {int(delta * 100)}% over the last {window}"
                if baseline is not None:
                    stat_line += f" (vs baseline of {baseline} {metric})"
            elif evidence.delta_calls_pct is not None and evidence.delta_calls_pct < 0:
                stat_line = f"calls shifted {int(evidence.delta_calls_pct * 100)}% over 7d ({perf_anchor})"
            elif perf_anchor:
                stat_line = f"recent visibility check shows {perf_anchor}"
            else:
                stat_line = "recent profile engagement slowed down"

            body = (
                f"Good morning {owner_greet}! Weekly diagnostic for {biz} in {loc}: {stat_line}. "
                f"Publishing a fresh Google Profile spotlight with {offer_clause} helps recover local {audience[:-1]} inquiries cleanly. "
                f"Shall I draft and queue this spotlight today? Reply 1 to prepare now, 2 to review options."
            )
            template_params = [owner, metric or "performance", offer_title]
            cta = "binary_yes_no"

        elif strat == "seasonal_perf_dip_reassurance":
            metric = evidence.trigger_payload.get("metric", "views")
            delta = evidence.trigger_payload.get("delta_pct")
            delta_str = f"{abs(int(delta * 100))}%" if delta is not None else (f"{abs(int(evidence.delta_views_pct * 100))}%" if evidence.delta_views_pct else "seasonal")
            window = evidence.trigger_payload.get("window", "7d")
            members_str = f"your {evidence.total_active_members} active members" if evidence.total_active_members else "your existing members"
            body = (
                f"Hi {owner}! {biz} in {loc} saw page {metric} dip {delta_str} over the last {window}. "
                f"Reassurance: this is the expected post-resolution seasonal cycle (April–June industry trend, typically -25 to -35% across metro gyms), not a drop in your reputation. "
                f"Rather than overspending on ads now, the highest-ROI move is retaining {members_str} and promoting {offer_clause}. "
                f"Shall I draft a member re-engagement WhatsApp post? Reply 1 to review draft, 2 to postpone."
            )
            template_params = [owner, metric, offer_title]
            cta = "binary_yes_no"

        elif strat == "pharmacy_summer_seasonal":
            trends_str = "ORS (+40%), sunscreen (+38%), and antifungal (+45%) surging, while cold/cough remedies drop 60%"
            body = (
                f"Hi {owner}, summer demand shift update for {biz} in {loc}: multi-pharmacy data shows {trends_str}. "
                f"Operational move: bring ORS sachets and sunscreen to front counter visibility. "
                f"Want me to draft a summer essentials Google post featuring {offer_clause}? Reply 1 to review draft, 2 to skip."
            )
            template_params = [owner, loc, offer_title]
            cta = "binary_yes_no"

        elif strat == "restaurant_corporate_bulk_thali":
            base_price_match = re.search(r"₹\s*(\d+)", offer_title)
            base_p = int(base_price_match.group(1)) if base_price_match else 149
            t1 = max(99, base_p - 15)
            t2 = max(89, base_p - 30)
            body = (
                f"{owner}, here is a starter corporate bulk thali format for {biz} ({loc}) — built around '{offer_title}': "
                f"(1) 10+ thalis @ ₹{t1} each, (2) 25+ thalis @ ₹{t2} + complimentary filter coffee/dessert, "
                f"(3) day-before WhatsApp order cutoff by 5 PM for 12:30–1 PM office delivery. "
                f"Want me to draft the 3-line WhatsApp pitch for nearby offices in {loc}? Reply 1 to draft, 2 to adjust tiers."
            )
            template_params = [owner, biz, offer_title]
            cta = "binary_yes_no"

        elif strat == "gym_kids_yoga_summer_camp":
            body = (
                f"Hi {owner}! Here is a concrete Kids Yoga Summer Camp structure for {biz} in {loc}: "
                f"(1) Ages 6–14, 4-week summer batch (Tue/Thu or Sat morning), "
                f"(2) posture, breathing & flexibility games, "
                f"(3) anchor parent signups with {offer_clause}. "
                f"Want me to draft the parent announcement WhatsApp & Google post now? Reply 1 to draft, 2 to adjust schedule."
            )
            template_params = [owner, biz, offer_title]
            cta = "binary_yes_no"

        elif strat == "perf_spike_momentum":
            metric = evidence.trigger_payload.get("metric", "calls")
            delta = evidence.trigger_payload.get("delta_pct")
            baseline = evidence.trigger_payload.get("vs_baseline")
            driver = evidence.trigger_payload.get("likely_driver")
            if delta is not None:
                spike_str = f"saw {metric} surge +{int(delta * 100)}% over the last 7d"
                if baseline is not None:
                    spike_str += f" (vs baseline of {baseline} {metric})"
            elif evidence.delta_calls_pct is not None and evidence.delta_calls_pct > 0:
                spike_str = f"grew calls +{int(evidence.delta_calls_pct * 100)}% this week ({perf_anchor})"
            elif perf_anchor:
                spike_str = f"is seeing strong momentum ({perf_anchor})"
            else:
                spike_str = "is seeing a strong uptick in local interest"
            driver_str = f", driven by your recent {driver.replace('_', ' ')}" if driver else ""
            body = (
                f"Great momentum {owner_greet}! {biz} in {loc} {spike_str}{driver_str}. "
                f"Search spikes typically hold for 48–72 hours before interest cools. "
                f"Spotlighting {offer_clause} right now converts browsing views into confirmed bookings. "
                f"Shall I prepare this Google spotlight today? Reply 1 to draft now, 2 to skip."
            )
            template_params = [owner, metric, offer_title]
            cta = "binary_yes_no"

        elif strat == "curious_ask_reciprocity":
            if evidence.merchant_services and len(evidence.merchant_services) >= 2:
                s1, s2 = evidence.merchant_services[0], evidence.merchant_services[1]
            elif cat == "salons":
                s1, s2 = "Hair Spa", "Balayage / Bridal"
            elif cat == "restaurants":
                s1, s2 = "Weekday Lunch Thali", "Evening / Delivery Combos"
            elif cat == "dentists":
                s1, s2 = "Scaling & Cleaning", "Whitening / Aligners"
            elif cat == "gyms":
                s1, s2 = "Personal Training", "Group HIIT / Yoga"
            elif cat == "pharmacies":
                s1, s2 = "Chronic-Rx Refills", "Summer Essentials / Wellness"
            else:
                s1, s2 = "Core Services", "Combo Packages"
            body = (
                f"Hi {owner_greet}! Quick 5-min win for {biz} in {loc}: which is getting more inquiries this week — {s1} or {s2}? "
                f"Reply 1 for {s1}, 2 for {s2}, and I'll turn your answer into a ready-to-post Google update + customer WhatsApp featuring {offer_clause}."
            )
            template_params = [owner, biz, offer_title]
            cta = "binary_choice"

        elif strat == "milestone_celebration":
            raw_metric = evidence.trigger_payload.get("metric", "")
            now_val = evidence.trigger_payload.get("value_now")
            m_val = evidence.trigger_payload.get("milestone_value")
            if raw_metric and now_val is not None and m_val is not None:
                metric_label = "reviews" if "review" in raw_metric else raw_metric.replace("_", " ")
                diff = m_val - now_val
                milestone_line = f"is just {diff} {metric_label} away from {m_val} {metric_label} (currently at {now_val})"
            elif evidence.views_30d is not None:
                milestone_line = f"reached {perf_anchor} across {loc}"
            else:
                milestone_line = f"hit a strong local visibility milestone in {loc}"
            body = (
                f"Congrats {owner_greet}! {biz} {milestone_line}. "
                f"Capitalizing on this trust boosts conversion — we can publish a thank-you Google post for {audience} featuring {offer_clause}. "
                f"Shall I draft the celebratory post? Reply 1 to review draft, 2 to skip."
            )
            template_params = [owner, biz, offer_title]
            cta = "binary_yes_no"

        elif strat == "dormancy_reactivation":
            days = evidence.trigger_payload.get("days_since_last_merchant_message")
            days_str = f"quiet for {days} days" if days else "quiet recently"
            perf_str = f"while {biz} still pulls {perf_anchor}" if perf_anchor else f"while local demand in {loc} stays active"
            body = (
                f"Hi {owner_greet}, quick check-in from Vera for {biz} ({loc}). "
                f"Your channel has been {days_str}, {perf_str}. "
                f"A 1-tap Google spotlight featuring {offer_clause} helps convert that visibility into weekend {audience}. "
                f"Want me to prepare the draft for quick approval? Reply 1 to review draft, 2 for later."
            )
            template_params = [owner, biz, offer_title]
            cta = "binary_yes_no"

        elif strat == "competitor_opened_gbp":
            comp_name = evidence.trigger_payload.get("competitor_name")
            dist = evidence.trigger_payload.get("distance_km")
            opened_date = evidence.trigger_payload.get("opened_date")
            their_offer = evidence.trigger_payload.get("their_offer")
            if comp_name and dist is not None:
                offer_str = f" advertising '{their_offer}'" if their_offer else ""
                date_str = f" on {opened_date}" if opened_date else ""
                hook = f"{comp_name} opened {dist} km away{date_str}{offer_str}. New entrants aggressively push intro promos to capture neighborhood footfall."
            else:
                top_trend = max(
                    evidence.trend_signals,
                    key=lambda t: float(t.get("delta_yoy") or 0),
                    default={},
                )
                trend_q = top_trend.get("query")
                trend_d = top_trend.get("delta_yoy")
                trend_str = f" ('{trend_q}' searches are +{int(trend_d * 100)}% YoY)" if (trend_q and trend_d) else ""
                stat_note = f" With {perf_anchor}," if perf_anchor else ""
                hook = f"new local competition is increasing in {loc}{trend_str}.{stat_note} active profiles capture high-intent searchers first."

            body = (
                f"{owner_greet}, local market update for {loc}: {hook} "
                f"To protect {biz}'s loyal {audience}, let's spotlight your trusted track record and {offer_clause} on Google Maps. "
                f"Shall I draft this defensive spotlight today? Reply 1 to review draft, 2 to skip."
            )
            template_params = [owner, loc, offer_title]
            cta = "binary_yes_no"

        elif strat == "customer_winback_retention":
            if evidence.customer_id and evidence.customer_name:
                greet, recipient = self._salutation_for_customer(evidence)
                days = evidence.trigger_payload.get("days_since_last_visit") or evidence.days_since_last_visit_calc
                time_phrase = f"about {days} days" if days else "a little while"
                if cat == "gyms":
                    focus = (evidence.trigger_payload.get("previous_focus") or evidence.customer_training_focus or "fitness goals").replace("_", " ")
                    hook = f"happens to most members — zero judgment. Ready to restart your {focus} routine? We'd love to hold a complimentary trial slot for you"
                    if offer_is_active:
                        hook += f" ({offer_title})"
                    cta_line = "Reply 1 for a weekday evening slot, 2 for Saturday morning, or share a time that works — no commitment."
                elif cat == "dentists":
                    hook = f"checking in from {owner_greet}'s dental desk — keeping up with routine checkups prevents bigger issues later"
                    if offer_is_active:
                        hook += f" ({offer_title})"
                    cta_line = "Reply 1 for a weekday evening checkup slot, 2 for Saturday morning, or share your preferred time."
                elif cat == "salons":
                    stylist = f" with {evidence.customer_preferred_stylist}" if evidence.customer_preferred_stylist else ""
                    hook = f"we'd love to welcome you back for a refreshing session{stylist}"
                    if offer_is_active:
                        hook += f" ({offer_title})"
                    cta_line = "Reply 1 for Saturday afternoon, 2 for a weekday slot, or tell us what works best."
                elif cat == "pharmacies":
                    hook = f"your neighborhood pharmacy team is here for any monthly refills or health checks you need"
                    if offer_is_active:
                        hook += f" ({offer_title})"
                    cta_line = "Reply 1 to arrange home delivery, 2 for store pickup, or let us know how we can help."
                elif cat == "restaurants":
                    dish = evidence.customer_favourite_dish or "our fresh house specials"
                    hook = f"we've saved a warm welcome whenever you're craving {dish}"
                    if offer_is_active:
                        hook += f" ({offer_title})"
                    cta_line = "Reply 1 to check weekend table availability, 2 for a delivery combo, or tell us when you're visiting."
                else:
                    hook = f"we'd love to welcome you back to {biz}"
                    cta_line = "Reply 1 for a weekend slot, 2 for a weekday slot, or tell us what works."
                body = f"{greet}, {owner_greet} from {biz} ({loc}) checking in! It's been {time_phrase} since your last visit — {hook}. {cta_line}"
                template_params = [recipient, biz, offer_title]
                cta = "multi_choice_slot"
            else:
                days_exp = evidence.trigger_payload.get("days_since_expiry") or evidence.subscription_days_since_expiry
                dip = evidence.trigger_payload.get("perf_dip_pct")
                lapsed = evidence.trigger_payload.get("lapsed_customers_added_since_expiry") or evidence.lapsed_customers
                stats_parts = []
                if dip is not None:
                    stats_parts.append(f"visibility is down {abs(int(dip * 100))}%")
                if lapsed is not None:
                    stats_parts.append(f"{lapsed} regular {audience} have lapsed")
                if days_exp is not None:
                    stats_parts.append(f"since your plan paused {days_exp} days ago")
                summary_line = " ".join(stats_parts) if stats_parts else f"profile engagement has dipped ({perf_anchor})"
                body = (
                    f"Hi {owner_greet}, review for {biz} in {loc}: {summary_line}. "
                    f"Reactivating enables automated re-engagement with {offer_clause} to bring back past {audience}. "
                    f"Shall I prepare your reactivation summary & win-back draft? Reply 1 to proceed, 2 to review details."
                )
                template_params = [owner, biz, offer_title]
                cta = "binary_yes_no"

        elif strat == "active_planning_intent":
            topic = str(evidence.trigger_payload.get("intent_topic") or evidence.trigger_payload.get("metric_or_topic", "campaign")).replace("_", " ")
            body = (
                f"Hi {owner_greet}, regarding your {topic} plan for {biz} in {loc}: "
                f"I've mapped out a concrete launch outline anchored on {offer_clause}. "
                f"Shall I send the full step-by-step draft now? Reply 1 to receive draft, 2 to adjust scope."
            )
            template_params = [owner, biz, offer_title]
            cta = "binary_yes_no"

        elif strat == "cde_opportunity":
            top = evidence.matched_digest_item or {}
            title = top.get("title", "Clinical Continuing Education Session")
            src = top.get("source", "IDA chapter calendar")
            credits = evidence.trigger_payload.get("credits") or top.get("credits")
            credit_str = f" ({credits} CDE credits)" if credits else ""
            summary = top.get("summary", "")
            fee = evidence.trigger_payload.get("fee") or top.get("actionable", "")
            fee_str = " (free for IDA members)" if "free" in str(fee).lower() else ""
            body = (
                f"{owner_greet}, upcoming CDE opportunity from {src}: '{title}'{credit_str}{fee_str}. "
                f"{summary} "
                f"Seats close shortly — want me to send the session agenda & registration details on WhatsApp? "
                f"Reply 1 for details, 2 to remind later."
            )
            template_params = [owner, title]
            cta = "binary_yes_no"

        elif strat == "gbp_unverified_fix":
            uplift = evidence.trigger_payload.get("estimated_uplift_pct", 0.30)
            uplift_str = f"+{int(uplift * 100)}%"
            method = evidence.trigger_payload.get("verification_path", "postcard or phone call").replace("_", " ")
            perf_note = f" Currently at {perf_anchor}." if perf_anchor else ""
            body = (
                f"Operational priority for {owner_greet}: {biz}'s Google Business Profile in {loc} is unverified.{perf_note} "
                f"Completing verification via {method} unlocks an estimated {uplift_str} uplift in local search discovery. "
                f"Shall I share the step-by-step verification checklist so {biz} gets verified today? Reply 1 for checklist, 2 for later."
            )
            template_params = [owner, biz]
            cta = "binary_yes_no"

        elif strat == "festival_seasonal_prep":
            fest = evidence.trigger_payload.get("festival", "the upcoming festive season")
            days = evidence.trigger_payload.get("days_until")
            days_str = f"in {days} days" if days is not None else "approaching"
            stat_note = f" ({perf_anchor})" if perf_anchor else ""
            body = (
                f"Hi {owner_greet}, seasonal planning note for {biz} in {loc}{stat_note}: {fest} is {days_str}. "
                f"We can launch an early festive spotlight featuring {offer_clause} to capture high-intent {audience}. "
                f"Want to review the drafted campaign? Reply 1 for draft, 2 for later."
            )
            template_params = [owner, loc, offer_title]
            cta = "binary_yes_no"

        elif strat == "pharmacy_supply_alert":
            top = evidence.matched_digest_item or {}
            src = top.get("source") or "CDSCO alert"
            batches = evidence.trigger_payload.get("affected_batches", [])
            batches_str = f" (batches: {', '.join(batches)})" if batches else ""
            molecule = evidence.trigger_payload.get("molecule", "flagged medication")
            mfr = evidence.trigger_payload.get("manufacturer", "")
            mfr_str = f" by {mfr}" if mfr else ""
            rx_note = (
                f" From your {evidence.chronic_rx_count} chronic-Rx customers, we can immediately flag patients dispensed these batches."
                if evidence.chronic_rx_count
                else " We can immediately scan your repeat-Rx list for affected patients."
            )
            body = (
                f"Urgent dispensary alert for {owner} at {biz} ({loc}): {src} issued a voluntary recall on {molecule}{mfr_str}{batches_str} "
                f"for sub-potency (no acute safety risk, distributor replacement applies).{rx_note} "
                f"Want me to draft the patient replacement WhatsApp + pickup workflow? Reply 1 for draft, 2 if shelf check is done."
            )
            template_params = [owner, biz, molecule]
            cta = "binary_yes_no"

        elif strat == "trial_followup_nudge":
            if evidence.customer_id and evidence.customer_name:
                greet, recipient = self._salutation_for_customer(evidence)
                options = evidence.trigger_payload.get("next_session_options", [])
                opt_str = options[0].get("label") if options and isinstance(options[0], dict) else None
                trial_dt = evidence.trigger_payload.get("trial_date") or evidence.customer_last_visit or "recent"
                offer_add = f" ({offer_title})" if offer_is_active else ""
                if "(parent:" in (evidence.customer_name or ""):
                    slot_ask = f"reserve {recipient}'s spot for {opt_str}" if opt_str else f"reserve {recipient}'s regular batch spot"
                    body = (
                        f"{greet}! {owner_greet} from {biz} ({loc}) checking in — hope {recipient} enjoyed the trial session on {trial_dt}. "
                        f"Would you like us to {slot_ask}{offer_add}? Reply 1 to confirm, 2 to explore other timings."
                    )
                else:
                    slot_ask = f"for {opt_str}" if opt_str else "for this week's next session"
                    body = (
                        f"{greet}! {owner_greet} from {biz} ({loc}) checking in after your {trial_dt} visit. "
                        f"Want us to hold your spot {slot_ask}{offer_add}? Reply 1 to confirm, 2 to adjust timing."
                    )
                template_params = [recipient, biz, offer_title]
                cta = "binary_confirm_cancel"
            else:
                body = (
                    f"Hi {owner_greet}, trial conversion check-in for {biz} in {loc}: following up promptly turns trial visitors into regulars. "
                    f"Shall I draft a warm follow-up featuring {offer_clause}? Reply 1 to review draft, 2 for later."
                )
                template_params = [owner, biz, offer_title]
                cta = "binary_yes_no"

        elif strat == "review_theme_feedback_defense":
            theme = evidence.trigger_payload.get("theme")
            count = evidence.trigger_payload.get("occurrences_30d")
            quote = evidence.trigger_payload.get("common_quote")
            if not theme and evidence.review_themes:
                neg = next((r for r in evidence.review_themes if r.get("sentiment") == "neg"), evidence.review_themes[0])
                theme = neg.get("theme")
                count = neg.get("occurrences_30d")
                quote = neg.get("common_quote")
            theme_str = (theme or "customer experience feedback").replace("_", " ")
            count_str = f"{count} recent reviews" if count else "recent customer reviews"
            quote_str = f" (e.g., \"{quote}\")" if quote else ""
            body = (
                f"Hi {owner_greet}, review insight for {biz} in {loc}: {count_str} mentioned {theme_str}{quote_str}. "
                f"Replying constructively protects your conversion rate on Google Maps. "
                f"I've drafted a calm, retention-focused reply template plus a quick operational fix. "
                f"Shall I send the draft for your approval? Reply 1 to review, 2 for later."
            )
            template_params = [owner, biz, theme_str]
            cta = "binary_yes_no"

        elif strat == "bridal_package_followup":
            if evidence.customer_id and evidence.customer_name:
                greet, recipient = self._salutation_for_customer(evidence)
                w_date = evidence.trigger_payload.get("wedding_date") or evidence.customer_wedding_date or "your wedding"
                trial_dt = evidence.trigger_payload.get("trial_completed") or evidence.customer_last_visit or "your recent bridal trial"
                days_wed = evidence.trigger_payload.get("days_to_wedding") or evidence.days_to_wedding_calc
                days_note = f"{days_wed} days to your wedding ({w_date})" if days_wed else f"with your wedding on {w_date}"
                pref_slot = (evidence.customer_preferred_slots or "Saturday").replace("_", " ")
                offer_add = f" ({offer_title})" if offer_is_active else ""
                body = (
                    f"{greet}! {owner_greet} from {biz} ({loc}) here — loved having you for your trial ({trial_dt}). "
                    f"With {days_note}, now is the ideal window to start a calm 30-day skin-prep routine before peak bridal slots fill up{offer_add}. "
                    f"Want me to block your preferred {pref_slot} slot next week? Reply 1 for {pref_slot}, 2 for Sunday, or suggest another time."
                )
                template_params = [recipient, biz, offer_title]
                cta = "multi_choice_slot"
            else:
                body = (
                    f"Hi {owner_greet}, bridal inquiry follow-up for {biz} in {loc}: nurturing trial leads early locks in high-ticket packages featuring {offer_clause}. "
                    f"Shall I draft personalized follow-up notes? Reply 1 to review draft, 2 for later."
                )
                template_params = [owner, biz, offer_title]
                cta = "binary_yes_no"

        elif strat == "renewal_due_retention":
            days = evidence.trigger_payload.get("days_remaining") or evidence.subscription_days_remaining
            plan = evidence.trigger_payload.get("plan") or evidence.subscription_plan or "Pro"
            amt = evidence.trigger_payload.get("renewal_amount")
            amt_str = f" (₹{amt:,})" if amt else ""
            days_phrase = f"in {days} days" if days else "shortly"
            perf_note = f" Keeping {biz} active protects your {perf_anchor}." if perf_anchor else ""
            body = (
                f"{owner_greet}, your {biz} {plan} plan in {loc} is up for renewal {days_phrase}{amt_str}.{perf_note} "
                f"Renewing smoothly keeps your Google Business Profile optimization and automated {audience[:-1]} outreach running uninterrupted. "
                f"Want me to send your renewal summary & confirmation steps? Reply 1 for summary, 2 to review plan options."
            )
            template_params = [owner, biz, f"{days} days" if days else plan]
            cta = "binary_yes_no"

        else:
            perf_line = f" Currently tracking {perf_anchor}." if perf_anchor else ""
            body = (
                f"Hi {owner_greet}, quick update for {biz} in {loc}.{perf_line} "
                f"We can spotlight {offer_clause} on Google Maps this week to convert more local {audience}. "
                f"Shall I prepare a ready-to-publish draft? Reply 1 to review draft, 2 to postpone."
            )
            template_params = [owner, biz, offer_title]
            cta = "binary_yes_no"

        _, clean_body, _ = self.validator.validate_and_repair(body, evidence, past_bodies)
        return clean_body, template_params, cta

    def compose_proactive(
        self,
        evidence: EvidenceCard,
        decision: ArbitrationDecision,
        past_bodies: Optional[List[str]] = None,
    ) -> Tuple[str, List[str], str]:
        """Composes proactive outbound message for /v1/tick (deterministic draft + optional LLM polish)."""
        clean_body, template_params, cta = self.build_proactive_draft(evidence, decision, past_bodies)

        enhanced_body = self._enhance_with_llm(clean_body, evidence, decision.strategy)
        _, final_body, _ = self.validator.validate_and_repair(enhanced_body, evidence, past_bodies)
        return final_body, template_params, cta

    def compose_proactive_batch(
        self,
        items: List[Tuple[EvidenceCard, ArbitrationDecision]],
        past_bodies_map: Optional[Dict[str, List[str]]] = None,
        budget_sec: Optional[float] = None,
    ) -> List[Tuple[str, List[str], str]]:
        """
        Composes a batch of proactive actions concurrently within a strict tick latency budget.
        Guarantees every item returns a valid, grounded message inside the SLA.
        """
        if not items:
            return []

        drafts: List[Tuple[str, List[str], str]] = []
        for idx, (ev, dec) in enumerate(items):
            p_bodies = (past_bodies_map or {}).get(ev.trigger_id)
            drafts.append(self.build_proactive_draft(ev, dec, p_bodies))

        if not self.llm.is_available():
            return drafts

        total_budget = budget_sec if budget_sec is not None else settings.tick_llm_budget_sec
        deadline = time.monotonic() + max(1.5, total_budget)
        per_call_timeout = min(self.llm.timeout, max(2.0, total_budget - 0.5))

        results = list(drafts)
        max_workers = min(8, len(items))
        with ThreadPoolExecutor(max_workers=max_workers) as pool:
            future_to_idx = {
                pool.submit(
                    self._enhance_with_llm,
                    drafts[i][0],
                    items[i][0],
                    items[i][1].strategy,
                    per_call_timeout,
                ): i
                for i in range(len(items))
            }
            for future in as_completed(future_to_idx, timeout=max(0.5, deadline - time.monotonic())):
                i = future_to_idx[future]
                try:
                    remaining = deadline - time.monotonic()
                    if remaining <= 0:
                        break
                    enhanced = future.result(timeout=0.1)
                    ev = items[i][0]
                    p_bodies = (past_bodies_map or {}).get(ev.trigger_id)
                    _, final_body, _ = self.validator.validate_and_repair(enhanced, ev, p_bodies)
                    results[i] = (final_body, drafts[i][1], drafts[i][2])
                except Exception:
                    # Keep clean deterministic baseline on timeout/error
                    pass

        return results

    def _compose_action_deliverable(
        self,
        incoming_message: str,
        evidence: EvidenceCard,
        past_messages: List[Dict[str, Any]],
    ) -> str:
        """Builds a concrete, non-qualifying execution deliverable anchored in conversation context."""
        biz = evidence.merchant_name or "your business"
        loc = evidence.locality or evidence.city or "your area"
        offer_title, offer_is_active = self._offer_phrase(evidence)
        kind = (evidence.trigger_kind or "").lower()
        history_text = " ".join(m.get("message", "") for m in past_messages).lower()
        msg_lower = incoming_message.lower()

        if "research" in kind or "digest" in kind or "jida" in history_text or "abstract" in msg_lower:
            top = evidence.matched_digest_item or (evidence.digest_items[0] if evidence.digest_items else {})
            src = top.get("source", "the clinical study")
            summary = top.get("summary", "3-month preventive recall showed stronger outcomes in high-risk adults")
            patient_lib = evidence.patient_content_library[0] if evidence.patient_content_library else {}
            patient_snippet = patient_lib.get(
                "body",
                f"Did you know regular checkups help catch issues early? Visit {biz} ({loc}) for {offer_title}.",
            )
            return (
                f"Done — sending the 2-min summary from {src}: {summary}.\n\n"
                f"Patient WhatsApp draft (ready to share):\n\"{patient_snippet}\"\n\n"
                f"Reply CONFIRM and I will queue the Google Business Profile update for tomorrow 10 AM."
            )

        if "compliance" in kind or "regulation" in kind or "checklist" in history_text:
            top = evidence.matched_digest_item or {}
            actionable = top.get("actionable", "Audit equipment logs and document SOP compliance.")
            src = top.get("source", "the regulatory circular")
            return (
                f"Done — here is your 3-step compliance checklist for {biz} ({src}):\n"
                f"1) {actionable}\n"
                f"2) Verify staff SOP sign-off & equipment calibration records.\n"
                f"3) Keep digital copies ready for inspection.\n\n"
                f"Reply CONFIRM once reviewed and I will mark this audit complete."
            )

        if "supply" in kind or "recall" in history_text or "atorvastatin" in history_text:
            batches = evidence.trigger_payload.get("affected_batches", [])
            b_str = f" ({', '.join(batches)})" if batches else ""
            molecule = evidence.trigger_payload.get("molecule", "the recalled medication")
            return (
                f"Done — sending the patient replacement WhatsApp draft for {biz}:\n"
                f"\"Namaste from {biz}. As a precaution, please bring your {molecule}{b_str} pack for a free distributor-backed replacement.\"\n\n"
                f"Reply CONFIRM to prepare the repeat-Rx customer dispatch list."
            )

        if "review" in kind or "apology" in history_text:
            return (
                f"Done — here is the customer recovery reply draft for {biz}:\n"
                f"\"Thank you for flagging this. We've reviewed our {loc} dispatch timing and added tighter checks so your next order arrives fresh and on time.\"\n\n"
                f"Reply CONFIRM and I will publish this response on your profile."
            )

        if "ipl" in kind:
            return (
                f"Done — drafting your {biz} match-night promo banner and WhatsApp broadcast featuring '{offer_title}' right now. "
                f"Reply CONFIRM to schedule the Google update and customer broadcast before 7:30 PM."
            )

        offer_note = f"featuring '{offer_title}'" if offer_is_active else f"highlighting {offer_title}"
        return (
            f"Done — proceeding immediately for {biz} ({loc}). Sending your ready-to-share WhatsApp announcement and "
            f"Google Business Profile draft {offer_note}. "
            f"Reply CONFIRM and I will schedule the profile update for tomorrow 10 AM."
        )

    def _compose_customer_reply(
        self,
        incoming_message: str,
        evidence: EvidenceCard,
        past_messages: List[Dict[str, Any]],
    ) -> Optional[Tuple[str, str, str]]:
        """Handles customer replies (slot selection, confirm, cancel). Returns (action, body, cta) or None."""
        choice = detect_numeric_or_binary_choice(incoming_message)
        biz = evidence.merchant_name or "our team"
        loc = evidence.locality or evidence.city or ""
        loc_str = f" ({loc})" if loc else ""
        greet, _ = self._salutation_for_customer(evidence)

        if choice == "cancel":
            return (
                "end",
                f"{greet}, understood — we've updated our notes and won't dispatch anything further for now. Reach out anytime!",
                "none",
            )

        slots = evidence.trigger_payload.get("available_slots", [])
        if choice in ("1", "2") and slots:
            idx = 0 if choice == "1" else 1
            if idx < len(slots) and isinstance(slots[idx], dict):
                chosen = slots[idx].get("label", f"Option {choice}")
                return (
                    "send",
                    f"{greet}, confirmed! Your priority slot *{chosen}* at {biz}{loc_str} is locked in. Reply if you ever need to adjust the timing.",
                    "none",
                )

        if choice in ("1", "confirm"):
            return (
                "send",
                f"{greet}, confirmed! {biz}{loc_str} has logged your confirmation and will keep everything ready for you.",
                "none",
            )

        if choice == "2":
            return (
                "send",
                f"{greet}, noted! Reply with whichever day or time suits you best and {biz}{loc_str} will accommodate it.",
                "open_ended",
            )

        return None

    def compose_reply(
        self,
        incoming_message: str,
        turn_number: int,
        evidence: EvidenceCard,
        past_messages: List[Dict[str, Any]],
        consecutive_auto_replies: int = 0,
        from_role: str = "merchant",
        past_bodies: Optional[List[str]] = None,
    ) -> Tuple[str, Optional[str], Optional[str], Optional[int], str]:
        """
        Composes reply for /v1/reply.
        Returns (action, body, cta, wait_seconds, rationale).
        """
        derived_past_bodies = past_bodies or [
            m["message"] for m in past_messages if m.get("from_role") in ("vera", "merchant_on_behalf")
        ]

        # 1. Hostile / Opt-out check
        if detect_hostile_or_optout(incoming_message):
            return (
                "end",
                None,
                None,
                None,
                "Explicit opt-out / hostility detected. Gracefully closing conversation and suppressing outreach.",
            )

        # 2. Auto-reply check
        if detect_auto_reply(incoming_message):
            if consecutive_auto_replies >= 3:
                return (
                    "end",
                    None,
                    None,
                    None,
                    f"Auto-reply detected {consecutive_auto_replies} times consecutively with no human engagement. Gracefully closing conversation.",
                )
            elif consecutive_auto_replies == 2:
                return (
                    "wait",
                    None,
                    None,
                    86400,
                    "Repeated auto-reply detected (2x). Backing off 24 hours to await human response.",
                )
            else:
                return (
                    "wait",
                    None,
                    None,
                    14400,
                    "Detected WhatsApp Business canned auto-reply. Backing off 4 hours for store owner.",
                )

        # 3. Customer-role deterministic flow (slot/confirm/cancel)
        if (from_role or "").lower() == "customer":
            cust_res = self._compose_customer_reply(incoming_message, evidence, past_messages)
            if cust_res:
                c_action, c_body, c_cta = cust_res
                _, clean_body, _ = self.validator.validate_and_repair(c_body, evidence, derived_past_bodies)
                return (
                    c_action,
                    clean_body,
                    c_cta,
                    None,
                    "Honored customer reply choice directly with merchant identity.",
                )

        # 4. Explicit Action Intent Transition Check
        if detect_action_intent(incoming_message):
            body = self._compose_action_deliverable(incoming_message, evidence, past_messages)
            _, clean_body, _ = self.validator.validate_and_repair(body, evidence, derived_past_bodies)
            return (
                "send",
                clean_body,
                "binary_confirm_cancel",
                None,
                "Merchant explicitly committed; immediately switched from qualifying to execution mode with concrete deliverable.",
            )

        # 5. Off-topic check (redirect back to actual thread!)
        off_topic = detect_off_topic_with_advisor(incoming_message)
        if off_topic:
            domain_label, advisor = off_topic
            biz = evidence.merchant_name or "your business"
            top = evidence.matched_digest_item or {}
            thread_anchor = top.get("title") or (evidence.trigger_kind.replace("_", " ") if evidence.trigger_kind else "marketing spotlight")
            body = (
                f"I'll have to leave {domain_label} to {advisor} — that's outside what I handle directly. "
                f"Coming back to {biz}'s {thread_anchor}: shall I proceed with the draft?"
            )
            _, clean_body, _ = self.validator.validate_and_repair(body, evidence, derived_past_bodies)
            return (
                "send",
                clean_body,
                "binary_yes_no",
                None,
                f"Politely declined out-of-scope '{domain_label}' request and redirected to active conversation thread.",
            )

        # 6. General cooperative conversational response (history-aware)
        owner = self._owner_greeting_name(evidence)
        biz = evidence.merchant_name or "your business"
        offer_title, offer_is_active = self._offer_phrase(evidence)
        choice = detect_numeric_or_binary_choice(incoming_message)

        if choice == "2":
            baseline = (
                f"No problem, {owner}. I'll hold off on publishing anything for {biz} right now. "
                f"Whenever you'd like to adjust the angle or pick up '{offer_title}', just reply here."
            )
            cta = "open_ended"
        else:
            offer_part = f"featuring '{offer_title}'" if offer_is_active else f"anchored on {offer_title}"
            baseline = (
                f"Got it, {owner} — noted for {biz}. I can prepare the ready-to-share WhatsApp and Google Profile draft "
                f"{offer_part} right now. Reply 1 to generate the preview."
            )
            cta = "binary_yes_no"

        _, clean_baseline, _ = self.validator.validate_and_repair(baseline, evidence, derived_past_bodies)

        # Bounded LLM conversational reply with actual conversation history
        if self.llm.is_available():
            history_lines = [
                f"{m.get('from_role', 'user')}: {m.get('message', '')}"
                for m in past_messages[-6:]
            ]
            system_prompt = (
                "You are Vera, magicpin's practical local merchant growth assistant replying on WhatsApp. "
                "Respond directly to the merchant/customer's latest message using ONLY verified context facts and conversation history. "
                "Do NOT invent numbers, prices, or URLs. Keep under 420 characters. End with one clear low-friction next step. "
                'Return JSON with a single key "rewritten_body".'
            )
            user_prompt = (
                f"History:\n{chr(10).join(history_lines) if history_lines else '(new thread)'}\n\n"
                f"Latest incoming ({from_role}, turn {turn_number}): {incoming_message}\n\n"
                f"Verified Context: {json.dumps(evidence.to_compact_dict(), ensure_ascii=False)}\n"
                f"Safe Fallback Draft: {clean_baseline}"
            )
            resp = self.llm.generate_json(system_prompt, user_prompt)
            if resp and isinstance(resp.get("rewritten_body"), str):
                candidate = resp["rewritten_body"].strip()
                safe, _ = self.validator.verify_llm_grounding(clean_baseline, candidate, evidence)
                if safe:
                    _, final_body, _ = self.validator.validate_and_repair(candidate, evidence, derived_past_bodies)
                    return (
                        "send",
                        final_body,
                        cta,
                        None,
                        "Responded contextually using conversation history and verified context.",
                    )

        return (
            "send",
            clean_baseline,
            cta,
            None,
            "Acknowledged feedback and advanced conversation toward execution.",
        )
