# Daily-Log Reporter

Reusable, production-hardened **Google ADK (`google-adk`)** multi-agent work-intelligence engine and GitHub Action that turns any Markdown `Daily-Log` repository into:

1. **Human-readable Weekly & Monthly Markdown reports** committed directly back to the consuming `Daily-Log` repository (`summaries/reports/`), and
2. **An AES-256-GCM encrypted, interactive GitHub Pages dashboard** published from the consuming `Daily-Log` repository — keeping this agent repo 100% generic, stateless, and reusable.

---

## Production Agent Engineering Architecture

| Engineering Pillar | Implementation in `Daily-Log-Reporter` |
| :--- | :--- |
| **Tool & Interface Design** | Strict Pydantic v2 `output_schema` contracts + guided error-recovery ADK tools ([`tools.py`](./src/daily_log_reporter/tools.py)) returning actionable `error_code`, `recovery_hint`, and `valid_examples` instead of crashing the agent loop. |
| **Context & Memory** | Persistent SQLite **`DatabaseSessionService`** (`sqlite+aiosqlite`), ADK **`App`** with **`EventsCompactionConfig`** (`LlmEventSummarizer`) & **`ContextCacheConfig`**, plus **`SqliteMemoryService`** and asynchronous **`BackgroundMemoryConsolidator`** ([`memory_store.py`](./src/daily_log_reporter/memory_store.py)). |
| **Orchestration & Logic** | `SequentialAgent` → `ParallelAgent` specialist topology with **strategic multi-model routing** (`gemini-3.5-flash-lite` fast/compaction tier, `gemini-3.8-flash` analytical & escalated thinking synthesis tier in [`routing.py`](./src/daily_log_reporter/routing.py)), **`DailyLogGovernancePlugin`** prompt-injection & tool-allowlist guardrails ([`plugins.py`](./src/daily_log_reporter/plugins.py)), and **Human-in-the-Loop (HITL)** hooks (`tool_context.request_confirmation` + batch [`ReviewGate`](./src/daily_log_reporter/hitl.py)). |
| **Observability & Tracing** | Structured **JSON logging** with trace correlation, **OpenTelemetry** distributed spans (JSONL + optional OTLP export), **Intent-vs-Outcome** auditing across agents/tools/pipeline ([`observability.py`](./src/daily_log_reporter/observability.py)), and **active PII & credential redaction** across prompts, responses, logs, and spans ([`pii.py`](./src/daily_log_reporter/pii.py)). |
| **Infrastructure & CI/CD** | Automated **ADK EvalSet regression suite** ([`evals/`](./evals/run_evals.py)) enforced in CI, modular **Terraform IaC** ([`infra/terraform/`](./infra/terraform/README.md)) validated via `terraform validate`, and zero hardcoded secrets. |

```text
┌─────────────────────────────────────────────────────────────────────────┐
│  Daily-Log-Reporter (Reusable Agent Engine, Action & Terraform IaC)     │
│   • Deterministic Parser + Lifecycle Metrics (parser.py)                │
│   • Google ADK App:                                                     │
│       ├── Strategic Model Routing (Fast / Analysis / Synthesis tiers)   │
│       ├── EventsCompactionConfig + ContextCacheConfig + Resumability    │
│       ├── DailyLogGovernancePlugin (Guardrails, PII Redaction, OTEL)    │
│       ├── Persistent DatabaseSessionService (SQLite / SQLAlchemy)       │
│       └── SqliteMemoryService + Async BackgroundMemoryConsolidator      │
│   • Guided-Recovery & HITL Tools (tools.py) + Batch ReviewGate (hitl.py)│
│   • Automated Regression Evals (evals/) + Terraform (infra/terraform/)  │
└───────────────────────────────────▲─────────────────────────────────────┘
                                    │ workflow_call / uses (zero PAT needed!)
┌───────────────────────────────────┴─────────────────────────────────────┐
│  Your Private Daily-Log Repo (Data + Schedule + Published Reports)      │
│   • YYYY-MM-log.md, archive/, projects/                                 │
│   • .github/workflows/daily-log-reports.yml (thin scheduled caller)     │
│   • summaries/reports/                                                  │
│       ├── README.md                     (auto-updated index)            │
│       ├── YYYY-W##-weekly-report.md     (readable in VS Code / GitHub)  │
│       ├── YYYY-MM-monthly-report.md                                     │
│       └── data/reports.enc.json         (git-versioned encrypted cache) │
│   • GitHub Pages (deployed from _site_dist/, AES-256-GCM encrypted)     │
└─────────────────────────────────────────────────────────────────────────┘
```

---

## Example Reports

See [`examples/`](./examples/README.md) for a complete synthetic 3-week input log and generated Weekly & Monthly agent reports:

- **[Standalone Interactive HTML Report (GitHub Pages Preview)](./examples/example-report.html)** *(double-click to open directly in any browser — no server required)*
- **[Example Report Index](./examples/reports/README.md)**
- **[Monthly Report — November 2026](./examples/reports/2026-11-monthly-report.md)**
- **[Weekly Report — Week 47 (Nov 16–22, 2026)](./examples/reports/2026-W47-weekly-report.md)**
- **[Sample Input Log](./examples/sample-daily-log/2026-11-log.md)**

---

## Quick Start: Add to Any Daily-Log Repository

Because the workflow runs **inside your `Daily-Log` repository**, it uses GitHub's built-in `GITHUB_TOKEN` automatically — **no cross-repo Personal Access Token (PAT) is needed**.

### Option 1: Reusable Workflow (Recommended)

Create `.github/workflows/daily-log-reports.yml` in your `Daily-Log` repository:

```yaml
name: Weekly & Monthly Agent Reports

on:
  schedule:
    - cron: "0 23 * * 0"   # Weekly: Sundays at 23:00 UTC
    - cron: "0 6 1 * *"    # Monthly: 1st of month at 06:00 UTC
  workflow_dispatch:
    inputs:
      report_mode:
        type: choice
        default: auto
        options: [auto, weekly, monthly, monthly-current, monthly-previous, both, backfill_all]
      target_date:
        type: string
        default: ""
      approval_policy:
        type: choice
        default: auto
        options: [auto, strict]
      approve_hitl:
        type: boolean
        default: false
      deploy_pages:
        type: boolean
        default: true

permissions:
  contents: write
  pages: write
  id-token: write

jobs:
  reports:
    uses: kirbycp-g/Daily-Log-Reporter/.github/workflows/reusable-report.yml@main
    with:
      report_mode: >-
        ${{
          (github.event_name == 'schedule' && github.event.schedule == '0 6 1 * *' && 'monthly-previous')
          || (github.event_name == 'schedule' && 'both')
          || inputs.report_mode
          || 'auto'
        }}
      target_date: ${{ inputs.target_date || '' }}
      fast_model: gemini-3.5-flash-lite
      model: gemini-3.8-flash
      synthesis_model: gemini-3.8-flash
      approval_policy: ${{ inputs.approval_policy || 'auto' }}
      approve_hitl: ${{ inputs.approve_hitl || false }}
      deploy_pages: ${{ github.event_name != 'workflow_dispatch' || inputs.deploy_pages }}
    secrets:
      GEMINI_API_KEY: ${{ secrets.GEMINI_API_KEY }}
      REPORT_PASSPHRASE: ${{ secrets.REPORT_PASSPHRASE }}
```

### Option 2: Composite GitHub Action

```yaml
- uses: actions/checkout@v4
- uses: kirbycp-g/Daily-Log-Reporter@main
  with:
    log_dir: .
    report_mode: both
    fast_model: gemini-3.5-flash-lite
    model: gemini-3.8-flash
    synthesis_model: gemini-3.8-flash
    approval_policy: auto
    markdown_dir: summaries/reports
    archive_path: summaries/reports/data/reports.enc.json
    output_dir: _site_dist
    gemini_api_key: ${{ secrets.GEMINI_API_KEY }}
    report_passphrase: ${{ secrets.REPORT_PASSPHRASE }}
```

### Required Secrets & GitHub Pages Setup (in your `Daily-Log` repo)

Go to **`Daily-Log` → Settings → Secrets and variables → Actions** and add:

| Secret | Purpose |
| :--- | :--- |
| `GEMINI_API_KEY` | Google AI Studio / Gemini API key used by the Google ADK agents. |
| `REPORT_PASSPHRASE` | Strong passphrase used to AES-256-GCM encrypt the published GitHub Pages dashboard (`data/reports.enc.json`). |

Then enable GitHub Pages in **`Daily-Log` → Settings → Pages → Source: GitHub Actions** *(note: GitHub Pages on private repositories requires GitHub Pro, Team, or Enterprise; on GitHub Free, run with `deploy_pages: false` to still commit Markdown reports and the encrypted archive into `summaries/reports/`)*.

### Provisioning via Terraform IaC

See [`infra/terraform/README.md`](./infra/terraform/README.md) to provision GitHub Actions environments (with optional HITL deployment reviewers), model-routing variables, and optional Google Cloud Run + Secret Manager + Cloud Trace observability resources via Terraform.

---

## Privacy & Security Model

- **Zero plaintext on GitHub Pages**: `_site_dist/` contains ONLY static frontend assets (`index.html`, `styles.css`, `app.js`, `charts.js`, `crypto.js`) and `data/reports.enc.json` encrypted with **PBKDF2-HMAC-SHA256 (310,000 iterations) + AES-256-GCM**.
- **Automated leak guards**: Both `builder.py` and the reusable workflow fail the build if any plaintext `reports.json` or `.md` file appears inside `_site_dist/`.
- **Active PII & secret redaction**: `DailyLogGovernancePlugin` and `PIIRedactingLogFilter` scrub API keys, tokens, private keys, SSNs, Luhn-verified credit cards, emails, and phone numbers across prompts, LLM responses, JSON logs, and OpenTelemetry spans.
- **Browser-only decryption**: Passphrases are never sent over the network; decryption runs locally in-browser via native `window.crypto.subtle`, with a one-click **Lock** button.
- **Private Markdown stays private**: Human-readable `.md` reports are committed only to `summaries/reports/` inside your private `Daily-Log` repository, never uploaded to GitHub Pages.

---

## Local Development, Evaluations & Interactive ADK UI

```bash
python3.12 -m venv .venv
source .venv/bin/activate
pip install -e ".[dev]"

# 1. Run unit & integration tests
pytest -v

# 2. Run automated agent regression & safety evaluation suite
python evals/run_evals.py --strict --output eval_scorecard.json

# 3. Run offline report generation with persistent SQLite DBs & OpenTelemetry JSONL traces
daily-log-reporter generate \
  --log-repo examples/sample-daily-log \
  --mode backfill_all \
  --date 2026-11-22 \
  --passphrase "local-test-passphrase" \
  --session-db .adk/sessions.db \
  --memory-db .adk/memory.db \
  --trace-file .adk/traces.jsonl \
  --hitl-queue .adk/hitl_queue.json \
  --output-dir .local-preview/dist \
  --mock-llm

# 4. Launch interactive Google ADK Web UI (with guided tools, HITL confirmations & guardrails)
export GEMINI_API_KEY="your-gemini-key"
export DAILY_LOG_DIR="./examples/sample-daily-log"
adk web src
```

---

## Repository Structure

```text
Daily-Log-Reporter/
├── action.yml                          # Reusable Composite GitHub Action
├── pyproject.toml                      # Python package & dependencies (google-adk, sqlalchemy, otel)
├── .github/workflows/
│   ├── ci.yml                          # Pytest, automated agent evals & Terraform validate
│   └── reusable-report.yml             # Turnkey workflow_call pipeline for Daily-Log repos
├── src/daily_log_reporter/
│   ├── agent.py                        # ADK `root_agent` & `app` interactive entrypoints (`adk web`)
│   ├── builder.py                      # Archive merger, encrypted site bundler & leak guard
│   ├── cli.py                          # Structured-logging CLI (`generate`, `decrypt`)
│   ├── crypto.py                       # PBKDF2-SHA256 + AES-256-GCM encryption
│   ├── hitl.py                         # Batch/CI Human-in-the-Loop `ReviewGate`
│   ├── markdown_export.py              # Weekly/Monthly Markdown & index renderer
│   ├── memory_store.py                 # Persistent DatabaseSessionService, SqliteMemoryService & async consolidator
│   ├── observability.py                # Structured JSON logging, OpenTelemetry spans & Intent-vs-Outcome audit
│   ├── parser.py                       # Deterministic Daily-Log Markdown parser & lifecycle metrics
│   ├── periods.py                      # ISO week, calendar month, auto & backfill window resolver
│   ├── pii.py                          # Active PII & credential redaction engine
│   ├── pipeline.py                     # Google ADK App (ParallelAgent + SequentialAgent + compaction/caching)
│   ├── plugins.py                      # ADK `DailyLogGovernancePlugin` (guardrails, PII, OTEL, tool policy)
│   ├── routing.py                      # Strategic multi-model routing & complexity-based thinking escalation
│   ├── schemas.py                      # Strict Pydantic v2 structured output & report bundle contracts
│   └── tools.py                        # Guided error-recovery ADK tools & native HITL confirmation tool
├── site/                               # Zero-build Vanilla HTML/CSS/JS encrypted dashboard
│   ├── index.html
│   ├── styles.css
│   ├── crypto.js                       # Native Web Crypto API AES-256-GCM decryptor
│   ├── charts.js                       # Interactive SVG charts (trend, workstream, hourly, score ring)
│   └── app.js                          # Dashboard filters, search, triage & Daily-Log task export
├── evals/
│   ├── daily_log_reporter.evalset.json # Google ADK EvalSet golden regression cases
│   ├── eval_config.json                # Evaluation metric thresholds
│   └── run_evals.py                    # Automated evaluation runner (CI + optional --live-llm)
├── infra/terraform/                    # Terraform IaC (GitHub Pages HITL env, Actions vars/secrets, optional GCP)
├── examples/
│   ├── example-report.html             # Standalone double-clickable GitHub Pages preview
│   ├── generate_examples.py            # Reproducible synthetic example generator
│   ├── sample-daily-log/               # 100% synthetic 3-week input log
│   └── reports/                        # Generated Weekly/Monthly example Markdown reports & JSON bundle
└── tests/                              # Comprehensive pytest unit & integration suite
```
