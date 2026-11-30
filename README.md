<h1 align="center">AI-Assisted College Admissions System Prototype</h1>

<p align="center"><strong>Turn application packets into evidence-backed dossiers for accountable human review.</strong><br/>A local research prototype built with Python, PostgreSQL, MinIO, Ollama, and Next.js.</p>

<p align="center">
  <a href="#what-it-does">Overview</a> ·
  <a href="#system-architecture">Architecture</a> ·
  <a href="#milestone-4-ingestion">Milestone 4 ingestion</a> ·
  <a href="#admissions-workspace">Workspace</a> ·
  <a href="#run-the-sample-workflow">Run the demo</a> ·
  <a href="#test-the-system">Testing</a> ·
  <a href="#detailed-documentation">Documentation</a>
</p>

![Three-stage workflow from ingesting applications to human review](docs/assets/readme-workflow.svg)

## What it does

The system accepts applicant CSV records and PDFs, checks packet completeness, and prepares advisory dossiers that reviewers can inspect alongside original documents. Ingestion and dossier generation are separate stages, with an explicit handoff of applicants ready for review.

| 1 · Intake | 2 · Dossier | 3 · Human review |
| --- | --- | --- |
| Link applicant records and PDFs, apply the manifest and Milestone 4 content checks, and record status and audit events. | Use permitted pages and retrieved policy text to draft sections with supporting evidence. | Inspect evidence, submit an advisory recommendation, and record an authorized final decision. |

> [!NOTE]
> The included applicants and documents are synthetic. The AI **never makes decision**. The prototype stores recommendations and final decisions only when explicitly submitted by an authenticated human reviewer with the required role.

**New here?** Follow the [sample workflow](#run-the-sample-workflow) to ingest `batch_03`, generate a dossier for `APP_22`, and open the review UI. The eight steps cover every required service and dependency.

## System architecture

```mermaid
flowchart LR
    B["Application CSV and PDFs<br/>batch_01 / batch_02 / batch_03"] --> I["Ingestion CLI or FastAPI + scheduler<br/>CSV and document linking"]
    S["College Board / ACT CSV<br/>optional score updates"] --> SI["Score delta ingestor"] --> G
    I --> Q["Milestone 4 untrusted-content guard"] --> G["Deterministic manifest gate<br/>policy/ingestion_rules.yaml"]
    G -->|applicant data, status, audit| DB[(PostgreSQL)]
    I -->|original PDFs| M[(MinIO)]
    G -->|ready-ID event file| E["Durable event consumer<br/>checkpoint + retry limit"]
    E --> A["Summarizing agent<br/>PyMuPDF + Qwen3-VL"]
    P["Policy text"] --> L["Policy loader<br/>nomic-embed-text"] --> V[(pgvector policy_chunks)]
    DB --> A
    M --> A
    V --> A
    A -->|dossier, run history, audit| DB
    DB --> U["Next.js admissions workspace"]
    M -->|original PDFs| U
    O["Ollama<br/>vision + embeddings + chat"]
    L --> O
    A <--> O
    U <--> O
    U --> H["Human reviewer<br/>recommendation + final decision"]
    H -->|authorized action + audit event| DB
```

1. **Ingestion** reads the batch CSV, upserts applicant fields, links PDFs by applicant ID, and archives raw files in MinIO. Baseline validation checks file size, PDF signatures, and required documents. The Milestone 4 build also inspects extractable PDF text and CSV fields before handoff. Unmatched documents are recorded as orphans.
2. **The manifest gate** applies [`policy/ingestion_rules.yaml`](policy/ingestion_rules.yaml). It routes complete packets to `READY_FOR_REVIEW`, missing documents to `AWAITING_MATERIALS`, missing required fields to `INCOMPLETE`, and validation errors to `ERROR`. The batch CLI writes an audit report and a JSON array of ready IDs. An optional score-feed CLI processes College Board and ACT updates and re-runs the gate.
3. **The event consumer** accepts an `affected_ids_<runid>.json` handoff, records durable per-applicant checkpoints in `output/ingestion/event_state.json`, skips completed work, limits automatic attempts to two, and reconciles checkpoint state with PostgreSQL before invoking the model.
4. **Dossier generation** downloads permitted PDFs, renders pages with PyMuPDF, retrieves policy chunks from PostgreSQL/pgvector, and asks Ollama's `qwen3-vl:8b-instruct` model for academic, engagement, recommendation, supplement, policy, and holistic sections. It records evidence and validation results, then stores successful dossiers and run history in PostgreSQL. Personal statements are withheld from model input for human review.
5. **The admissions workspace** provides a processing dashboard, applicant review with original PDFs and grounded Q&A, reviewer recommendations, Dean final decisions, summary statistics, and a read-only IT Error Queue. User ID/password sign-in uses PostgreSQL accounts, hashed passwords, and expiring sessions. Pages and APIs enforce Officer, Dean, and IT Support permissions; review audit events identify the signed-in user. See [authentication setup and permissions](ui/docs/authentication.md).

PostgreSQL is the shared record for status, document metadata, dossiers, and audit/run history. MinIO holds original PDFs. The policy loader reads [`policy/riverview_admissions_policy.txt`](policy/riverview_admissions_policy.txt), which is separate from the YAML used by the ingestion gate. The older [architecture overview](docs/architecture/system_overview.md) describes a broader plan, including components not wired into this runnable workflow.

### Where data lives

| Stored artifact | Purpose |
| --- | --- |
| PostgreSQL `applicants` and `audit_logs` | Applicant fields, document metadata, current workflow status, and ingestion audit events |
| PostgreSQL `policy_chunks` | Searchable policy text and embeddings for dossier generation |
| PostgreSQL `applicant_dossier`, `dossier_generation_runs`, and `summary_audit_log` | Advisory output, its validation/run history, and agent audit events |
| MinIO `admissions-raw-docs` bucket | Original applicant PDFs, including documents reserved for human review |

The separate [`ingestion/parsing/`](ingestion/parsing/) and [`ai_agent/gateway/`](ai_agent/gateway/) modules represent earlier parsing/model interfaces; the two-pass ingestion runner does not call them, and the current dossier agent implements its own PDF/model path. The supplied [high school profiles](data/high_school_profiles/) are also not incorporated into the current agent's prompts.

### Repository map

| Component | Responsibility | Code and data |
| --- | --- | --- |
| Batch and score ingestion | Stage CSV fields, link PDFs, archive originals, process optional SAT/ACT updates | [`ingestion/`](ingestion/), [batch CLI](ingestion/run_ingestion_check.py), [score CLI](ingestion/run_score_ingest.py) |
| Manifest validation | Apply required-field, document, file-size, and PDF-signature rules; route packets by status | [`ingestion/validation/`](ingestion/validation/), [`policy/ingestion_rules.yaml`](policy/ingestion_rules.yaml) |
| Storage | Keep applicant records, statuses, audit entries, document metadata, and raw PDFs | [`storage/`](storage/), PostgreSQL, MinIO |
| Policy retrieval and dossier agent | Index policy text, render permitted PDF pages, retrieve relevant policy chunks, generate and validate advisory sections | [`ai_agent/`](ai_agent/), Ollama, pgvector |
| Event consumer | Process ready-ID handoffs with checkpoints, duplicate protection, retries, and escalation | [`ingestion/event_consumer.py`](ingestion/event_consumer.py) |
| Admissions workspace | Show processing status, dossiers, PDFs, recommendations, decisions, statistics, grounded Q&A, and IT errors | [`ui/`](ui/) |
| Data | Synthetic batches, applicant records, and school profiles | [`data/`](data/), including [`batch_01/`](data/batches/batch_01/), [`batch_02/`](data/batches/batch_02/), and [`batch_03/`](data/batches/batch_03/) |
| Policy | Hold the agent policy text and the ingestion checklist, file limits, and routing rules | [`policy/`](policy/) |
| Tests | Keep automated tests and review reproduction scripts | [`tests/`](tests/) |
| Documentation | Explain the API, architecture, agent, and review UI | [`docs/`](docs/) |
| Run output | Keep ingestion reports, ready-ID files, dossier snapshots, and test evidence | [`output/`](output/) |

## Milestone 4 ingestion

The verified build combines GitHub `main` at [`4e9df2f`](https://github.com/kappasprouts/MSA8770-Fall2026/commit/4e9df2f21c6151b07ea65c97c5ff45bb0f5a7c84), which includes the Batch 03 GPA fix, with Danny McIntosh’s [`danny/m4-untrusted-ingestion` commit `e1937b5`](https://github.com/kappasprouts/MSA8770-Fall2026/tree/e1937b5f19458d889811f078c41d8c01aa080921). At those revisions, Danny’s branch is still pending integration into GitHub `main`. The checkout instructions build the verified combination on a local branch.

- The [batch ingestor](ingestion/batch_ingest.py) stages CSV fields, links and archives raw PDFs, then evaluates the assembled packet. The [manifest gate](ingestion/validation/manifest_gate.py) uses the same [untrusted-content guard](https://github.com/kappasprouts/MSA8770-Fall2026/blob/e1937b5f19458d889811f078c41d8c01aa080921/ingestion/validation/untrusted_guard.py).
- The guard checks applicant metadata, extractable PDF page text, and UTF-8-decoded raw PDF bytes for targeted prompt-injection signatures and hidden formatting characters. PyMuPDF also checks whether PDF pages and their text can be read. Image-only content falls outside the text scan’s coverage. Ingestion makes no model calls.
- The batch runner sets a flagged applicant’s status to `ERROR`, routes the packet to `Human Review`, and excludes the ID from the ready-ID JSON. Original files already archived in MinIO remain available in storage. The audit action is `BLOCKED_UNTRUSTED_CONTENT`, with actor `UntrustedContentGuard` and details including the run ID, findings, routing destination, and `quarantined_for: IT_REVIEW`. Successful guard checks proceed through ordinary manifest routing.
- Danny’s branch also adds [Python storage authorization helpers](https://github.com/kappasprouts/MSA8770-Fall2026/blob/e1937b5f19458d889811f078c41d8c01aa080921/storage/rbac.py). The Next.js workspace enforces its own session-based permissions on pages and API endpoints.

## Admissions workspace

The browser separates admissions work from technical exception handling. All actions remain human controlled.

| Screen | Route | Purpose |
| --- | --- | --- |
| Home | `/` | Navigate to the available workspaces. |
| Sign in | `/login` | Authenticate and continue to the requested workspace. |
| Processing Dashboard | `/review-queue` | Track application status, dossier availability, recommendations, and final decisions. |
| Applicant Review | `/applicant-review?appId=APP_012` | Compare the saved dossier with source PDFs, ask grounded questions, and submit an advisory recommendation. |
| Final Decisions | `/final-decisions` | Record the Dean of Admissions' authorized final decision after review. |
| Summary Statistics | `/statistics` | Explore applicant-pool, completeness, decision, academic, program, and representation summaries. |
| IT Error Queue | `/error-queue` | Show technical ingestion, processing, AI, and orphan-document incidents. Student-correctable missing-material cases remain in normal application processing. |
| Error Details | `/error-queue/[id]` | Inspect one technical incident. Access to a related dossier requires an admissions role. |

The Applicant Review screen places a saved dossier beside the original PDFs and provides a question-and-answer area below them. The bundled preview uses synthetic data; the walkthrough below uses `APP_022`.

<img width="1140" height="622" alt="Applicant Review screen with a saved dossier and original documents" src="https://github.com/user-attachments/assets/34aa6c42-0bb2-4d0e-b484-1cf9a2eee18d" />

*Figure 1. Applicant Review screen.*

<img width="1136" height="455" alt="IT Error Queue showing technical incidents" src="https://github.com/user-attachments/assets/94d13f88-a5bb-4986-980a-8aee6f568ad8" />

*Figure 2. IT Error Queue.*

<img width="1142" height="626" alt="System Error Details screen for one technical incident" src="https://github.com/user-attachments/assets/53dabf9a-6d4b-402a-9254-8cb99cdea2d3" />

*Figure 3. System Error Details.*

## Run the sample workflow

These instructions start from a repository checkout on macOS or Linux and use only the synthetic sample data. Run commands from the repository root unless a step says otherwise. Windows users can follow the same stages with the [PowerShell equivalents below](#windows-powershell) and consult the [recorded Windows live test](output/live_test_setup/README.md) for additional verification; that older record contains machine-specific paths.

Create a local branch from the verified revisions. Git may prompt for a commit identity when creating the local merge commit.

```bash
git clone https://github.com/kappasprouts/MSA8770-Fall2026.git
cd MSA8770-Fall2026
git switch -c local/m4-demo 4e9df2f21c6151b07ea65c97c5ff45bb0f5a7c84
git merge --no-ff --no-edit e1937b5f19458d889811f078c41d8c01aa080921
```

For an existing clone, run `git fetch origin` before creating the local branch.

### 1. Install prerequisites

- [Docker with Compose](https://docs.docker.com/compose/install/) for the local PostgreSQL/pgvector and MinIO services.
- Python 3.10 or newer and Node.js 20.9 or newer with npm.
- [Ollama](https://ollama.com/download) for the local vision and embedding models. Model download and inference require substantial disk space and memory; a full dossier can take several minutes.
- A **MinIO AIStor license file**. The [official container setup](https://docs.min.io/aistor/installation/container/install/) explains how to obtain a free-tier license. Save it outside the repository and note its absolute path. The local MinIO container cannot accept S3 uploads without a working license.

Check that `docker compose version`, `python3 --version`, `node --version`, `npm --version`, and `ollama --version` work before continuing.

### 2. Start the data services

```bash
cp .env.example .env
```

In `.env`, set `MINIO_LICENSE_FILE` to the **absolute path** of your downloaded license, for example `/Users/you/minio/minio.license`. The remaining example values match the local [`compose.yaml`](compose.yaml): PostgreSQL on `127.0.0.1:5432`, MinIO S3 on `127.0.0.1:9000`, and the MinIO console on `127.0.0.1:9001`. The local credentials are for this synthetic demo only.

```bash
docker compose config --quiet
docker compose up -d
docker compose ps
docker compose exec -T postgres pg_isready -U postgres -d riverview_admissions
curl -f http://127.0.0.1:9000/minio/health/live
```

Expect PostgreSQL to report that it accepts connections and the MinIO health request to succeed. A health response alone does not prove S3 uploads work; the strict ingestion run in step 6 checks the real storage path. Compose retains data in named volumes when the containers stop.

### 3. Install Python and UI dependencies

```bash
python3 -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements.txt
cd ui
npm ci
cp .env.local.example .env.local
cd ..
```

Both example environment files use the same PostgreSQL database and `admissions-raw-docs` bucket. If you use different services, update the root `.env` and `ui/.env.local` consistently; if you change credentials or ports in the provided Compose stack, update `compose.yaml` too. Ingestion reads `DATABASE_URL`; the agent, policy loader, and UI read `POSTGRES_*`. The root example's `LLM_MODEL` is for the older generic gateway; `VLM_MODEL` controls the dossier agent.

If you reuse a database created before the reviewer-recommendation feature was added, apply its idempotent migration once:

```bash
docker compose exec -T postgres psql -U postgres -d riverview_admissions \
  -v ON_ERROR_STOP=1 < storage/migrations/20261102_reviewer_recommendation.sql
```

The Python CLIs need environment variables exported into their shell. After activating the virtual environment, run this in each new terminal used for backend commands:

```bash
set -a
. ./.env
set +a
```

### 4. Start Ollama and fetch the models

Start the Ollama desktop app, or run `ollama serve` in a separate terminal if it is not already running. Then:

```bash
ollama pull qwen3-vl:8b-instruct
ollama pull nomic-embed-text
ollama list
curl -f http://127.0.0.1:11434/api/tags
```

The policy loader uses `nomic-embed-text`; the dossier agent and UI chat use `qwen3-vl:8b-instruct`.

### 5. Index the admissions policy

```bash
python ai_agent/create_pgvector_once.py
```

Run this once for a new database and again after `policy/riverview_admissions_policy.txt` changes. It creates the pgvector extension when permitted and rebuilds the searchable policy chunks used by the dossier agent.

### 6. Ingest the sample batch

```bash
mkdir -p output/local_demo
python -m ingestion.run_ingestion_check --input-dir data/batches/batch_02 \
  --require-postgresql --require-object-storage \
  --output output/local_demo/batch_02_report.txt \
  --affected-ids output/local_demo/affected_ids_local_demo.json
cat output/local_demo/affected_ids_local_demo.json
```

The strict flags require real PostgreSQL and MinIO.

For a lightweight gate check without services, `./ingestion/run_check.sh data/batches/batch_01` or `make check` can use SQLite and simulated object storage. That mode **cannot feed a live dossier/UI run**.

To check the corrected Batch 03 fixture, use the same exported environment and services:

```bash
python -m ingestion.run_ingestion_check --input-dir data/batches/batch_03 \
  --require-postgresql --require-object-storage \
  --output output/local_demo/batch_03_report.txt \
  --affected-ids output/local_demo/affected_ids_batch_03_demo.json
```

Expect 20 `READY_FOR_REVIEW` applicants (`APP_021` through `APP_040`), five documents per applicant, and zero errors or orphans. Step 7 uses the Batch 02 handoff. Passing the Batch 03 handoff to the consumer schedules 20 applicants.

### 7. Process the ready-ID event

```bash
python ingestion/event_consumer.py output/local_demo/affected_ids_local_demo.json
python -m json.tool output/ingestion/event_state.json
```

The event consumer is the recommended end-to-end handoff. It deduplicates IDs within an event, skips terminal checkpoints, checks PostgreSQL before rerunning work, and allows at most two processing attempts before escalation. Checkpoint states include `PENDING`, `PROCESSING`, `COMPLETED`, `RETRY_PENDING`, `WAITING_FOR_MATERIALS`, and `ESCALATED`.

For isolated troubleshooting only, run one known eligible applicant directly:

```bash
python ai_agent/summarizing_agent.py APP_023
```

Do not run the consumer and direct agent concurrently for the same applicant. `--force` deliberately regenerates an existing dossier and should be used only for controlled testing.

A successful run prints `DOSSIER_READY`, stores a row in `applicant_dossier`, records a `dossier_generation_runs` entry, and writes a snapshot under `output/ai_agent/`. Check the **new database run and status**, not only the CLI exit code or an older snapshot: the current agent can catch an applicant-level error and still exit with code 0. The bundled PostgreSQL container supplies `psql` for this check:

```bash
docker compose exec -T postgres psql -U postgres -d riverview_admissions \
  -c "SELECT app_id, status FROM applicants WHERE app_id = 'APP_023';"
docker compose exec -T postgres psql -U postgres -d riverview_admissions \
  -c "SELECT app_id, run_status, validation->>'passed' AS passed, created_at FROM dossier_generation_runs WHERE app_id = 'APP_023' ORDER BY created_at DESC LIMIT 1;"
```

Expect `DOSSIER_READY` for the applicant and newest generation run, with validation passed. Compare citations with original PDFs; validation does not prove every model-written claim correct.

### 8. Open the admissions workspace

In a second terminal, from the repository root, initialize the login tables and synthetic accounts and start the UI. Omit `--seed-demo` when migrating existing accounts. The setup command hashes any legacy account passwords.

```bash
cd ui
npm run auth:setup -- --seed-demo
npm run dev
```

Open <http://localhost:3000>. Sign in with the Admissions Officer demo account `USR001` and password `OfficerDemo2026!`. Use the Processing Dashboard to open `APP_023`, inspect its dossier, use **View Full** on a PDF, and ask: “What is this applicant's unweighted GPA, and which evidence supports it?” Verify the answer against the dossier and original PDF. Submit a reviewer recommendation only as a human action, then confirm it in the Processing Dashboard. Use the Dean demo account to view the Final Decisions queue and the IT Support demo account to view technical incidents. See [demo credentials and permissions](ui/docs/authentication.md). The applicant selector lists only applicants with saved dossiers. Keep `.env` and `.env.local` out of Git.

Stop the UI with **Ctrl+C**. Stop the two data services with `docker compose stop`; their named volumes retain the demo database and PDFs. Use `docker compose up -d` to resume.

### Windows PowerShell

Use the same `compose.yaml`, Ollama commands, and UI URL. At step 2, use `Copy-Item .env.example .env`, then set `MINIO_LICENSE_FILE` in `.env` to your own absolute path using forward slashes, such as `C:/Users/you/minio/minio.license`. The `docker compose` commands work in PowerShell too. At step 3, replace the Unix Python setup and environment-loading commands with:

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
Get-Content .env | ForEach-Object {
    if ($_ -match '^([A-Za-z_][A-Za-z0-9_]*)=(.*)$') {
        [Environment]::SetEnvironmentVariable($matches[1], $matches[2], 'Process')
    }
}
New-Item -ItemType Directory -Force output/local_demo | Out-Null
```

Run the Python commands from steps 5–7 with `.\.venv\Scripts\python.exe` in place of `python`, and use a single line or PowerShell backticks in place of Bash `\` continuations. Use `Get-Content output/local_demo/affected_ids_local_demo.json` in place of `cat`. In `ui`, `npm ci` and `npm run dev` work as written; copy `.env.local.example` to `.env.local` with `Copy-Item`.


## Test the system

From the repository root with the Python environment active:

```bash
python -m pytest
python -m pytest tests/test_m4_controls.py
```

The Milestone 4 suite checks that flagged packets are excluded from handoff, that status and audit details are persisted, that clean packets advance, and that the Python storage authorization helpers enforce role permissions.

From `ui` after `npm ci`:

```bash
npm test
```

On the verified combined checkout, 92 Python tests and 27 UI tests passed. Two UI tests that require a configured database were skipped. Batch 02 and Batch 03 routing were checked independently with fresh SQLite stores and simulated object storage. A separate live Batch 03 run on Danny’s branch used PostgreSQL and MinIO with the corrected fixture and recorded all 20 applicants as ready under run ID `20261129T224718407663Z_280bbf6f`. The live dossier and browser walkthrough was outside this verification pass.

## Detailed documentation

| Topic | Reference |
| --- | --- |
| Architecture | [System overview](docs/architecture/system_overview.md) |
| Ingestion services | [Ingestion API](docs/api/ingestion_api.md) and [manifest rules](policy/ingestion_rules.yaml) |
| Milestone 4 | [Danny’s implementation and historical test evidence](https://github.com/kappasprouts/MSA8770-Fall2026/blob/e1937b5f19458d889811f078c41d8c01aa080921/M4_IMPLEMENTATION_EVIDENCE.md) |
| Dossier agent | [Agent overview](docs/ai_agent/SYSTEM_OVERVIEW.md) and [testing guide](docs/ai_agent/TESTING_GUIDE.md) |
| Storage | [PostgreSQL schema](docs/data_dictionary/database_schemas.md) and [MinIO layout](docs/data_dictionary/object_storage_minio.md) |
| Review UI | [Review workflow](ui/README-review-workflow.md) and [sign-in and role permissions](ui/docs/authentication.md) |
