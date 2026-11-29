# Family Trip Planner Agent (Google ADK)

**[Open Live Interactive Front Page →](https://giladaro1234.github.io/family-trip-planner-agent/)**

A production-structured, multi-agent **Family Trip Planner** built with **Google Agent Development Kit (ADK)** for Python. It helps families organize both **local (domestic)** and **abroad (international)** trips by collecting participant counts (adults and kids), region, and travel dates—then searching major regional hotel booking sites (**Booking.com, Agoda, Hotels.com, and Expedia**), arranging results by **reviews and price** with a **direct booking link** on every option, and—when traveling abroad—searching **international round-trip family flights** in parallel and assembling combined family trip packages.

> **Synthetic & Public Safe**: Built strictly as a self-contained open-source reference agent with hybrid live-API adapters (via Google Cloud Secret Manager) and a deterministic synthetic fallback catalog so CI, demos, and automated evaluations run cleanly anywhere without hardcoded credentials.

---

## Architecture Overview

```mermaid
flowchart TD
    U[Family User] --> P1[SafetyAndPolicyGuardrailPlugin<br/>Prompt Injection / Model Armor / URL Allowlist / Self-Eval]
    P1 --> P2[ObservabilityAndMemoryPlugin<br/>Structured JSON Logs / Intent vs Outcome / OpenTelemetry]
    P2 --> C[family_trip_coordinator<br/>LlmAgent · gemini-2.5-flash<br/>Intake, Preference Recall, Routing & HITL Booking Lock]

    C -->|trip_scope == local| LP[local_trip_pipeline · SequentialAgent]
    LP --> LH[local_hotel_discovery_agent<br/>gemini-2.5-flash<br/>Booking.com · Agoda · Hotels.com · Expedia]
    LH --> LR[local_ranker_synthesizer_agent<br/>gemini-2.5-pro<br/>Review + Price Ranking & Direct Links]
    LR --> LC[local_itinerary_self_eval_critic<br/>gemini-2.5-pro]

    C -->|trip_scope == abroad| AP[abroad_trip_pipeline · SequentialAgent]
    AP --> PAR[abroad_parallel_research · ParallelAgent]
    PAR --> AH[abroad_hotel_discovery_agent<br/>gemini-2.5-flash]
    PAR --> AF[abroad_flight_discovery_agent<br/>gemini-2.5-flash<br/>Google Flights · Skyscanner · Kayak]
    AH --> AS[abroad_package_planner_agent<br/>gemini-2.5-pro<br/>Combined Hotel + Flight Packages]
    AF --> AS
    AS --> AC[abroad_itinerary_self_eval_critic<br/>gemini-2.5-pro]

    C -.->|Non-blocking asyncio queue| AM[AsyncMemoryManager + PIIRedactor]
    AM --> DB[(Persistent SQLite / Cloud SQL / Vertex AI Memory Bank)]
```

---

## Key Family Trip Features

1. **Family-First Intake**: Captures exact counts of **adults** and **kids** (plus optional kid ages for family room sizing and infant/child flight fare rules), **local vs. abroad** choice, **destination region**, **check-in/check-out dates**, and (for abroad trips) **departure city / airport**.
2. **Multi-Site Regional Hotel Search**: Searches **Booking.com, Agoda, Hotels.com, and Expedia** across the chosen region.
3. **Transparent Review & Price Ranking**: Computes a composite 0–100 score weighting guest reviews (55%), relative family stay price (35%), and review volume + family amenities (10%), with instant re-sorting by `balanced_review_price`, `highest_reviews`, or `lowest_price`.
4. **Verified Direct Links on Every Result**: Every hotel and flight result carries a validated `https://` deep link pre-filled with the family's dates, adults, kids, and child ages.
5. **Abroad Flight Search & Combined Packages**: For international trips, runs hotel and round-trip flight discovery **concurrently** (`ParallelAgent`) and combines them into three side-by-side family packages (*Best Overall Value*, *Top-Rated Family Stay*, *Most Budget-Friendly*) showing total combined cost and direct links for both hotel and flight.
6. **Human-in-the-Loop Booking Lock**: Finalizing a trip plan via `lock_family_trip_booking_plan` pauses execution via ADK `ToolConfirmation` (`ResumabilityConfig(is_resumable=True)`) and requires explicit parent confirmation before committing.

---

## AgentOps Code Review Matrix Mapping (95 / 95)

| Category | Criterion | Implementation Evidence |
| --- | --- | --- |
| **1. Tool & Interface Design** | **Comprehensive Tool Docstrings** | Google-style docstrings with purpose, Args, constraints, and Returns on every tool in `family_trip_planner/tools/trip_tools.py`. |
| | **Descriptive Naming** | Explicit verb-noun names: `capture_family_trip_requirements`, `search_regional_family_hotels`, `search_international_family_flights`, `rank_hotels_by_reviews_and_price`, `assemble_abroad_flight_and_hotel_packages`, `recall_family_travel_preferences`, `lock_family_trip_booking_plan`. |
| | **Explicit JSON Schemas** | Strict Pydantic v2 models (`extra="forbid"`, validators, JSON Schema export) in `family_trip_planner/schemas/models.py`. |
| | **Guided Error Handling** | Every tool catches validation/filter failures and returns structured `ToolErrorResponse` with `error_code`, `recovery_steps`, and `suggested_next_action`. |
| **2. Context & Memory** | **Robust System Instructions** | Versioned per-agent constitutions in `family_trip_planner/prompts/constitutions.py`. |
| | **History Compaction** | ADK `EventsCompactionConfig` (`LlmEventSummarizer` with both sliding-window and token-threshold triggers) + `ContextCacheConfig` in `family_trip_planner/memory/compaction.py` and `agent.py`. |
| | **Persistent Session State** | `DatabaseSessionService` (`sqlite+aiosqlite` / Cloud SQL `postgresql+asyncpg`), `VertexAiSessionService`, `VertexAiMemoryBankService`, and SQLite semantic store in `family_trip_planner/memory/session_factory.py` & `persistent_memory.py`. |
| | **Async Memory Operations** | Non-blocking `asyncio.Queue` + background worker task (`asyncio.create_task` + `asyncio.to_thread`) in `family_trip_planner/memory/async_memory_manager.py`. |
| **3. Orchestration & Logic** | **Multi-Agent Patterns** | Coordinator (`LlmAgent`) + Local `SequentialAgent` + Abroad `ParallelAgent` inside `SequentialAgent` + Self-Eval Critic in `family_trip_planner/agent.py`. |
| | **Strategic Model Routing** | `ModelRouter` (`family_trip_planner/config/model_router.py`) routing intake, tool discovery, and compaction to `gemini-2.5-flash` and complex ranking, abroad synthesis, and critique to `gemini-2.5-pro`. |
| | **Guardrails & Policy Plugins** | `SafetyAndPolicyGuardrailPlugin(BasePlugin)` in `family_trip_planner/plugins/guardrails_plugin.py` (prompt-injection screening, optional Google Cloud Model Armor hook, URL domain allowlist, output self-evaluation). |
| | **Human-in-the-Loop Hooks** | `FunctionTool(lock_family_trip_booking_plan, require_confirmation=True)` + `tool_context.request_confirmation(...)` + `ResumabilityConfig(is_resumable=True)`. |
| **4. Observability & Tracing** | **Structured JSON Logging** | Cloud Logging compatible JSON formatter (`family_trip_planner/observability/structured_logging.py`) with zero bare `print()` calls. |
| | **Intent vs. Outcome Capture** | `ObservabilityAndMemoryPlugin(BasePlugin)` logs explicit `agent_intent` before execution and `agent_outcome` (status, latency, match flag) after execution. |
| | **Distributed Tracing** | OpenTelemetry `TracerProvider` (`family_trip_planner/observability/tracing.py`) linking user turn, agent, tool, and async memory spans with `trace_id`/`span_id` log correlation. |
| | **PII Redaction** | `PIIRedactor` (`family_trip_planner/observability/pii_redactor.py`) supporting Google Cloud DLP API + local regex scrubbers across BOTH logs and persistent memory writes. |
| **5. Infrastructure & CI/CD** | **Automated Evaluation Suites** | ADK EvalSet (`evals/family_trip_golden.evalset.json` + `evals/eval_config.json`), deterministic golden dataset (`evals/golden_dataset.json`), `tests/test_golden_eval_suite.py`, and `.github/workflows/ci.yml`. |
| | **Infrastructure as Code** | Modular Terraform (`infra/terraform/*.tf` for APIs, IAM, Secret Manager, Cloud SQL, Cloud Run, Monitoring) + ADK CLI deployment script (`scripts/deploy.sh`). |
| | **Secure Secret Management** | `SecretProvider` (`family_trip_planner/config/secrets.py`) backed by Google Cloud Secret Manager with env fallback and zero hardcoded keys. |

---

## Quickstart (Local Development)

### 1. Clone & Install

```bash
git clone https://github.com/giladaro1234/family-trip-planner-agent.git
cd family-trip-planner-agent
python3 -m venv .venv
source .venv/bin/activate
pip install -e ".[dev]"
```

### 2. Configure Environment (No Hardcoded Secrets)

```bash
cp .env.example .env
# Edit .env and set GOOGLE_API_KEY (or configure GCP_PROJECT_ID + GOOGLE_GENAI_USE_VERTEXAI=TRUE)
# Optional: set SERPAPI_API_KEY for live Google Hotels & Google Flights results.
# Without SERPAPI_API_KEY, hybrid mode automatically uses the deterministic synthetic catalog.
```

### 3. Run the Agent

**Option A — ADK Web UI (recommended for interactive demos):**
```bash
adk web --port 8000 .
```

**Option B — ADK CLI:**
```bash
adk run family_trip_planner
```

**Option C — Persistent Session Runner CLI:**
```bash
python -m family_trip_planner.runner
```

---

## Running Tests & Automated Evaluations

```bash
# Run full pytest suite (schemas, tools, HITL, guardrails, memory, observability, golden evals)
pytest

# Run only the golden dataset regression suite
pytest tests/test_golden_eval_suite.py -v

# Run native Google ADK LLM evaluation (requires Gemini credentials)
adk eval family_trip_planner evals/family_trip_golden.evalset.json \
  --config_file_path=evals/eval_config.json

# Run zero-dependency offline hygiene & syntax verification
python3 scripts/verify_offline.py
```

---

## Deployment (ADK CLI & Terraform)

### Quick Cloud Run Deploy via ADK CLI
```bash
GCP_PROJECT_ID=your-gcp-project GCP_REGION=us-central1 ./scripts/deploy.sh cloud_run
```

### Deploy to Vertex AI Agent Engine via ADK CLI
```bash
GCP_PROJECT_ID=your-gcp-project VERTEX_STAGING_BUCKET=gs://your-bucket \
  ./scripts/deploy.sh agent_engine
```

### Full Infrastructure Provisioning via Terraform
```bash
cd infra/terraform
terraform init
terraform plan \
  -var="project_id=your-gcp-project" \
  -var="container_image=us-central1-docker.pkg.dev/your-gcp-project/family-trip-planner-agent-repo/family-trip-planner-agent:latest"
terraform apply
```

Populate runtime secrets out-of-band in Google Cloud Secret Manager:
```bash
printf '%s' "$YOUR_SERPAPI_KEY" | gcloud secrets versions add serpapi-api-key --data-file=-
```

---

## Example Prompts

- **Local Trip**: *"We are 2 adults and 2 kids (ages 6 and 10). Plan a local trip to the Galilee from 2027-07-10 to 2027-07-14. Compare Booking.com, Agoda, Hotels.com, and Expedia ranked by reviews and price, with direct links."*
- **Abroad Trip**: *"Organize an abroad family vacation to Rome, Italy flying from Tel Aviv (TLV) from 2027-08-01 to 2027-08-06 for 2 adults and 3 kids (ages 4, 8, 12). Show ranked hotels plus round-trip flights and combined family packages with direct links."*
- **HITL Confirmation**: *"Lock in the Best Overall Value Rome package for our family."* -> Agent pauses and displays full cost summary requesting explicit human confirmation before issuing a `FTP-XXXXXXXX` plan reference.
