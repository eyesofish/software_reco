# software_reco · A research workbench for choosing software

English · [简体中文](README.zh-CN.md) · [Try the browser demo](#try-the-browser-demo)

*Which document search tool should our team deploy on an offline Ubuntu server?* Give the workbench a question, a screenshot, or both. It can pause for you to confirm what matters, search your knowledge base for evidence, and stream a recommendation back to the conversation.

[![Backend CI on master](https://github.com/eyesofish/software_reco/actions/workflows/ci.yml/badge.svg?branch=master)](https://github.com/eyesofish/software_reco/actions/workflows/ci.yml)
![React](https://img.shields.io/badge/UI-React-16647D) ![Spring Boot](https://img.shields.io/badge/API-Spring_Boot-42752A) ![FastAPI and LangGraph](https://img.shields.io/badge/Agent-FastAPI_%2B_LangGraph-116C64) ![PostgreSQL 17](https://img.shields.io/badge/Database-PostgreSQL_17-365E84)

![The chat pauses before researching an offline Ubuntu deployment. The user can review three questions about document formats, GPU availability and index size.](docs/assets/recommendation-confirmation.png)

*The React app in Chromium, using demo data. At this point the user can review the proposed questions and select **Confirm and Continue**.*

## How a recommendation travels

```mermaid
flowchart LR
    UI["React chat"] -->|Submit or confirm| S["Spring Boot"]
    S -->|Run or resume| A["FastAPI + LangGraph"]
    S -->|Conversations and tasks| P[("PostgreSQL 17")]
    A -->|Semantic search| C[("Chroma")]
    A -->|Keyword search| E[("Elasticsearch")]
    A -.->|SSE events| S
    S -.->|SSE events| UI
```

Spring owns the conversation, task ID and persisted task status. The LangGraph agent uses retrieval-augmented generation (RAG) to ground its recommendation in the material it finds. When the task reaches `PENDING_CONFIRM`, React shows the proposed sub-questions. If the agent needs another fact, `PENDING_INPUT` opens a clarification form. During `GENERATING`, Spring relays the agent’s stream to the browser.

## What happens when a request fails?

| Situation | What the user gets | Regression test |
| --- | --- | --- |
| A message is sent twice | Within one user account, retrying the same `X-Request-Id` and payload returns the original task. Reusing the ID with a different payload hash returns HTTP 409. | [Spring request replay](ollama_springboot/demo/src/test/java/com/example/demo/auth/BusinessAuthIntegrationTests.java#L150) |
| The confirmation response is lost | The UI looks up the original `task_id`. If the lookup also fails, **Check confirmation status** lets the user retry the lookup. If a subsequent clarification fails before acceptance, the draft stays editable. | [Confirmation recovery](ollama_springboot/ollama-gui-reactjs/src/pages/chat/useChatLogic.test.tsx#L228) · [Draft recovery in Chromium](ollama_springboot/ollama-gui-reactjs/e2e/chat_scenario.py#L154) |
| A stream chunk ends halfway through a Chinese character | The browser retains the partial UTF-8 bytes until the next chunk arrives. The clarification question appears intact. | [SSE decoder](ollama_springboot/ollama-gui-reactjs/src/services/requester.test.ts#L94) |

## Try the browser demo

With Node.js, npm and Python installed, run these commands from the repository root. The test builds the React app and drives it in headless Chromium with a simulated API. It runs without a model key, Docker, or a running backend.

```sh
cd ollama_springboot/ollama-gui-reactjs
npm install
python -m pip install playwright
python -m playwright install chromium
npm run test:ui
```

A passing run prints **Both chat smoke viewports passed** and saves five screenshots under `.runtime/ui-smoke/` in the frontend directory. At **1440×900** and **768×900**, it checks that controls stay visible and unobstructed through confirmation, a failed status lookup, a clarification retry and the final answer.

## Run with a real model

1. From the repository root, copy `fastapi_demo/.env.example` to `fastapi_demo/.env`. Set `OPENAI_BASE_URL`, `OPENAI_API_KEY` and `LLM_MODEL` for your chat endpoint. For the example’s `EMBEDDING_PROVIDER=local`, set `EMBEDDING_LOCAL_BASE_URL`, `EMBEDDING_LOCAL_MODEL` and `EMBEDDING_LOCAL_API_KEY` as required by your provider. Both endpoints must be reachable **from the FastAPI container**. On Docker Desktop, use `host.docker.internal` for services running on the host. For screenshot input, also configure a vision-capable endpoint (`VISION_BASE_URL`, `VISION_MODEL` and credentials). [Environment template](fastapi_demo/.env.example)
2. The knowledge base starts empty. To try retrieval, put a short Markdown file comparing two candidate tools in `fastapi_demo/ingest_docs/` before startup. With Docker Compose and Python installed, generate the local demo credentials and start the services.

   ```sh
   python scripts/init_auth_demo.py
   docker compose up --build
   ```

3. Open the chat and sign in as `alice` using `DEMO_ALICE_PASSWORD` from `.runtime/auth-demo.env`. Ask which search tool fits your deployment. [Open local chat](http://localhost:3000)

## Verify the implementation

| Check | Where to run it | Command |
| --- | --- | --- |
| React state, components and SSE decoding (8 Jest suites, 35 tests) | `ollama_springboot/ollama-gui-reactjs/`, after `npm install` | `npm test -- --watchAll=false --runInBand` |
| Python offline checks, including Ruff and pytest | `fastapi_demo/`, Python 3.11 | `python -m pip install -r requirements.txt`, then `python -m pip install -e ".[dev]"`, then `python -m evaluation.local_checks` |
| Spring integration tests | `ollama_springboot/demo/`, JDK 21 and Maven | `mvn -B verify` |

GitHub Actions runs the Python and Java checks, including a separate PostgreSQL 17 run of the Spring acceptance suite. The Jest and Chromium commands above run locally. [CI workflow](.github/workflows/ci.yml)

For manual startup, authentication, API endpoints and retrieval benchmarks, see the [operations and evaluation guide](docs/runbook.md).
