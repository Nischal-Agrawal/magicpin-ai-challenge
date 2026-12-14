# Vera Merchant AI Assistant (v2.0 — Hybrid EWSA Engine)

> **Submission Artifact**: The required `submission.jsonl` containing the 30 canonical evaluation pairs is located in the root of this repository.

## Why This Architecture Stands Out

Most challenge entries stuff raw context JSON into a single LLM prompt and hope for the best. **This system uses a mathematically grounded, provenance-verified Hybrid EWSA (Evidence-Weighted Signal Arbitration) architecture designed for production reliability, strict factual grounding, and sub-10s SLA execution.**

### 1. Multi-Factor EWSA Arbitration (Beyond Single-Trigger Dispatch)
Instead of blindly emitting every trigger in list order, `/v1/tick`:
- Normalizes all 4 context layers (`category`, `merchant`, `customer`, `trigger`) into a lossless `EvidenceCard` including peer benchmarks (`views_vs_peer_pct`, `calls_vs_peer_pct`, `ctr_30d` vs `peer_avg_ctr`), review themes, seasonal beats, and customer relationship signals.
- Scores and ranks all candidate triggers using `calculate_ewsa_score` (urgency, performance need, evidence strength, low-friction CTA fit, customer relevance).
- Enforces **per-merchant and per-customer outreach deduplication** per tick so merchants never get spammed (while allowing urgent `urgency >= 4` compliance/safety alerts through).

### 2. Zero-Fabrication Grounded Composition
- **No Invented Offers or Placeholder Numbers**: When a merchant has `offers: []`, the engine never invents fake active offers — it explicitly suggests a category-verified benchmark offer from `category.offer_catalog` or anchors on real merchant/peer telemetry (`views`, `calls`, `CTR`, `trend_signals`).
- **Category-Authentic Voice Routing**: Dynamically adapts tone, vocabulary, and customer retention logic across `dentists` (clinical peer), `salons` (warm practical), `restaurants` (operator-to-operator, including contrarian weekend `-12%` vs weeknight `+18%` IPL logic), `gyms` (no-shame coach), and `pharmacies` (neighborhood pharmacist + senior-citizen/family channel respect).
- **Customer Language & Channel Awareness**: Honors `hi`, `hi-en mix`, `te-en mix`, `ta-en mix`, `kn-en mix`, parent/son channels, and preferred time slots.

### 3. Bounded Parallel LLM Copywriter + Numeric Hallucination Gate
- **Concurrent Tick Polishing**: When an LLM provider key is configured (`OPENAI_API_KEY`, `OPENROUTER_API_KEY`, `GROQ_API_KEY`, or `GEMINI_API_KEY` — auto-detected by key prefix), `/v1/tick` polishes selected actions concurrently via `ThreadPoolExecutor` under a strict global latency budget (`7.0s`), guaranteeing response inside the `10s` SLA.
- **Strict `GroundingValidator` Gate (`app/validator.py`)**:
  1. Strips any URLs (prohibited on WhatsApp).
  2. Sanitizes category taboo words (including parenthetical rules like `FDA-approved (...)`).
  3. Blocks internal engineering jargon leaks.
  4. **Numeric Hallucination Audit (`verify_llm_grounding`)**: Extracts every number/percentage/rupee figure in the LLM output and verifies it against the `EvidenceCard` and baseline draft — automatically rejecting any hallucinated stat and falling back to the verified deterministic draft.
  5. Enforces anti-repetition across conversation history (exact + >92% token-overlap detection).

### 4. Stateful Multi-Turn `/v1/reply` Engine
- **Auto-Reply Progression & Reset**: Tracks both per-conversation and per-merchant consecutive auto-replies (`wait 14400s` -> `wait 86400s` -> `end` on 3rd), and cleanly resets the merchant counter whenever real human engagement resumes.
- **Immediate Action-Intent Execution**: Detects commitment phrases (*"Ok let's do it"*, *"Yes please send the abstract"*) and delivers the concrete artifact (summary, patient WhatsApp draft, compliance checklist, batch recall notice) immediately with zero qualifying questions.
- **Customer Choice Handling**: Confirms exact reserved slots (`1`/`2`), `CONFIRM`, or `CANCEL` directly when `from_role == "customer"`.
- **Targeted Off-Topic Redirect**: Politely routes out-of-scope asks (GST/CA, loans, legal) to the appropriate specialist and brings the thread back to the exact active trigger/topic.
- **Graceful Hostile/Opt-Out Suppression**: Ends immediately and applies 30-day merchant suppression.

---

## Local Setup & Execution

### Prerequisites
- Python 3.10+
- `pip install -r requirements.txt`

### Running the Live Bot
```bash
# Optional: configure OPENAI_API_KEY or OPENROUTER_API_KEY in .env
uvicorn bot:app --host 0.0.0.0 --port 8080
```

### Running the Test Suite & Checks
```bash
pytest -v
python scripts/smoke_test.py
python scripts/generate_submission.py
```

### Simulating the Judge
```bash
python judge_simulator.py
```

---

## Deployment (Render)
Configured via `render.yaml` (`autoDeploy: true`, health check `/v1/healthz`, persistent SQLite WAL state):
1. Connect this repository to Render as a **Web Service**.
2. Set `OPENAI_API_KEY` or `OPENROUTER_API_KEY` (optional — deterministic fallback works seamlessly without a key).

*Built by Nischal Agrawal for the magicpin Vera AI Challenge.*
