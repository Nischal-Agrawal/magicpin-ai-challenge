"""FastAPI Application exposing the Vera Bot API Contract."""

import time
import uuid
from datetime import datetime, timezone
from typing import List, Optional, Tuple
from fastapi import FastAPI, status
from fastapi.responses import JSONResponse

from app.arbitration import ArbitrationDecision, arbitrate
from app.composer import MessageComposer
from app.config import settings
from app.context_store import ContextStore
from app.conversation import ConversationManager
from app.evidence import EvidenceCard, extract_evidence
from app.models import (
    ActionItem,
    ContextPushRequest,
    HealthzResponse,
    MetadataResponse,
    ReplyRequest,
    ReplyResponse,
    TeardownResponse,
    TickRequest,
    TickResponse,
)
from app.policies import detect_auto_reply, detect_hostile_or_optout
from app.storage import Storage

START_TIME = time.time()


def _make_conversation_id(merch_id: str, trg: dict, evidence: EvidenceCard) -> str:
    short_m = "_".join(merch_id.split("_")[:2]) if "_" in merch_id else merch_id[:12]
    kind_tok = (evidence.trigger_kind or "nudge").split("_")[0][:10]
    if evidence.customer_id:
        short_c = "_".join(evidence.customer_id.split("_")[:2])
        target = f"{short_c}_{kind_tok}"
    else:
        target = f"{short_m}_{kind_tok}"
    return f"conv_{target}_{uuid.uuid4().hex[:6]}"


def create_app(db_path: Optional[str] = None) -> FastAPI:
    app = FastAPI(title="Vera Merchant AI", version=settings.version)
    target_db = db_path or settings.db_path
    storage = Storage(target_db)
    context_store = ContextStore(storage)
    composer = MessageComposer()
    conversation_manager = ConversationManager(storage)

    @app.get("/v1/healthz", response_model=HealthzResponse)
    async def healthz():
        uptime = int(time.time() - START_TIME)
        counts = context_store.counts()
        return HealthzResponse(status="ok", uptime_seconds=uptime, contexts_loaded=counts)

    @app.get("/v1/metadata", response_model=MetadataResponse)
    async def metadata():
        return MetadataResponse(
            team_name=settings.team_name,
            team_members=settings.team_members,
            model=settings.model_name,
            approach=settings.approach_desc,
            contact_email=settings.contact_email,
            version=settings.version,
            submitted_at=settings.submitted_at,
        )

    @app.post("/v1/context")
    async def push_context(body: ContextPushRequest):
        if body.scope not in ("category", "merchant", "customer", "trigger"):
            return JSONResponse(
                status_code=status.HTTP_400_BAD_REQUEST,
                content={"accepted": False, "reason": "invalid_scope", "details": f"Unknown scope '{body.scope}'"},
            )

        accepted, reason_or_ack, cur_ver = context_store.push(
            scope=body.scope,
            context_id=body.context_id,
            version=body.version,
            payload=body.payload,
            delivered_at=body.delivered_at,
        )

        if not accepted:
            return JSONResponse(
                status_code=status.HTTP_409_CONFLICT,
                content={"accepted": False, "reason": "stale_version", "current_version": cur_ver},
            )

        return {
            "accepted": True,
            "ack_id": reason_or_ack,
            "stored_at": datetime.now(timezone.utc).isoformat(),
        }

    @app.post("/v1/tick", response_model=TickResponse)
    async def tick(body: TickRequest):
        # 1. Gather and arbitrate all available triggers first (true EWSA ranking)
        candidates: List[Tuple[float, str, dict, EvidenceCard, ArbitrationDecision]] = []

        for trg_id in body.available_triggers:
            trg = context_store.get("trigger", trg_id)
            if not trg:
                continue

            merch_id = trg.get("merchant_id")
            if not merch_id:
                continue

            merchant = context_store.get("merchant", merch_id)
            if not merchant:
                continue

            cat_slug = merchant.get("category_slug") or trg.get("payload", {}).get("category")
            category = context_store.get("category", cat_slug) if cat_slug else None

            cust_id = trg.get("customer_id")
            customer = context_store.get("customer", cust_id) if cust_id else None

            evidence = extract_evidence(category, merchant, trg, customer, now_iso=body.now)
            decision = arbitrate(evidence, storage, now_iso=body.now)
            if decision.action_type in ("SUPPRESS", "WAIT"):
                continue

            candidates.append((decision.urgency_score, trg_id, trg, evidence, decision))

        # 2. Sort highest EWSA score first, apply per-merchant / per-customer deduplication, cap at 20
        candidates.sort(key=lambda x: x[0], reverse=True)
        selected: List[Tuple[str, dict, EvidenceCard, ArbitrationDecision]] = []
        seen_merchant_outreach: set[str] = set()
        seen_customer_outreach: set[str] = set()
        seen_supp_keys: set[str] = set()

        for _, trg_id, trg, ev, dec in candidates:
            supp_key = trg.get("suppression_key") or f"{ev.trigger_kind}:{ev.merchant_id}"
            if supp_key in seen_supp_keys:
                continue

            if ev.customer_id:
                if ev.customer_id in seen_customer_outreach:
                    continue
                seen_customer_outreach.add(ev.customer_id)
            else:
                # Avoid spamming the same merchant with multiple merchant-facing nudges in one tick,
                # unless it is an urgent safety/compliance alert (urgency >= 4).
                if ev.merchant_id in seen_merchant_outreach and (ev.trigger_urgency or 1) < 4:
                    continue
                seen_merchant_outreach.add(ev.merchant_id)

            seen_supp_keys.add(supp_key)
            selected.append((trg_id, trg, ev, dec))
            if len(selected) >= 20:
                break

        if not selected:
            return TickResponse(actions=[])

        # 3. Compose all selected actions concurrently within strict tick SLA budget
        composed = composer.compose_proactive_batch([(ev, dec) for _, _, ev, dec in selected])

        actions: List[ActionItem] = []
        for (trg_id, trg, ev, dec), (body_text, template_params, cta) in zip(selected, composed):
            merch_id = ev.merchant_id
            cust_id = ev.customer_id
            conv_id = _make_conversation_id(merch_id, trg, ev)
            conversation_manager.get_or_create(conv_id, merch_id, cust_id, trg_id)

            send_as = "merchant_on_behalf" if (cust_id or trg.get("scope") == "customer") else "vera"

            conversation_manager.record_turn(
                conversation_id=conv_id,
                from_role=send_as,
                message=body_text,
                action="send",
                rationale=dec.rationale,
                cta=cta,
                timestamp=body.now,
            )

            supp_key = trg.get("suppression_key") or f"{ev.trigger_kind}:{merch_id}"
            storage.add_suppression(supp_key, trg.get("scope", "merchant"), merch_id, trg.get("expires_at"))

            actions.append(
                ActionItem(
                    conversation_id=conv_id,
                    merchant_id=merch_id,
                    customer_id=cust_id,
                    send_as=send_as,
                    trigger_id=trg_id,
                    template_name=dec.template_name,
                    template_params=template_params,
                    body=body_text,
                    cta=cta,
                    suppression_key=supp_key,
                    rationale=dec.rationale,
                )
            )

        return TickResponse(actions=actions)

    @app.post("/v1/reply", response_model=ReplyResponse)
    async def reply(body: ReplyRequest):
        conv = conversation_manager.get_or_create(body.conversation_id, body.merchant_id, body.customer_id)
        merch_id = body.merchant_id or conv.get("merchant_id")
        cust_id = body.customer_id or conv.get("customer_id")
        trg_id = conv.get("trigger_id")

        is_auto = detect_auto_reply(body.message)
        is_hostile = detect_hostile_or_optout(body.message)

        conv_auto_cnt, m_auto_cnt = conversation_manager.handle_reply_state(
            body.conversation_id, merch_id, body.from_role, body.message, is_auto, is_hostile
        )
        max_auto = max(conv_auto_cnt, m_auto_cnt)

        # Contexts for composition
        merchant = context_store.get("merchant", merch_id) if merch_id else None
        trigger = context_store.get("trigger", trg_id) if trg_id else None
        cat_slug = (
            (merchant.get("category_slug") if merchant else None)
            or (trigger.get("payload", {}).get("category") if trigger else None)
        )
        category = context_store.get("category", cat_slug) if cat_slug else None
        customer = context_store.get("customer", cust_id) if cust_id else None

        evidence = extract_evidence(category, merchant, trigger, customer, now_iso=body.received_at)
        past_msgs = storage.get_conversation_messages(body.conversation_id)
        past_bodies = conversation_manager.get_past_bodies(body.conversation_id)

        # Record inbound message
        conversation_manager.record_turn(
            conversation_id=body.conversation_id,
            from_role=body.from_role,
            message=body.message,
            timestamp=body.received_at,
        )

        action, reply_body, cta, wait_sec, rationale = composer.compose_reply(
            incoming_message=body.message,
            turn_number=body.turn_number,
            evidence=evidence,
            past_messages=past_msgs,
            consecutive_auto_replies=max_auto,
            from_role=body.from_role,
            past_bodies=past_bodies,
        )

        outbound_role = "merchant_on_behalf" if (cust_id or (body.from_role or "").lower() == "customer") else "vera"
        if reply_body or action != "send":
            conversation_manager.record_turn(
                conversation_id=body.conversation_id,
                from_role=outbound_role,
                message=reply_body or f"[{action}]",
                action=action,
                rationale=rationale,
                cta=cta,
                timestamp=body.received_at,
            )

        return ReplyResponse(
            action=action,
            body=reply_body,
            cta=cta,
            wait_seconds=wait_sec,
            rationale=rationale,
        )

    @app.post("/v1/teardown", response_model=TeardownResponse)
    async def teardown():
        cleared = context_store.clear()
        return TeardownResponse(status="wiped", contexts_cleared=cleared)

    return app


app = create_app()
