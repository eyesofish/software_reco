# software_reco operations guide

[Project overview](../README.md) · [中文首页](../README.zh-CN.md)

Run commands from the repository root unless a step names another directory.

Multi-service software recommendation system built around a FastAPI multimodal RAG
agent, a Spring Boot orchestration layer, and a React chat UI. It supports text,
screenshots, diagrams, and image-backed knowledge while preserving the existing
streaming, human-in-the-loop, memory, and evaluation flows.

## What This Repo Does

- Accepts software selection or implementation questions from a chat UI or API.
- Accepts up to four PNG/JPEG/WebP attachments, including image-only questions.
- Uses a configurable vision model to extract visible text and technical facts before retrieval.
- Optionally adds native CLIP shared-space text-to-image and image-to-image retrieval.
- Routes requests through a recommendation workflow with skill routing and planning.
- Retrieves evidence from local vector search, keyword search, web search, and memory.
- Uses Chroma for semantic recall and Elasticsearch for indexed keyword recall, followed by application-level deduplication and reranking.
- Ingests image knowledge assets into Chroma through caption-then-text embedding and returns the original images as citations.
- Supports human confirmation before continuing with generated sub-questions.
- Streams intermediate and final responses over Server-Sent Events.
- Persists conversations, messages, and extracted facts on the Spring side.

## Main Components

- `fastapi_demo/`
  Primary recommendation engine. Contains the FastAPI app, LangGraph-style workflow, retrieval pipeline, layered memory, startup ingestion, tests, and evaluation scripts.
- `ollama_springboot/demo/`
  Spring Boot backend that fronts the FastAPI service, stores conversation state, exposes task-oriented APIs, and relays streaming responses.
- `ollama_springboot/ollama-gui-reactjs/`
  React frontend used as the main chat UI.
- `scripts/`
  Utility scripts for local model/router startup and model installation.
- `spring_proxy/`
  Small Spring streaming proxy experiment.
- `react_frontend/`
  Minimal frontend streaming prototype.

## Architecture At a Glance

- Frontend runs on `http://127.0.0.1:3000`
- Spring Boot runs on `http://127.0.0.1:8080`
- FastAPI runs on `http://127.0.0.1:8000`
- Spring Boot calls FastAPI for recommendation execution and session-state sync.
- FastAPI incrementally ingests new text, PDF, and image files from `fastapi_demo/ingest_docs`.
- When native image retrieval is enabled, FastAPI stores one raw-image embedding per
  knowledge image in a separate cosine Chroma collection and backfills images whose
  caption chunks were indexed previously. Caption, metadata, model identity, and
  source-image SHA-256 changes refresh existing rows.
- Legacy image caption rows without a source SHA-256 are re-captioned once so future
  in-place asset changes can be detected safely.
- Uploaded image bytes are processed in memory; Spring persists only a text summary of attachment names, and the React autosave omits raw base64 data.
- Native image decoding rejects images above `MULTIMODAL_MAX_IMAGE_PIXELS` even when their compressed byte size is small.

## Notable Features

- Skill router with domain-specific profiles such as software comparison, architecture design, implementation guidance, and quick fact QA.
- Few-shot routing prompts include labeled input/output examples: six for
  `rag`/`direct`/`hitl` mode routing and five for task selection. Mode routing uses
  them by default when its model is available (including the completion API
  fallback). Task examples apply only when `SKILL_ROUTER_USE_LLM=true` and the
  rule score is below the LLM threshold; task routing remains rule-based by
  default. Examples guide inference without training model weights, and their
  confidence values illustrate the output format rather than measured accuracy.
- Planner-driven retrieval flow with sub-question generation.
- Optional LLM-driven tool-calling loop (`AGENT_LOOP_ENABLE`) that lets the model
  choose which retrieval tools to call through the `ToolRegistry`, with step and
  tool-call budgets and automatic fallback to the static retrieval pipeline.
- Evidence quality evaluation feeding the coverage gate, with a deterministic
  heuristic by default and an optional LLM judge (`EVIDENCE_EVAL_USE_LLM`).
- LLM call governance: bounded timeout, exponential backoff on transient errors
  only, and a per-scene token/cost ledger.
- Human-in-the-loop confirm and confirm-stream endpoints.
- Layered memory with fact, episodic, semantic, and working-memory retrieval.
- Parent-child chunking support for ingestion and retrieval.
- Evaluation scripts for retrieval benchmarks and end-to-end runs, including a
  reproducible caption-only vs. CLIP-only vs. RRF image-retrieval benchmark.
- Runtime logs written under service-local `.runtime/` directories, including `fastapi_demo/.runtime/` for startup, embedding, Tavily, and LLM invocation tracing.

## Prerequisites

- Python 3.11 or newer
- Java 21
- Node.js with `npm` or `yarn`
- An OpenAI-compatible or DashScope-compatible LLM/embedding setup for the FastAPI service
- An OpenAI-compatible vision model endpoint that accepts `image_url` message parts

Optional but useful:

- `TAVILY_API_KEY` for web recall
- PostgreSQL for persistent Spring history. Docker Compose starts PostgreSQL on a private network. Standalone development uses H2 in memory by default.

## Quick Start

### Windows one-command startup

From the repository root:

```powershell
.\start-all.ps1 -InstallDeps
```

From Command Prompt or Git Bash on Windows, use the corresponding launcher. Both invoke PowerShell.

```cmd
start-all.cmd
```

```bash
bash start-all.sh
```

The startup script launches:

- The FastAPI recommendation API on port `8000` by default. To use another address, configure `SERVER_HOST` and `SERVER_PORT` in `fastapi_demo/.env` and set `APP_FASTAPI_BASE_URL` in the launching shell so Spring can reach it.
- Spring Boot on port `8080`
- React frontend on port `3000`
- Elasticsearch in Docker on `http://127.0.0.1:9200` (use `-SkipElasticsearch` for an already managed service)

It also writes started process IDs to `.runtime/started-processes.txt`.

Elasticsearch needs Docker Desktop running. Startup waits at most 60 seconds for
the ES launch command; a first image pull may continue in the background. If ES
is unavailable, the application continues with the other retrieval channels.
After ES becomes ready, restart FastAPI or run the synchronization command below.

### Keyword retrieval: Elasticsearch + Chroma

```text
Files -> chunks + embeddings -> Chroma (semantic search)
                         \-> Elasticsearch (keyword search)
Query -> both recall channels -> existing deduplication / reranking -> LLM
```

Elasticsearch replaces the Python `rank_bm25` implementation that loaded at most
2,000 chunks and rebuilt BM25 on every query. ES still uses BM25 scoring, with
the built-in CJK analyzer for mixed Chinese/English content and tags. Keyword
queries now search the entire indexed corpus; vectors remain in Chroma.

Chroma is the source of truth. Successful text writes also upsert the same chunk
IDs into ES; the image-caption replacement flow mirrors stale-chunk deletions.
Every FastAPI startup reconciles all existing Chroma text chunks into ES in pages
of 500, including files skipped by incremental ingestion. This does not call the
embedding or vision models again. Native image vectors and parent-only documents
are not added to the keyword index.

The mirror is eventually consistent: a failed ES write leaves the Chroma write
intact. Startup reconciliation or the command below repairs missing writes and
removes ES records absent from Chroma. Pruning runs only after every source page
has been copied successfully. Run manual synchronization with ingestion paused;
this workflow targets the current single-worker application, not concurrent
writers across several processes. File removal/text-change detection retains the
existing ingestion behavior: reconciliation mirrors Chroma, not the filesystem.

From the repository root, start ES with `docker compose up -d elasticsearch`.
Then from `fastapi_demo`, repair or initially populate the keyword index:

```powershell
python -m software_recommend_system.ingestion.sync_keyword_index
```

The command prints counts on success and exits nonzero on failure. Normal keyword
queries time out after 3 seconds and open a 30-second circuit on failure; they
return no keyword evidence while vector, web, and memory recall can continue.
There is no fallback to the old Python BM25 implementation.

Configuration (also shown in `fastapi_demo/.env.example`):

| Setting | Default |
| --- | --- |
| `RECALL_ENABLE_KEYWORD` | `true`; `false` disables keyword recall and automatic mirroring |
| `ELASTICSEARCH_URL` | `http://127.0.0.1:9200` (`http://elasticsearch:9200` inside Compose) |
| `ELASTICSEARCH_INDEX` | `software_recommendations_keyword_v1` |
| `ELASTICSEARCH_REQUEST_TIMEOUT_SECONDS` | `3` |

The bundled ES service is a local development node with persistent storage,
one shard, zero replicas, a 512 MB JVM heap, and authentication disabled. Its
host port binds only to loopback. Use separate index names for separate Chroma
databases. Retrieval evaluation requires a `software_reco_eval_*` index; see
the [FastAPI evaluation guide](../fastapi_demo/README.md#retrieval-evaluation-with-elasticsearch) for commands.

Chroma finds related concepts while Elasticsearch matches literal software names
and error codes. Both routes feed the same deduplication and reranking stages.
Benchmark recall and latency on the same dataset when comparing configurations.

## Structure-aware document chunking

New Markdown and text-based PDF documents use `CHUNKING_STRATEGY=structure`
by default. Markdown headings (including Setext headings) define sections;
fenced code is split on whole lines. PDF parsing uses matched outline titles,
numbered headings, and font-size cues, with page/paragraph fallback when a
section cannot be identified. PDF tables are extracted separately from prose.
Scanned pages are reported as `needs_ocr`; this pipeline does not run OCR or
merge tables across PDF pages. Complex layouts can still require preprocessing.

Chunks do not cross section boundaries. Small tables stay intact; larger tables
are split into complete rows with repeated headers. PDF headers require a clear
font-style/size difference; otherwise generated column names preserve the first
row as data. The current character budgets (800 normally, 1600/400 for optional
parent/child chunks) include repeated section titles and table headers. An
indivisible row, code line, or heading context can exceed the budget and is
marked `oversized`. Overlap is used for sentence-split prose within a paragraph;
table data rows and code lines are not overlapped.

Source offsets refer to **normalized extracted text**, not PDF bytes or original
Markdown file bytes. `content_body_start/end` identify the source slice inside
the rendered chunk; surrounding titles, headers, and fences are context.
Section paths, PDF pages, table row ranges, and the chunking version survive
both vector and keyword retrieval, including parent expansion.

Set `CHUNKING_STRATEGY=sentence` to use the legacy sentence splitter. Plain text
and image captions continue to use that splitter. Startup still skips already
indexed files: changing this setting does not automatically re-embed them.

From `fastapi_demo`, preview selected files without calling embedding or writing
an index (paths are relative to `INGEST_PATH`, and `--path` is repeatable):

```powershell
python -m software_recommend_system.ingestion.rechunk --path guide.md --path manuals/setup.pdf
```

Pause ingestion writers before applying the replacement:

```powershell
python -m software_recommend_system.ingestion.rechunk --path guide.md --apply
```

The command preserves existing source identities, rejects cross-file ID
collisions, and cleans up obsolete child/parent records. Parsing or embedding
failure leaves existing records intact. Chroma and Elasticsearch writes are not
atomic: a write/sync failure returns a nonzero exit code; rerun `--apply` to finish
the replacement. The existing `sync_keyword_index` command can repair the ES
mirror, but does not finish an interrupted rechunk cleanup. No database-wide
delete or automatic migration is performed.

Parser dependencies are included in the Python requirements. The PDF fixture
tests additionally use the `reportlab` development dependency. Run the focused
checks with `python -m pytest tests/test_structural_chunking.py tests/test_rechunk.py`.

## Manual Startup

### 1. Configure environment

Review and update:

- `fastapi_demo/.env`
- `fastapi_demo/software_recommend_system/.env`

Important settings used by the FastAPI side include:

- `OPENAI_API_KEY` or `DASHSCOPE_API_KEY`
- `OPENAI_BASE_URL`
- `LLM_MODEL`
- `VISION_MODEL`, `VISION_BASE_URL`, and optionally `VISION_API_KEY`
- `RECALL_ENABLE_IMAGE_VECTOR`, `IMAGE_EMBEDDING_MODEL`, and
  `IMAGE_EMBEDDING_LOCAL_FILES_ONLY`
- `TAVILY_API_KEY`
- `CHROMA_DB_PATH`
- `INGEST_PATH`
- `ENABLE_PARENT_CHILD_CHUNKING`
- `RECALL_CHANNEL_TIMEOUT_SECONDS`

The default vision model is `qwen-vl-max`. `VISION_API_KEY` falls back to
`DASHSCOPE_API_KEY`, then `OPENAI_API_KEY`.

### Recall timeout

The five recall channels (vector, image vector, keyword, web, memory) run in
parallel and share one wall-clock budget, `RECALL_CHANNEL_TIMEOUT_SECONDS`
(default `20`). Channels still running when it expires are abandoned, log
`search.retrieve.channel.timeout`, and contribute no documents; the request
continues with whatever the other channels returned and logs
`search.retrieve.degraded`. This bounds tail latency so one slow dependency
(typically the external web search) cannot stall the whole turn. Set it to `0`
to disable the budget and wait for every channel.

### Optional native image-vector route

The existing route captions images and searches those captions with the text
embedding model. Enable the complementary native route with:

```env
RECALL_ENABLE_IMAGE_VECTOR=true
IMAGE_EMBEDDING_MODEL=clip-ViT-B-32
IMAGE_EMBEDDING_REVISION=
IMAGE_EMBEDDING_DEVICE=cpu
IMAGE_EMBEDDING_LOCAL_FILES_ONLY=false
IMAGE_VECTOR_COLLECTION_NAME=software_recommendations_image
```

On the first connected startup, `IMAGE_EMBEDDING_LOCAL_FILES_ONLY=false` allows
SentenceTransformers to download the model. Set it back to `true` for offline-only
startup after the model is cached.

The configured collection name is treated as a base name and receives a stable
model/revision fingerprint suffix, so changing embedding spaces cannot mix
incompatible vectors.

The native route embeds both text subqueries and uploaded images in the same space.
It queries only knowledge images, fuses text/image query results with reciprocal-rank
fusion, then RRF-fuses that visual route with the existing caption/text-vector route.
Raw uploaded image bytes and derived vectors are not written to LangGraph
checkpoints. Image-to-image retrieval runs during the initial request and stores only
the ranked knowledge-base image candidates in graph state. HITL resume can therefore
continue on another worker without retaining user-derived vectors.

### 2. Start FastAPI

Load the service credentials in your shell using the [authentication setup](#user-authentication-spring-boot).

```powershell
cd fastapi_demo
python -m pip install -r requirements.txt
python -m app.main
```

For live reload with the default binding, run

```powershell
python -m uvicorn app.main:app --host 0.0.0.0 --port 8000 --reload
```

Open `http://127.0.0.1:8000/docs` and look for `POST /api/v1/routing/resolve` to verify the recommendation API is running. Use your configured port if it differs.

### 3. Start Spring Boot

```powershell
cd ollama_springboot\demo
.\mvnw.cmd spring-boot:run
```

Notes:

- Default profile uses in-memory H2.
- The optional `postgres` profile reads `DB_URL`, `DB_USER`, and `DB_PASSWORD`.
- The H2 console is disabled. Business APIs require a logged-in user.

### 4. Start the React frontend

```powershell
cd ollama_springboot\ollama-gui-reactjs
npm install
npm run start
```

Or:

```powershell
yarn
yarn start
```

## Security & Operations

### User authentication (Spring Boot)

Spring owns user login, conversation ownership, persisted messages and task lifecycle.
FastAPI owns retrieval, model calls and LangGraph execution. Browser requests use a
JWT; Spring-to-FastAPI requests use a separate service key. A user's JWT is never
sent to the Agent service. This is a single-instance implementation; distributed
checkpoint storage and cross-instance coordination are not implemented.

`start-all.ps1` initializes and loads `.runtime/auth-demo.env` automatically.
The login page uses accounts `alice` and `bob`; their generated passwords are in
that ignored local file. Existing anonymous conversations and browser caches are
preserved but are not assigned to either account.

For manual startup or Docker, first initialize the configuration:

```powershell
python scripts/init_auth_demo.py
Get-Content .runtime/auth-demo.env | ForEach-Object {
  $key, $value = $_ -split '=', 2
  [Environment]::SetEnvironmentVariable($key, $value, 'Process')
}
```

Then use the existing service startup commands, or `docker compose up --build`.
Compose uses the `postgres_data` volume for conversations, messages and tasks.
The initializer creates `.runtime/postgres-password` once. Spring and PostgreSQL
read it as a Compose secret. Keep it with your deployment credentials when
reattaching an existing volume. The Agent debug port binds loopback only.
Passwords are seeded only when an account does not exist; changing the environment
does not reset a persisted account's password. JWTs expire after 30 minutes; logout
clears the browser session and cancels active requests, without server-side token
revocation or refresh tokens.

Authentication endpoints:

- `POST /api/auth/login`: `{ "username": "alice", "password": "..." }`
- `GET /api/auth/me`: `Authorization: Bearer <access_token>`

Business requests require the same Bearer header. Unauthorized resources return
404, and anonymous/invalid-token requests return 401 before Agent execution.
Unknown nonempty conversation IDs are no longer created automatically; create
a conversation through Spring first, or omit the ID for a new chat.

For `POST /api/chat/stream`, send one UUID in `X-Request-Id` per user turn.
Reuse it after a lost response. The server returns the original task and returns
HTTP 409 if that key is reused with a different payload. A running replay
includes its task ID for polling `GET /api/v1/tasks/{taskId}`. Old clients can
still send requests without the header. Those submissions have no retry guarantee.

**Upgrading an existing Compose deployment.** The old Spring database lived
inside its JVM. Export any history you need from the running instance before
replacing it. An instance that already exited has no H2 data volume to restore.
For FastAPI, stop new traffic and finish pending writes, then copy any existing
`/app/.runtime/fastapi_session_state.json` and `/app/.runtime/layered_memory_store.json`
from the old container into `.runtime/legacy-agent/` on the host before recreating it.
Use the configured legacy paths if you moved these files. The first start imports
each store into SQLite in the `fastapi_chat` volume. Keep the originals until
you have checked the imported sessions. Back up both the PostgreSQL and FastAPI
stores. Removing the named volumes also removes their persisted data.

Offline, repeatable verification without model-provider calls:

```powershell
python scripts/verify_auth_demo.py --build
```

It starts a temporary real Spring server and controlled HTTP Agent stub, logs in
both users, checks data isolation and denied upstream calls, streams and resumes
a task, and saves a credential-free report in `.runtime/auth-demo-verification.json`.
See [the authentication implementation plan](../plan/spring-business-auth/README.md) for design and verification details.

To verify deployment storage, point `CHAT_TEST_DB_URL` (a JDBC URL), `DB_USER`
and `DB_PASSWORD` at a **dedicated PostgreSQL test database**. Then run
`python scripts/verify_auth_demo.py --build --postgres-restart`. It stops and
starts the Spring JVM, signs in and reads the original task and reply. For the
HTTP retry, rollback, soft deletion and long-history checks, use a separate test
database with the same variables, set `SPRING_PROFILES_ACTIVE=postgres`, and run
`mvn -f ollama_springboot/demo/pom.xml -Dtest=BusinessAuthIntegrationTests test`.

### Service authentication (FastAPI)

All `/api/v1/*` endpoints require an `X-API-Key` header matching `API_KEY`.
Empty configuration fails closed; FastAPI startup requires a key. Spring uses
`AGENT_API_KEY`, which must match it. `/initialize-db` is gated behind
`ADMIN_API_KEY` (falls back to `API_KEY` if unset).

Generate keys:

```powershell
python -c "import secrets; print(secrets.token_urlsafe(32))"
```

### Rate limiting

A default `30/minute` per-IP limit is applied to every FastAPI route via
`slowapi`. Tune via `RATE_LIMIT_RECOMMEND` in `fastapi_demo/.env`.

### Secret-scan pre-commit hook

The repo ships a `.pre-commit-config.yaml` with `gitleaks` and standard
pre-commit hygiene hooks. Enable once:

```bash
pip install pre-commit
pre-commit install
```

### Rotating leaked keys

If an API key is committed (or shared in chat / screenshots), treat it as
compromised: rotate it in the provider dashboard (DashScope, Tavily, OpenAI)
**before** removing it from the file. Removal from disk does not retroactively
secure the key.

## Important API Endpoints

### FastAPI

- `POST /api/v1/recommend`
- `POST /api/v1/recommend/stream`
- `POST /api/v1/recommend/confirm`
- `POST /api/v1/recommend/confirm/stream`
- `GET /api/v1/session-state/{session_id}`
- `PUT /api/v1/session-state/{session_id}`
- `POST /api/v1/initialize-db` (admin only)
- `GET /api/v1/assets/{path}` for retrieved image evidence

`/recommend` and `/recommend/stream` accept an optional `images` array:

```json
{
  "query": "What does this architecture diagram imply?",
  "images": [
    {
      "name": "architecture.png",
      "media_type": "image/png",
      "data_url": "data:image/png;base64,..."
    }
  ]
}
```

Successful responses may include `retrieved_images` with `doc_id`, `filename`,
`media_type`, `url`, `caption`, and `score`.

### Spring Boot

- `POST /api/chat`
- `POST /api/chat/stream`
- `POST /api/chat/confirm`
- `POST /api/chat/confirm/stream`
- `POST /api/v1/conversations`
- `POST /api/v1/recommend`
- `GET /api/conversations`
- `GET /api/session-state/{conversationId}`

## Testing And Evaluation

FastAPI tests are under `fastapi_demo/tests/`. They cover areas such as routing, planner logic, retrieval channels, memory store behavior, parent-child chunking, and evaluation metrics.

Install the development dependencies and run pytest from the agent directory.

```powershell
cd fastapi_demo
python -m pip install -r requirements.txt
python -m pip install -e ".[dev]"
python -m pytest
```

Cross-stack checks:

```bash
(cd ollama_springboot/demo && sh mvnw test)
(cd ollama_springboot/ollama-gui-reactjs && npm install && npm test -- --watchAll=false --runInBand && npm run build)
```

Evaluation utilities live in `fastapi_demo/evaluation/`, including:

- retrieval benchmark scripts
- smoke and real end-to-end evaluation scripts
- LangSmith export/evaluation helpers
- [Intent routing, guarded query expansion, and KB snapshot rollout](../fastapi_demo/evaluation/ROUTING.md)

## Repository Notes

- `fastapi_demo/main.py`, `spring_proxy/`, and `react_frontend/` are smaller streaming-focused experiments and are not the main production path in this repository.
- The main end-to-end path is: React UI -> Spring Boot -> FastAPI -> retrieval/LLM pipeline.

## Recommended Reading Inside The Repo

- [Agent setup and retrieval evaluation](../fastapi_demo/README.md)
- [Frontend setup and browser smoke tests](../ollama_springboot/ollama-gui-reactjs/README.md#browser-smoke-test)
- [Workflow notes](../workflow.txt)
