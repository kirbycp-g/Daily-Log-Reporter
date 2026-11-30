# Daily-Log Reporter

Reusable **Google ADK (`google-adk`)** multi-agent work-intelligence engine and GitHub Action that turns any Markdown `Daily-Log` repository into:

1. **Human-readable Weekly & Monthly Markdown reports** committed directly back to the consuming `Daily-Log` repository (`summaries/reports/`), and
2. **An AES-256-GCM encrypted, interactive GitHub Pages dashboard** published from the consuming `Daily-Log` repository — keeping this agent repo 100% generic, stateless, and reusable.

---

## Architecture: Decoupled Agent vs. Reporting Repo

```text
┌─────────────────────────────────────────────────────────────────────────┐
│  Daily-Log-Reporter (This Repo — Reusable Agent & Action)              │
│   • Deterministic Daily-Log Markdown parser & lifecycle metrics         │
│   • Google ADK Multi-Agent Pipeline (ParallelAgent + SequentialAgent)   │
│   • Markdown report renderer + AES-256-GCM Web Crypto encryptor         │
│   • Interactive static dashboard template (site/)                       │
│   • Reusable GitHub Workflow (reusable-report.yml) & Composite Action   │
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

### Google ADK Multi-Agent Pipeline
1. **Deterministic Parser (`parser.py`)** computes exact completed/open task counts, chronological rollover age (`rollover_days`), `days_to_complete`, workstream breakdowns, hourly scratchpad rhythm, and `Active Projects Pipeline` staleness.
2. **`LogAnalysisSquad` (`ParallelAgent`)** runs three specialist `LlmAgent`s concurrently with strict Pydantic `output_schema`s:
   - **`WorkSummaryAgent`**: Executive narrative, workstream momentum, unlogged wins from `Progress & Scratchpad`, and pipeline drift alerts.
   - **`PatternAndImprovementAgent`**: Repeated manual tasks, chronic rollovers, root causes, and concrete automation/template/process proposals.
   - **`MissedOpportunitiesAgent`**: Forensic audit of scratchpad clues, blockers, unanswered questions, stakeholder approvals, and stale commitments.
3. **`ExecutiveSynthesizerAgent` (`SequentialAgent` final step)** synthesizes all specialist findings into a headline, 4-dimension Health Score (`0–100`), prioritized `P0`/`P1`/`P2` actions, and copy-ready 1-on-1 / standup talking points.

---

## Example Reports

See [`examples/`](./examples/README.md) for a complete synthetic 3-week input log and generated Weekly & Monthly agent reports:

- **[Standalone Interactive HTML Report (GitHub Pages Preview)](./examples/example-report.html)** *(double-click to open directly in any browser — no server required)*
- **[Example Report Index](./examples/reports/README.md)**
- **[Monthly Report — November 2026](./examples/reports/2026-11-monthly-report.md)**
- **[Weekly Report — Week 47 (Nov 16–22, 2026)](./examples/reports/2026-W47-weekly-report.md)**
- **[Sample Input Log](./examples/sample-daily-log/2026-11-log.md)**

Preview the interactive web dashboard locally with the example data in two commands (no API key required):

```bash
python examples/generate_examples.py --build-preview-site .local-preview/demo
python3 -m http.server 8080 --directory .local-preview/demo
```

---

## Quick Start: Add to Any Daily-Log Repository

Because the workflow runs **inside your `Daily-Log` repository**, it uses GitHub's built-in `GITHUB_TOKEN` automatically — **no cross-repo Personal Access Token (PAT) is needed**.

### Option 1: Reusable Workflow (Recommended)

Create `.github/workflows/daily-log-reports.yml` in your `Daily-Log` repository:

```yaml
name: Weekly & Monthly Daily-Log Reports

on:
  schedule:
    # Weekly: Sundays at 23:00 UTC
    - cron: "0 23 * * 0"
    # Monthly: 1st of every month at 06:00 UTC (finalizes previous completed month)
    - cron: "0 6 1 * *"
  workflow_dispatch:
    inputs:
      report_mode:
        description: "Reporting mode"
        type: choice
        default: auto
        options:
          - auto
          - weekly
          - monthly
          - monthly-current
          - monthly-previous
          - both
          - backfill_all
      target_date:
        description: "Optional reference date (YYYY-MM-DD)"
        type: string
        required: false
        default: ""
      force_regenerate:
        description: "Regenerate closed historical periods"
        type: boolean
        default: false
      deploy_pages:
        description: "Deploy encrypted interactive dashboard to GitHub Pages"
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
          github.event_name == 'schedule' && github.event.schedule == '0 6 1 * *' && 'monthly-previous'
          || github.event_name == 'schedule' && 'both'
          || inputs.report_mode
          || 'auto'
        }}
      target_date: ${{ inputs.target_date || '' }}
      force_regenerate: ${{ inputs.force_regenerate || false }}
      deploy_pages: ${{ github.event_name != 'workflow_dispatch' || inputs.deploy_pages }}
    secrets:
      GEMINI_API_KEY: ${{ secrets.GEMINI_API_KEY }}
      REPORT_PASSPHRASE: ${{ secrets.REPORT_PASSPHRASE }}
```

### Option 2: Composite GitHub Action (Custom Workflows)

```yaml
- uses: actions/checkout@v4
- uses: kirbycp-g/Daily-Log-Reporter@main
  with:
    log_dir: .
    report_mode: both
    markdown_dir: summaries/reports
    archive_path: summaries/reports/data/reports.enc.json
    output_dir: _site_dist
    gemini_api_key: ${{ secrets.GEMINI_API_KEY }}
    report_passphrase: ${{ secrets.REPORT_PASSPHRASE }}
```

### Required Secrets in Your `Daily-Log` Repo

Go to **`Daily-Log` → Settings → Secrets and variables → Actions** and add:

| Secret | Purpose |
| :--- | :--- |
| `GEMINI_API_KEY` | Google AI Studio / Gemini API key used by the Google ADK agents. |
| `REPORT_PASSPHRASE` | Strong passphrase used to AES-256-GCM encrypt the GitHub Pages dashboard (`data/reports.enc.json`). |

Then enable GitHub Pages in **`Daily-Log` → Settings → Pages → Source: GitHub Actions** *(note: GitHub Pages on private repositories requires GitHub Pro, Team, or Enterprise; on GitHub Free, set `deploy_pages: false` to still commit Markdown reports + encrypted archive into `summaries/reports/`)*.

---

## Privacy & Security Model

- **Zero plaintext on GitHub Pages**: `_site_dist/` contains ONLY static frontend assets (`index.html`, `styles.css`, `app.js`, `charts.js`, `crypto.js`) and `data/reports.enc.json` encrypted with **PBKDF2-HMAC-SHA256 (310,000 iterations) + AES-256-GCM**.
- **Automated leak guards**: Both `builder.py` and the CI workflow fail if any plaintext `reports.json` or `.md` file appears inside the GitHub Pages output directory.
- **Browser-only decryption**: Passphrases are never sent over the network; decryption runs locally via `window.crypto.subtle`, with a one-click **Lock** button in the header.
- **Private Markdown in your private repo**: Human-readable `.md` reports are written only to `summaries/reports/` inside your private `Daily-Log` repo, never to the Pages artifact.

---

## Local Development & Testing

```bash
python3.12 -m venv .venv
source .venv/bin/activate
pip install -e ".[dev]"
pytest -v
```

### Generate & Preview Locally
```bash
daily-log-reporter generate \
  --log-repo ../Daily-Log \
  --mode backfill_all \
  --passphrase "local-test-passphrase" \
  --markdown-dir .local-preview/markdown \
  --output-dir .local-preview/dist \
  --mock-llm

python3 -m http.server 8080 --directory .local-preview/dist
# Open http://localhost:8080 and unlock with "local-test-passphrase"
```

### Interactive ADK Exploration (`adk web`)
```bash
export GEMINI_API_KEY="your-gemini-key"
export DAILY_LOG_DIR="../Daily-Log"
adk web src
```
