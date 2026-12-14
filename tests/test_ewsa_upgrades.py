"""Comprehensive tests for EWSA upgrades: zero fabrication, category authenticity, LLM gate, and multi-turn replies."""

from fastapi.testclient import TestClient
from app.api import create_app
from app.arbitration import arbitrate
from app.composer import MessageComposer
from app.evidence import EvidenceCard, extract_evidence
from app.llm import LLMClient
from app.storage import Storage
from app.validator import GroundingValidator


def test_zero_fabrication_on_placeholder_triggers(tmp_path):
    storage = Storage(str(tmp_path / "test.db"))
    composer = MessageComposer(llm_client=LLMClient(enable_llm=False))

    category = {
        "slug": "restaurants",
        "voice": {"tone": "warm_busy_practical", "vocab_taboo": ["best food in city"]},
        "offer_catalog": [{"id": "res_003", "title": "Weekday Lunch Thali @ ₹149", "audience": "new_user"}],
        "peer_stats": {"avg_views_30d": 4800, "avg_calls_30d": 38, "avg_ctr": 0.025},
        "trend_signals": [{"query": "weekday lunch thali", "delta_yoy": 0.34}],
    }
    merchant = {
        "merchant_id": "m_rest_no_offers",
        "category_slug": "restaurants",
        "identity": {"name": "Mylari Cafe", "owner_first_name": "Suresh", "locality": "Indiranagar", "city": "Bangalore"},
        "performance": {"views": 5200, "calls": 44, "ctr": 0.031},
        "offers": [],
    }
    trigger = {
        "id": "trg_placeholder_comp",
        "scope": "merchant",
        "kind": "competitor_opened",
        "merchant_id": "m_rest_no_offers",
        "payload": {"placeholder": True, "metric_or_topic": "competitor_opened"},
        "urgency": 2,
    }

    card = extract_evidence(category, merchant, trigger)
    dec = arbitrate(card, storage)
    body, _, _ = composer.compose_proactive(card, dec)

    # Must NEVER fabricate clinic/1.3 km/8 April/Special Consultation
    assert "clinic" not in body.lower()
    assert "patient" not in body.lower()
    assert "1.3 km" not in body
    assert "8 April" not in body
    assert "Special Consultation" not in body
    # Must ground in verified restaurant data
    assert "Suresh" in body
    assert "Indiranagar" in body
    assert "5,200" in body or "34%" in body


def test_category_authentic_winback_no_gym_leak(tmp_path):
    storage = Storage(str(tmp_path / "test.db"))
    composer = MessageComposer(llm_client=LLMClient(enable_llm=False))

    category = {"slug": "dentists", "voice": {"tone": "peer_clinical"}}
    merchant = {
        "merchant_id": "m_dent",
        "category_slug": "dentists",
        "identity": {"name": "Asha Dental Care", "owner_first_name": "Dr. Asha", "locality": "Sector 17"},
        "offers": [],
    }
    customer = {
        "customer_id": "c_cust",
        "identity": {"name": "Reyansh", "language_pref": "en"},
        "relationship": {"last_visit": "2026-02-20", "visits_total": 3},
        "consent": {"opted_in_at": "2025-10-01", "scope": ["promotional_offers"]},
    }
    trigger = {
        "id": "trg_lapsed_dent",
        "scope": "customer",
        "kind": "customer_lapsed_soft",
        "merchant_id": "m_dent",
        "customer_id": "c_cust",
        "payload": {"placeholder": True},
    }

    card = extract_evidence(category, merchant, trigger, customer)
    dec = arbitrate(card, storage)
    body, _, _ = composer.compose_proactive(card, dec)

    assert "trainers" not in body.lower()
    assert "workout" not in body.lower()
    assert "Dr. Dr." not in body  # Avoid double Dr. prefix
    assert "Dr. Asha" in body
    assert "dental" in body.lower()


def test_ipl_weeknight_vs_weekend_contrarian_logic(tmp_path):
    storage = Storage(str(tmp_path / "test.db"))
    composer = MessageComposer(llm_client=LLMClient(enable_llm=False))
    merchant = {
        "merchant_id": "m_pizza",
        "category_slug": "restaurants",
        "identity": {"name": "SK Pizza", "owner_first_name": "Suresh", "locality": "Sant Nagar"},
        "offers": [{"id": "o1", "title": "Buy 1 Pizza Get 1 Free (Tue-Thu)", "status": "active"}],
    }
    weekend_trg = {
        "id": "trg_ipl_sat",
        "kind": "ipl_match_today",
        "merchant_id": "m_pizza",
        "payload": {"match": "DC vs MI", "is_weeknight": False},
    }
    weeknight_trg = {
        "id": "trg_ipl_tue",
        "kind": "ipl_match_today",
        "merchant_id": "m_pizza",
        "payload": {"match": "CSK vs RCB", "is_weeknight": True},
    }

    ev_sat = extract_evidence({"slug": "restaurants"}, merchant, weekend_trg)
    dec_sat = arbitrate(ev_sat, storage)
    assert dec_sat.action_type == "REFRAME"
    body_sat, _, _ = composer.compose_proactive(ev_sat, dec_sat)
    assert "-12%" in body_sat
    assert "delivery" in body_sat.lower()

    ev_tue = extract_evidence({"slug": "restaurants"}, merchant, weeknight_trg)
    dec_tue = arbitrate(ev_tue, storage)
    assert dec_tue.action_type == "ACT"
    body_tue, _, _ = composer.compose_proactive(ev_tue, dec_tue)
    assert "+18%" in body_tue
    assert "dine-in" in body_tue.lower()


def test_validator_blocks_llm_number_hallucination_and_jargon():
    ev = EvidenceCard(
        category_slug="dentists",
        merchant_id="m_001",
        trigger_id="trg_001",
        merchant_name="Dr. Meera's Dental Clinic",
        owner_name="Meera",
        vocab_taboo=["FDA-approved (use only when actually applicable)", "guaranteed"],
    )
    baseline = "Dr. Meera, JIDA Oct 2026 shows 38% lower caries across 2,100 patients. Reply 1 to draft."
    hallucinated = "Dr. Meera, JIDA Oct 2026 shows 92% lower caries across 9,999 patients! Check https://fake.com"
    safe, reason = GroundingValidator.verify_llm_grounding(baseline, hallucinated, ev)
    assert safe is False
    assert "URL" in reason or "numbers" in reason

    # Taboo parenthetical matching & internal jargon guard
    raw = "Our FDA-approved trigger_id plan is guaranteed for lapsed_soft patients."
    _, cleaned, _ = GroundingValidator.validate_and_repair(raw, ev)
    assert "fda-approved" not in cleaned.lower()
    assert "guaranteed" not in cleaned.lower()
    assert "trigger_id" not in cleaned.lower()
    assert "lapsed_soft" not in cleaned.lower()


def test_tick_per_merchant_dedup_and_customer_slot_reply(tmp_path):
    app = create_app(db_path=str(tmp_path / "tick_dedup.db"))
    client = TestClient(app)

    client.post("/v1/context", json={"scope": "category", "context_id": "dentists", "version": 1, "payload": {"slug": "dentists"}})
    client.post(
        "/v1/context",
        json={
            "scope": "merchant",
            "context_id": "m_001",
            "version": 1,
            "payload": {
                "merchant_id": "m_001",
                "category_slug": "dentists",
                "identity": {"name": "Meera Dental", "owner_first_name": "Meera", "locality": "Lajpat Nagar"},
                "offers": [{"id": "o1", "title": "Dental Cleaning @ ₹299", "status": "active"}],
            },
        },
    )
    # Two merchant-facing triggers for the same merchant (low urgency + medium urgency)
    client.post(
        "/v1/context",
        json={
            "scope": "trigger",
            "context_id": "trg_low",
            "version": 1,
            "payload": {"id": "trg_low", "scope": "merchant", "kind": "curious_ask_due", "merchant_id": "m_001", "urgency": 1, "suppression_key": "k1"},
        },
    )
    client.post(
        "/v1/context",
        json={
            "scope": "trigger",
            "context_id": "trg_med",
            "version": 1,
            "payload": {"id": "trg_med", "scope": "merchant", "kind": "perf_dip", "merchant_id": "m_001", "urgency": 3, "suppression_key": "k2", "payload": {"metric": "calls", "delta_pct": -0.4}},
        },
    )
    # Plus a customer-scoped recall trigger
    client.post(
        "/v1/context",
        json={
            "scope": "customer",
            "context_id": "c_priya",
            "version": 1,
            "payload": {
                "customer_id": "c_priya",
                "identity": {"name": "Priya", "language_pref": "en"},
                "consent": {"opted_in_at": "2026-01-01", "scope": ["recall_reminders"]},
            },
        },
    )
    client.post(
        "/v1/context",
        json={
            "scope": "trigger",
            "context_id": "trg_cust",
            "version": 1,
            "payload": {
                "id": "trg_cust",
                "scope": "customer",
                "kind": "recall_due",
                "merchant_id": "m_001",
                "customer_id": "c_priya",
                "urgency": 3,
                "suppression_key": "k_cust",
                "payload": {"available_slots": [{"label": "Wed 5 Nov, 6pm"}, {"label": "Thu 6 Nov, 5pm"}]},
            },
        },
    )

    resp = client.post("/v1/tick", json={"now": "2026-04-26T10:00:00Z", "available_triggers": ["trg_low", "trg_med", "trg_cust"]})
    assert resp.status_code == 200
    actions = resp.json()["actions"]
    # Should pick ONLY the higher-priority merchant trigger (trg_med) + the customer trigger (trg_cust)
    tids = [a["trigger_id"] for a in actions]
    assert "trg_med" in tids
    assert "trg_low" not in tids
    assert "trg_cust" in tids

    # Customer replies "1" -> should confirm exact slot "Wed 5 Nov, 6pm"
    cust_conv = next(a["conversation_id"] for a in actions if a["trigger_id"] == "trg_cust")
    r = client.post(
        "/v1/reply",
        json={
            "conversation_id": cust_conv,
            "merchant_id": "m_001",
            "customer_id": "c_priya",
            "from_role": "customer",
            "message": "1",
            "received_at": "2026-04-26T10:05:00Z",
            "turn_number": 2,
        },
    )
    assert r.status_code == 200
    assert r.json()["action"] == "send"
    assert "Wed 5 Nov, 6pm" in r.json()["body"]


def test_auto_reply_resets_after_human_engagement(tmp_path):
    app = create_app(db_path=str(tmp_path / "auto_reset.db"))
    client = TestClient(app)

    # 2 auto replies -> wait
    for i in range(1, 3):
        r = client.post(
            "/v1/reply",
            json={
                "conversation_id": "conv_reset",
                "merchant_id": "m_reset",
                "from_role": "merchant",
                "message": "Thank you for contacting us! Our team will respond shortly.",
                "received_at": "2026-04-26T10:00:00Z",
                "turn_number": i,
            },
        )
        assert r.json()["action"] == "wait"

    # Human engages -> resets merchant auto_reply counter
    r_human = client.post(
        "/v1/reply",
        json={
            "conversation_id": "conv_reset",
            "merchant_id": "m_reset",
            "from_role": "merchant",
            "message": "Yes please go ahead and send it.",
            "received_at": "2026-04-26T12:00:00Z",
            "turn_number": 3,
        },
    )
    assert r_human.json()["action"] == "send"

    # Subsequent auto-reply on a new conversation should start back at wait (14400), NOT immediately end
    r_after = client.post(
        "/v1/reply",
        json={
            "conversation_id": "conv_reset_2",
            "merchant_id": "m_reset",
            "from_role": "merchant",
            "message": "Thank you for contacting us! Our team will respond shortly.",
            "received_at": "2026-04-27T10:00:00Z",
            "turn_number": 1,
        },
    )
    assert r_after.json()["action"] == "wait"
    assert r_after.json()["wait_seconds"] == 14400
