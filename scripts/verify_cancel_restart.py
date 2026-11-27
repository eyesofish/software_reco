"""Verify that a persisted cancellation survives a Spring JVM replacement.

Use a dedicated PostgreSQL database and the project's Python environment:
  python scripts/verify_cancel_restart.py --build

Set CHAT_TEST_DB_URL (JDBC URL), DB_USER, and DB_PASSWORD. The HTTP proxy
drops the real FastAPI cancellation response only after its SQLite commit.
Generation uses a small deterministic LangGraph in place of a model.
The Python environment needs psycopg 3. The database user must be allowed
to create a temporary test schema. The verifier drops its own schema on exit.
"""

from __future__ import annotations

import argparse
import json
import os
import shutil
import socket
import sys
import tempfile
import threading
import time
from contextlib import ExitStack, contextmanager
from pathlib import Path
from typing import TypedDict
from unittest.mock import patch
from urllib.error import HTTPError
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit
from urllib.request import Request, urlopen
from uuid import uuid4

import psycopg
import uvicorn
from fastapi import Depends, FastAPI
from fastapi.responses import Response
from init_auth_demo import initialize
from langgraph.checkpoint.sqlite import SqliteSaver
from langgraph.graph import END, START, StateGraph
from langgraph.types import interrupt
from psycopg import sql
from verify_auth_demo import ROOT, frames, request, run

sys.path.insert(0, str(ROOT / "fastapi_demo"))
from app.api.v1 import routing_api
from app.api.v1.auth import require_api_key
from app.api.v1.models import RecommendationRequest


@contextmanager
def isolated_database():
    jdbc_url = os.getenv("CHAT_TEST_DB_URL", "")
    if not jdbc_url.startswith("jdbc:postgresql://"):
        raise ValueError(
            "CHAT_TEST_DB_URL must point to a dedicated PostgreSQL database"
        )
    parsed = urlsplit(jdbc_url.removeprefix("jdbc:"))
    params = dict(parse_qsl(parsed.query))
    params.pop("currentSchema", None)
    connection_url = urlunsplit(parsed._replace(query=urlencode(params)))
    schema = "cancel_verify_" + uuid4().hex
    with psycopg.connect(
        connection_url,
        user=os.environ["DB_USER"],
        password=os.environ["DB_PASSWORD"],
        autocommit=True,
    ) as conn:
        conn.execute(sql.SQL("CREATE SCHEMA {}").format(sql.Identifier(schema)))
        try:
            qualified = urlunsplit(
                parsed._replace(query=urlencode(params | {"currentSchema": schema}))
            )
            with patch.dict(os.environ, {"CHAT_TEST_DB_URL": "jdbc:" + qualified}):
                yield
        finally:
            conn.execute(
                sql.SQL("DROP SCHEMA {} CASCADE").format(sql.Identifier(schema))
            )


class FixtureState(TypedDict, total=False):
    pending_input: dict | None
    wait_id: str | None
    cancelled_wait_id: str | None
    execution_cancelled: bool
    awaiting_human_confirmation: bool
    pending_sub_questions: list[str]
    human_confirmation_done: bool
    answer: str


class CancellationProbe:
    waiting_query = "Choose an editor, waiting for cancel acceptance."
    next_query = "Recommend a source editor after recovery."
    wait_id = "restart-input-1"

    def __init__(self, directory, api_key, stack):
        self.directory = Path(directory)
        self.api_key = api_key
        self.session = None
        self.allow_replies = threading.Event()
        self.dropped_receipt = threading.Event()
        self.forwarded_receipts = 0
        self.followups = 0
        self.database = self.directory / "checkpoints.sqlite"
        self.builder = StateGraph(FixtureState)

        def generate(state):
            if state["pending_input"]:
                interrupt(
                    {"type": "awaiting_input", "pending_input": state["pending_input"]}
                )
            return {"answer": "Use an editor with language support."}

        self.builder.add_node("generate", generate)
        self.builder.add_edge(START, "generate")
        self.builder.add_edge("generate", END)
        saver = stack.enter_context(SqliteSaver.from_conn_string(str(self.database)))
        self.graph = self.builder.compile(checkpointer=saver)
        stack.enter_context(
            patch.object(routing_api, "_graph", return_value=self.graph)
        )
        stack.enter_context(patch.object(routing_api.settings, "API_KEY", api_key))
        app = FastAPI()
        app.include_router(routing_api.router, prefix="/api/v1")

        @app.post("/api/v1/recommend/stream", dependencies=[Depends(require_api_key)])
        async def next_generation(body: dict):
            session = body["session_id"]
            result = await routing_api.preflight(
                RecommendationRequest(
                    session_id=session,
                    query=self.next_query,
                    routing_prechecked=True,
                )
            )
            assert result is None
            values = self.graph.invoke(
                {
                    "pending_input": None,
                    "execution_cancelled": False,
                    "wait_id": None,
                    "cancelled_wait_id": None,
                },
                self.config(session),
            )
            self.followups += 1
            payload = {
                "type": "final",
                "status": "success",
                "final_answer": values["answer"],
            }
            return Response(
                "event: final\ndata: " + json.dumps(payload) + "\n\n",
                media_type="text/event-stream",
            )

        sock = stack.enter_context(socket.socket())
        sock.bind(("127.0.0.1", 0))
        self.url = f"http://127.0.0.1:{sock.getsockname()[1]}"
        server = uvicorn.Server(uvicorn.Config(app, log_level="error"))
        thread = threading.Thread(
            target=server.run, kwargs={"sockets": [sock]}, daemon=True
        )
        thread.start()

        def shutdown():
            server.should_exit = True
            thread.join(timeout=10)

        stack.callback(shutdown)
        deadline = time.monotonic() + 10
        while not server.started:
            if not thread.is_alive() or time.monotonic() >= deadline:
                raise RuntimeError("FastAPI fixture startup failed")
            time.sleep(0.02)

    def copy_jar(self, jar):
        return shutil.copy2(jar, self.directory / jar.name)

    @staticmethod
    def config(session):
        return {"configurable": {"thread_id": session}}

    def checkpoint(self):
        # Observe with an independent SQLite connection so an uncommitted write cannot satisfy the assertion.
        with SqliteSaver.from_conn_string(str(self.database)) as reader:
            snapshot = self.builder.compile(checkpointer=reader).get_state(
                self.config(self.session)
            )
            return snapshot.config["configurable"]["checkpoint_id"], snapshot.values

    def handle(self, exchange, data):
        path = exchange.path
        if data.get("session_id") != self.session or not self.session:
            return False
        if path == "/api/v1/recommend" and data.get("query") == self.waiting_query:
            pending = {
                "clarification_id": self.wait_id,
                "kind": "execution",
                "prompt": "Which environment?",
            }
            self.graph.invoke(
                {
                    "pending_input": pending,
                    "wait_id": self.wait_id,
                    "execution_cancelled": False,
                },
                self.config(self.session),
            )
            code, media, raw = (
                200,
                "application/json",
                json.dumps(
                    {
                        "status": "awaiting_input",
                        "session_id": self.session,
                        "wait_id": self.wait_id,
                        "pending_input": pending,
                    }
                ).encode(),
            )
        elif path in ("/api/v1/recommend/cancel", "/api/v1/recommend/stream"):
            req = Request(
                self.url + path,
                data=json.dumps(data).encode(),
                headers={"Content-Type": "application/json", "X-API-Key": self.api_key},
            )
            try:
                with urlopen(req, timeout=10) as response:
                    code, media, raw = (
                        response.status,
                        response.headers["Content-Type"],
                        response.read(),
                    )
            except HTTPError as error:
                code, media, raw = (
                    error.code,
                    error.headers["Content-Type"],
                    error.read(),
                )
            if path.endswith("/cancel") and code == 200:
                assert json.loads(raw)["wait_id"] == self.wait_id
                if not self.allow_replies.is_set():
                    self.dropped_receipt.set()
                    exchange.close_connection = True
                    return True
                self.forwarded_receipts += 1
        else:
            return False
        exchange.send_response(code)
        exchange.send_header("Content-Type", media)
        exchange.send_header("Content-Length", str(len(raw)))
        exchange.end_headers()
        exchange.wfile.write(raw)
        return True

    def before_restart(self, base, token, check):
        code, raw = request(base, "/api/v1/conversations", "POST", {}, token)
        check("created cancellation test conversation", code == 201)
        self.session = json.loads(raw)["conversation_id"]
        code, raw = request(
            base,
            "/api/v1/recommend",
            "POST",
            {
                "conversation_id": self.session,
                "query": self.waiting_query,
            },
            token,
        )
        wait = json.loads(raw)
        check(
            "both sides identified the waiting round",
            code == 200 and wait["wait_id"] == self.wait_id,
        )
        self.task_id = wait["task_id"]
        code, raw = request(
            base,
            f"/api/v1/recommend/tasks/{self.task_id}/cancel",
            "POST",
            {"wait_id": self.wait_id},
            token,
        )
        check(
            "Spring reported cancellation pending after its lost reply",
            code == 503 and json.loads(raw)["code"] == "cancel_pending",
        )
        check(
            "fault proxy discarded a successful FastAPI receipt",
            self.dropped_receipt.wait(timeout=15),
        )
        self.receipt_checkpoint, values = self.checkpoint()
        check(
            "independent SQLite connection read the committed cancellation receipt",
            values["execution_cancelled"]
            and values["cancelled_wait_id"] == self.wait_id
            and values["pending_input"] is None,
        )
        code, raw = request(base, f"/api/v1/tasks/{self.task_id}", token=token)
        state = json.loads(raw)
        check(
            "PostgreSQL retained the unresolved cancellation",
            code == 200
            and state["status"] == "PENDING_INPUT"
            and state["cancel_pending"]
            and self.forwarded_receipts == 0,
        )

    def accept_replies(self):
        self.allow_replies.set()

    def after_restart(self, base, token, check):
        deadline = time.monotonic() + 20
        while True:
            code, raw = request(base, f"/api/v1/tasks/{self.task_id}", token=token)
            state = json.loads(raw)
            if state.get("status") == "CANCELLED" or time.monotonic() >= deadline:
                break
            time.sleep(0.1)
        check(
            "replacement JVM reconciled without another user cancellation",
            code == 200
            and state["status"] == "CANCELLED"
            and state["wait_id"] == self.wait_id
            and not state["cancel_pending"]
            and self.forwarded_receipts > 0,
        )
        check(
            "retry replayed the original SQLite checkpoint without writing another",
            self.checkpoint()[0] == self.receipt_checkpoint,
        )
        code, raw = request(
            base,
            "/api/chat/stream",
            "POST",
            {
                "conversation_id": self.session,
                "messages": [{"role": "user", "content": self.next_query}],
            },
            token,
        )
        check(
            "same conversation accepted a new generation via Agent preflight",
            code == 200
            and any(event["type"] == "final" for event in frames(raw))
            and self.followups == 1,
        )
        _, raw = request(
            base, f"/api/v1/conversations/{self.session}/tasks", token=token
        )
        check(
            "exactly one new task",
            sorted(t["status"] for t in json.loads(raw)) == ["CANCELLED", "DONE"],
        )
        _, raw = request(base, f"/api/session-state/{self.session}", token=token)
        check(
            "new user message persisted exactly once",
            sum(
                m["role"] == "user" and m["content"] == self.next_query
                for m in json.loads(raw)["messages"]
            )
            == 1,
        )


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--build", action="store_true")
    args = parser.parse_args()
    credentials = dict(
        line.split("=", 1)
        for line in initialize().read_text().splitlines()
        if "=" in line
    )
    with tempfile.TemporaryDirectory() as directory, ExitStack() as stack:
        stack.enter_context(isolated_database())
        probe = CancellationProbe(directory, credentials["AGENT_API_KEY"], stack)
        run(args.build, 0, postgres_restart=True, cancel_probe=probe)
