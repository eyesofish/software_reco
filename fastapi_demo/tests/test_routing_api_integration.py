"""Real LangGraph pause, resume and cancellation using memory or SQLite checkpoints."""

import asyncio
import json
import sqlite3
import threading
import time
from types import SimpleNamespace
from typing import TypedDict
from unittest.mock import AsyncMock, Mock

import pytest
from fastapi import HTTPException
from langgraph.checkpoint.memory import MemorySaver
from langgraph.checkpoint.sqlite import SqliteSaver
from langgraph.config import get_stream_writer
from langgraph.graph import END, START, StateGraph
from langgraph.types import Command, interrupt

from app.api.v1 import routing_api as api
from app.api.v1.handlers import recommend_orchestrator as orchestration
from app.api.v1.models import (
    CancelWaitingRequest,
    ClarificationRequest,
    RecommendationConfirmRequest,
    RecommendationRequest,
)
from app.api.v1.stream_utils import _execution_budget, run_agent_async
from evaluation.performance_metrics import SSEParser
from software_recommend_system import execution_control
from software_recommend_system.intent_routing import RoutingResolution, RoutingSnapshot


class Flow(TypedDict, total=False):
    session_id: str
    user_query: str
    timeout_budget: float
    active_elapsed_ms: int
    pending_input: dict | None
    awaiting_human_confirmation: bool
    human_confirmation_done: bool
    pending_sub_questions: list[str]
    execution_cancelled: bool
    wait_id: str | None
    cancelled_wait_id: str | None
    final_answer: str
    evidence_incomplete: bool
    mode: str
    coverage: float
    route_decisions: list
    dynamic_stop_reason: str


def graph_with_pause(calls, *, first="input", second=None, incomplete=False, saver=None):
    graph = StateGraph(Flow)

    def decide(state):
        calls["decide"] += 1
        time.sleep(0.01)
        return {
            "pending_input": None
            if first == "confirmation"
            else {"clarification_id": "clarify-1", "prompt": "Which constraint?"}
        }

    def pause(state):
        calls["pause"] += 1
        if first == "confirmation":
            interrupt({"type": "human_confirmation", "sub_questions": ["q1"]})
        else:
            reply = interrupt({"type": "awaiting_input", "pending_input": state["pending_input"]})
            assert reply["clarification_id"] == "clarify-1"
        return {"pending_input": None}

    def next_pause(state):
        if second == "input":
            interrupt({"type": "awaiting_input", "pending_input": {"clarification_id": "clarify-2", "prompt": "More?"}})
        elif second == "confirmation":
            interrupt({"type": "human_confirmation", "sub_questions": ["q2"]})
        return {}

    def finish(state):
        calls["finish"] += 1
        get_stream_writer()({"type": "token", "delta": "An answer"})
        return {
            "final_answer": "An answer",
            "mode": "rag",
            "coverage": 0.5,
            "evidence_incomplete": incomplete,
            "dynamic_stop_reason": "test_gap" if incomplete else "",
        }

    graph.add_node("decide", decide)
    graph.add_node("pause", pause)
    graph.add_node("next_pause", next_pause)
    graph.add_node("finish", finish)
    graph.add_edge(START, "decide")
    graph.add_edge("decide", "pause")
    graph.add_edge("pause", "next_pause")
    graph.add_edge("next_pause", "finish")
    graph.add_edge("finish", END)
    return graph.compile(checkpointer=saver if saver is not None else MemorySaver())


@pytest.fixture
def durable_saver(tmp_path):
    with SqliteSaver.from_conn_string(str(tmp_path / "checkpoints.sqlite")) as saver:
        yield saver


@pytest.fixture
def no_writes(monkeypatch):
    append = Mock()
    memory = Mock()
    monkeypatch.setattr(api, "_append_session_message_once", append)
    monkeypatch.setattr(orchestration, "_append_session_message_once", append)
    monkeypatch.setattr(orchestration, "_safe_write_turn_memories", memory)
    return append, memory


def settings(**changes):
    values = {
        "JEV_TIMEOUT_SECONDS": 8,
        "ROUTING_DEPLOYMENT_MODE": "live",
        "ROUTING_TRAFFIC_PERCENT": 100,
        "ROUTING_AUTO_SESSION_APPROVED": True,
        "ROUTING_GATE_REPORT": "missing-report.json",
        "DYNAMIC_ROUTING_ENABLE": True,
    }
    values.update(changes)
    return SimpleNamespace(**values)


@pytest.mark.asyncio
async def test_unresolved_route_needs_evidence_not_only_operator_latch(monkeypatch):
    monkeypatch.setattr(api, "settings", settings())
    resolver = Mock(side_effect=AssertionError("not approved"))
    monkeypatch.setattr(api, "resolve_routing", resolver)
    response = await api.routing_resolve(RoutingSnapshot(query="continue", current_conversation_id="s1"))
    assert response.status == "routing_clarification"
    resolver.assert_not_called()


@pytest.mark.asyncio
async def test_preflight_timeout_is_bounded_and_retains_structured_target(monkeypatch):
    monkeypatch.setattr(api, "settings", settings(JEV_TIMEOUT_SECONDS=0.02))

    def slow(snapshot):
        time.sleep(0.15)
        return RoutingResolution(snapshot_id=snapshot.snapshot_id, target="existing", target_session_id="wrong")

    monkeypatch.setattr(api, "resolve_routing", slow)
    started = time.monotonic()
    response = await api.bounded_resolve(RoutingSnapshot(query="q", binding="existing", target_session_id="fixed"))
    assert time.monotonic() - started < 0.12
    assert response.target_session_id == "fixed"
    assert response.mode == "rag"
    assert response.source == "fallback"


@pytest.mark.asyncio
async def test_preflight_cancellation_does_not_turn_into_rag(monkeypatch):
    monkeypatch.setattr(api, "settings", settings())
    monkeypatch.setattr(api, "resolve_routing", lambda snapshot: time.sleep(0.1))
    task = asyncio.create_task(api.bounded_resolve(RoutingSnapshot(binding="new", query="q")))
    await asyncio.sleep(0.01)
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task


@pytest.mark.asyncio
async def test_pause_budget_excludes_user_wait_and_decision_is_not_replayed(monkeypatch, no_writes):
    calls = {"decide": 0, "pause": 0, "finish": 0}
    graph = graph_with_pause(calls)
    config = {"configurable": {"thread_id": "budget-pause"}}
    result = await run_agent_async(
        graph,
        {"session_id": "budget-pause", "timeout_budget": 1.0, "active_elapsed_ms": 200, "user_query": "q"},
        config=config,
    )
    assert result["__interrupt__"]
    values = graph.get_state(config).values
    assert values["active_elapsed_ms"] >= 200
    remaining_before, spent_before = _execution_budget(graph, Command(resume={}), config)
    await asyncio.sleep(0.12)
    remaining_after, spent_after = _execution_budget(graph, Command(resume={}), config)
    assert remaining_before == remaining_after
    assert spent_before == spent_after
    monkeypatch.setattr(api, "_graph", lambda: graph)
    response = await api.clarify_stream(
        ClarificationRequest(
            session_id="budget-pause",
            clarification_id="clarify-1",
            answer="cost limit 10",
        )
    )
    frames = [frame async for frame in response.body_iterator]
    assert "event: resume_accepted" in frames[0]
    assert any("event: token" in frame for frame in frames)
    assert "event: final" in frames[-1]
    assert calls == {"decide": 1, "pause": 2, "finish": 1}
    assert graph.get_state(config).values["active_elapsed_ms"] < 500
    with pytest.raises(HTTPException) as stale:
        await api.clarify(ClarificationRequest(session_id="budget-pause", clarification_id="clarify-1", answer="again"))
    assert stale.value.status_code == 409


@pytest.mark.asyncio
@pytest.mark.parametrize("second,terminal", [("confirmation", "awaiting_confirmation"), ("input", "awaiting_input")])
async def test_resume_stream_stops_at_each_kind_of_nested_interrupt(monkeypatch, no_writes, second, terminal):
    calls = {"decide": 0, "pause": 0, "finish": 0}
    graph = graph_with_pause(calls, second=second)
    session = "nested-" + second
    await run_agent_async(graph, {"timeout_budget": 3}, config={"configurable": {"thread_id": session}})
    monkeypatch.setattr(api, "_graph", lambda: graph)
    response = await api.clarify_stream(
        ClarificationRequest(session_id=session, clarification_id="clarify-1", answer="x")
    )
    frames = [frame async for frame in response.body_iterator]
    assert f"event: {terminal}" in frames[-1]
    saved = graph.get_state({"configurable": {"thread_id": session}}).values["wait_id"]
    assert saved and json.loads(frames[-1].splitlines()[1].removeprefix("data: "))["wait_id"] == saved
    assert not any("event: final" in frame for frame in frames)
    assert calls["finish"] == 0
    no_writes[1].assert_not_called()


@pytest.mark.asyncio
async def test_cancel_after_lost_reply_replays_sqlite_receipt_on_reopen(monkeypatch, tmp_path):
    calls = {"decide": 0, "pause": 0, "finish": 0}
    session = "lost-cancel-response"
    config = {"configurable": {"thread_id": session}}
    request = CancelWaitingRequest(session_id=session, clarification_id="clarify-1", wait_id="clarify-1")
    database = str(tmp_path / "checkpoints.sqlite")
    with SqliteSaver.from_conn_string(database) as saver:
        graph = graph_with_pause(calls, saver=saver)
        monkeypatch.setattr(api, "_graph", lambda: graph)
        await run_agent_async(graph, {"timeout_budget": 3}, config=config)
        await api.cancel_waiting(request)  # The remote write succeeds; discard the HTTP response.
    with SqliteSaver.from_conn_string(database) as saver:
        graph = graph_with_pause(calls, saver=saver)
        before = graph.get_state(config)
        assert before.values["execution_cancelled"] is True
        assert before.values["pending_input"] is None
        receipt = await api.cancel_waiting(request)
        assert receipt == {"status": "CANCELLED", "session_id": session, "wait_id": "clarify-1"}
        assert graph.get_state(config).config == before.config


@pytest.mark.asyncio
@pytest.mark.parametrize("stream", [False, True])
async def test_confirmation_receipt_cannot_cancel_next_turn_with_same_questions(monkeypatch, tmp_path, stream):
    from app.api.v1 import routes

    calls = {"decide": 0, "pause": 0, "finish": 0}
    session = "cancel-confirmation"
    config = {"configurable": {"thread_id": session}}
    database = str(tmp_path / "checkpoints.sqlite")
    monkeypatch.setattr(routes, "_upsert_name_fact_from_query", Mock(return_value={}))
    monkeypatch.setattr(routes, "_append_session_messages", Mock())
    monkeypatch.setattr(routes, "_append_session_message_once", Mock())
    monkeypatch.setattr(orchestration, "_append_session_message_once", Mock())
    monkeypatch.setattr(routes, "_safe_build_memory_context", Mock(return_value=[]))
    monkeypatch.setattr(routes, "_prepare_pinned_request", AsyncMock(return_value=("legacy", "q", "q", [], [])))

    def install(graph):
        monkeypatch.setattr(routes, "AGENT", graph)
        monkeypatch.setattr(orchestration, "AGENT", graph)

    async def start(graph, query):
        request = RecommendationRequest(session_id=session, query=query, routing_prechecked=True)
        if stream:
            response = await routes.stream_software_recommendation(request)
            frames = []
            async for frame in response.body_iterator:
                if frame.startswith("event: awaiting_confirmation"):
                    wait_id = json.loads(frame.splitlines()[1].removeprefix("data: "))["wait_id"]
                    assert wait_id == graph.get_state(config).values["wait_id"]
                    frames.append(wait_id)
            assert len(set(frames)) == 1
            return frames[0]
        response = await routes.get_software_recommendation(request)
        assert response.awaiting_human_confirmation
        assert response.wait_id and response.wait_id == graph.get_state(config).values["wait_id"]
        return response.wait_id

    with SqliteSaver.from_conn_string(database) as saver:
        graph = graph_with_pause(calls, first="confirmation", saver=saver)
        install(graph)
        first = await start(graph, "first")
        request = CancelWaitingRequest(session_id=session, wait_id=first)
        await api.cancel_waiting(request)
    with SqliteSaver.from_conn_string(database) as saver:
        graph = graph_with_pause(calls, first="confirmation", saver=saver)
        install(graph)
        assert (await api.cancel_waiting(request))["wait_id"] == first
        with pytest.raises(HTTPException) as late_confirmation:
            await api.reserve_resume(session, kind="confirmation")
        assert late_confirmation.value.status_code == 409
        second = await start(graph, "second")
        assert second != first
        before = graph.get_state(config)
        with pytest.raises(HTTPException) as old_cancel:
            await api.cancel_waiting(request)
        assert old_cancel.value.detail == {"code": "stale_wait"}
        assert graph.get_state(config).config == before.config
        assert before.values["wait_id"] == second
        _, lease = await api.reserve_resume(session, kind="confirmation")
        lease.release()


@pytest.mark.asyncio
async def test_recover_legacy_input_receipt_only_with_matching_parent(monkeypatch, durable_saver):
    graph = graph_with_pause({"decide": 0, "pause": 0, "finish": 0}, saver=durable_saver)
    session = "legacy-input"
    config = {"configurable": {"thread_id": session}}
    await run_agent_async(graph, {"timeout_budget": 3}, config=config)
    monkeypatch.setattr(api, "_graph", lambda: graph)
    graph.update_state(config, {"wait_id": None})
    graph.update_state(config, {"execution_cancelled": True, "pending_input": None})
    old = graph.get_state(config)
    with pytest.raises(HTTPException) as mismatch:
        await api.cancel_waiting(CancelWaitingRequest(session_id=session, clarification_id="another"))
    assert mismatch.value.detail == {"code": "stale_wait"}
    assert graph.get_state(config).config == old.config
    receipt = await api.cancel_waiting(CancelWaitingRequest(session_id=session, clarification_id="clarify-1"))
    assert receipt["wait_id"] == graph.get_state(config).values["cancelled_wait_id"] == "clarify-1"


@pytest.mark.asyncio
async def test_legacy_unidentified_confirmation_can_still_be_confirmed(monkeypatch, durable_saver):
    graph = graph_with_pause({"decide": 0, "pause": 0, "finish": 0}, first="confirmation", saver=durable_saver)
    session = "legacy-confirmation"
    config = {"configurable": {"thread_id": session}}
    await run_agent_async(graph, {"timeout_budget": 3}, config=config)
    graph.update_state(config, {"wait_id": None})
    monkeypatch.setattr(api, "_graph", lambda: graph)
    before = graph.get_state(config)
    for wait_id in (None, "unrelated"):
        with pytest.raises(HTTPException) as rejected:
            await api.cancel_waiting(CancelWaitingRequest(session_id=session, wait_id=wait_id))
        assert rejected.value.detail == {"code": "stale_wait"}
    assert graph.get_state(config).config == before.config
    _, lease = await api.reserve_resume(session, kind="confirmation")
    lease.release()


@pytest.mark.asyncio
@pytest.mark.parametrize("memory_backend", ["MemorySaver", "in-memory SQLite"])
async def test_memory_only_checkpoint_cannot_acknowledge_durable_cancellation(monkeypatch, memory_backend):
    with SqliteSaver.from_conn_string(":memory:") as memory_sqlite:
        saver = MemorySaver() if memory_backend == "MemorySaver" else memory_sqlite
        graph = graph_with_pause({"decide": 0, "pause": 0, "finish": 0}, saver=saver)
        config = {"configurable": {"thread_id": "no-durability"}}
        await run_agent_async(graph, {"timeout_budget": 3}, config=config)
        monkeypatch.setattr(api, "_graph", lambda: graph)
        with pytest.raises(HTTPException) as unavailable:
            await api.cancel_waiting(CancelWaitingRequest(session_id="no-durability", wait_id="clarify-1"))
        assert unavailable.value.status_code == 503
        assert graph.get_state(config).values["pending_input"]["clarification_id"] == "clarify-1"


@pytest.mark.asyncio
async def test_missing_or_unreadable_checkpoint_remains_retryable(monkeypatch, durable_saver):
    graph = graph_with_pause({"decide": 0, "pause": 0, "finish": 0}, saver=durable_saver)
    monkeypatch.setattr(api, "_graph", lambda: graph)
    request = CancelWaitingRequest(session_id="unknown-session", wait_id="wait")
    with pytest.raises(HTTPException) as missing:
        await api.cancel_waiting(request)
    assert missing.value.status_code == 503
    assert missing.value.detail == "checkpoint_unavailable"
    monkeypatch.setattr(graph, "get_state", Mock(side_effect=sqlite3.DatabaseError("unreadable checkpoint")))
    with pytest.raises(HTTPException) as unreadable:
        await api.cancel_waiting(request)
    assert unreadable.value.status_code == 503
    assert unreadable.value.detail == "checkpoint_unavailable"


@pytest.mark.asyncio
async def test_disconnected_canceller_holds_session_until_checkpoint_write_finishes(monkeypatch, durable_saver):
    graph = graph_with_pause({"decide": 0, "pause": 0, "finish": 0}, saver=durable_saver)
    session = "disconnect-during-write"
    config = {"configurable": {"thread_id": session}}
    await run_agent_async(graph, {"timeout_budget": 3}, config=config)
    monkeypatch.setattr(api, "_graph", lambda: graph)
    entered, release = threading.Event(), threading.Event()
    update = graph.update_state

    def pause_after_write(*args):
        result = update(*args)
        entered.set()
        assert release.wait(5)
        return result

    monkeypatch.setattr(graph, "update_state", pause_after_write)
    request = CancelWaitingRequest(session_id=session, wait_id="clarify-1")
    client = asyncio.create_task(api.cancel_waiting(request))
    try:
        assert await asyncio.to_thread(entered.wait, 5)
        client.cancel()
        with pytest.raises(asyncio.CancelledError):
            await client
        with pytest.raises(HTTPException) as busy:
            await api.cancel_waiting(request)
        assert busy.value.detail == {"code": "busy"}
    finally:
        release.set()
    async with asyncio.timeout(5):
        while api._RESUME_LOCKS[session].locked():
            await asyncio.sleep(0.001)
    assert (await api.cancel_waiting(request))["status"] == "CANCELLED"


@pytest.mark.asyncio
async def test_pending_input_guard_and_cancelled_stale_requests(monkeypatch, no_writes, durable_saver):
    calls = {"decide": 0, "pause": 0, "finish": 0}
    graph = graph_with_pause(calls, saver=durable_saver)
    session = "guard-pause"
    await run_agent_async(graph, {"timeout_budget": 3}, config={"configurable": {"thread_id": session}})
    monkeypatch.setattr(api, "_graph", lambda: graph)
    with pytest.raises(HTTPException) as blocked:
        await api.preflight(RecommendationRequest(session_id=session, query="new question"))
    assert blocked.value.status_code == 409
    with pytest.raises(HTTPException) as confirmation:
        await api.reserve_resume(session, kind="confirmation")
    assert confirmation.value.status_code == 409
    await api.cancel_waiting(CancelWaitingRequest(session_id=session, clarification_id="clarify-1"))
    with pytest.raises(HTTPException) as cancelled:
        await api.clarify(ClarificationRequest(session_id=session, clarification_id="clarify-1", answer="late"))
    assert cancelled.value.status_code == 409
    no_writes[0].assert_not_called()


@pytest.mark.asyncio
async def test_incomplete_final_is_not_written_to_long_term_memory(monkeypatch, no_writes):
    calls = {"decide": 0, "pause": 0, "finish": 0}
    graph = graph_with_pause(calls, incomplete=True)
    session = "incomplete-pause"
    await run_agent_async(graph, {"timeout_budget": 3}, config={"configurable": {"thread_id": session}})
    monkeypatch.setattr(api, "_graph", lambda: graph)
    response = await api.clarify(ClarificationRequest(session_id=session, clarification_id="clarify-1", answer="x"))
    assert response.status == "incomplete"
    assert response.stop_reason == "test_gap"
    no_writes[1].assert_not_called()


@pytest.mark.asyncio
async def test_double_stream_release_cannot_unlock_another_resume():
    raw = asyncio.Lock()
    await raw.acquire()
    lease = api.ResumeLease(raw)
    api.release_resume(lease)
    await raw.acquire()
    api.release_resume(lease)
    assert raw.locked()
    raw.release()


@pytest.mark.asyncio
@pytest.mark.parametrize("resume", [False, True], ids=["initial", "resume"])
@pytest.mark.parametrize(
    "failure,reason",
    [
        (execution_control.RunCapacityExceeded, "capacity_exceeded"),
        (execution_control.SessionRunConflict, "session_conflict"),
    ],
)
async def test_stream_rejects_run_with_specific_terminal_error(monkeypatch, tmp_path, resume, failure, reason):
    from app.api.v1 import routes

    session = "rejected-run"
    graph = graph_with_pause({"decide": 0, "pause": 0, "finish": 0}, first="confirmation")
    monkeypatch.setattr(routes, "AGENT", graph)
    if resume:
        await run_agent_async(graph, {"timeout_budget": 5}, config={"configurable": {"thread_id": session}})
        response = await routes.confirm_software_recommendation_stream(RecommendationConfirmRequest(session_id=session))
        expected_events = ["resume_accepted", "meta", "error"]
    else:
        monkeypatch.setattr(routes.settings, "SESSION_STATE_FILE", str(tmp_path / "sessions.json"))
        monkeypatch.setattr(routes.settings, "SESSION_STATE_DB", str(tmp_path / "sessions.sqlite3"))
        monkeypatch.setattr(routes.settings, "KB_MANIFEST_PATH", str(tmp_path / "manifest.sqlite3"))
        monkeypatch.setattr(routes.settings, "FEATURE_LAYERED_MEMORY", False)
        response = await routes.stream_software_recommendation(
            RecommendationRequest(session_id=session, query="Recommend a database", routing_prechecked=True)
        )
        expected_events = ["meta", "error"]

    monkeypatch.setattr(execution_control, "_begin_run", Mock(side_effect=failure))
    body = "".join([frame async for frame in response.body_iterator])
    events = SSEParser().feed(body.encode(), final=True)
    assert [event for event, _ in events] == expected_events
    assert events[-1][1]["stop_reason"] == reason
    assert events[-1][1]["session_id"] == session


@pytest.mark.asyncio
@pytest.mark.parametrize("stream", [False, True])
@pytest.mark.parametrize("shortcut", [False, True])
async def test_old_confirmation_preserves_nested_task_input(monkeypatch, no_writes, stream, shortcut):
    from app.api.v1 import routes

    calls = {"decide": 0, "pause": 0, "finish": 0}
    graph = graph_with_pause(calls, first="confirmation", second="input")
    session = f"confirm-nested-{stream}-{shortcut}"
    await run_agent_async(graph, {"timeout_budget": 3}, config={"configurable": {"thread_id": session}})
    monkeypatch.setattr(api, "_graph", lambda: graph)
    monkeypatch.setattr(routes, "AGENT", graph)
    monkeypatch.setattr(api, "resolve_routing", Mock(side_effect=AssertionError("resume must skip classification")))
    if shortcut:
        endpoint = routes.stream_software_recommendation if stream else routes.get_software_recommendation
        request = RecommendationRequest(session_id=session, query="确认")
    else:
        endpoint = routes.confirm_software_recommendation_stream if stream else routes.confirm_software_recommendation
        request = RecommendationConfirmRequest(session_id=session)
    response = await endpoint(request)
    if stream:
        frames = [frame async for frame in response.body_iterator]
        assert "event: resume_accepted" in frames[0]
        assert "event: awaiting_input" in frames[-1]
        assert not any("event: final" in frame for frame in frames)
    else:
        assert response.status == "awaiting_input"
        assert response.pending_input["clarification_id"] == "clarify-2"
        assert response.wait_id == graph.get_state({"configurable": {"thread_id": session}}).values["wait_id"]
    assert calls["decide"] == 1
    assert calls["finish"] == 0
    no_writes[1].assert_not_called()


@pytest.mark.asyncio
async def test_no_pending_short_confirmation_does_not_create_session_or_classify(monkeypatch):
    from app.api.v1 import routes

    monkeypatch.setattr(api, "resolve_routing", Mock(side_effect=AssertionError("no classification")))
    monkeypatch.setattr(routes, "_upsert_name_fact_from_query", Mock(side_effect=AssertionError("no session write")))
    response = await routes.get_software_recommendation(RecommendationRequest(query="确认"))
    assert response.status == "success"
    assert response.session_id is None
    assert "没有待确认任务" in response.final_answer


def test_cohort_uses_same_unsigned_sha256_bucket_as_java(monkeypatch):
    monkeypatch.setattr(api, "settings", settings(ROUTING_TRAFFIC_PERCENT=3))
    assert not api._in_cohort("owner-1:session-1")
    monkeypatch.setattr(api, "settings", settings(ROUTING_TRAFFIC_PERCENT=4))
    assert api._in_cohort("owner-1:session-1")
    assert not api._in_cohort("owner-1:new")


@pytest.mark.asyncio
async def test_multimodal_keeps_captured_kb_when_publication_changes(monkeypatch, tmp_path):
    from app.api.v1 import routes
    from software_recommend_system import kb_versions as kb

    monkeypatch.setattr(kb, "manifest_path", lambda: tmp_path / "manifest.sqlite3")
    store = kb.get_store()
    store.adopt_legacy(lambda: {})
    published = store.stage({})
    seen = []

    async def prepare(_request):
        seen.append(kb.current_snapshot_id())
        store.publish(published)
        seen.append(await asyncio.to_thread(kb.current_snapshot_id))
        await asyncio.sleep(0.01)
        return "q", "q", [], []

    monkeypatch.setattr(routes, "_prepare_multimodal_request", prepare)
    request = RecommendationRequest(query="q", execution_budget_seconds=1)
    pinned, *prepared = await routes._prepare_pinned_request(request)
    assert pinned == "legacy"
    assert seen == ["legacy", "legacy"]
    assert kb.capture_snapshot() == published
    assert kb.current_snapshot_id() is None
    assert prepared == ["q", "q", [], []]
    assert 0 < request.execution_budget_seconds < 1


@pytest.mark.asyncio
async def test_multimodal_preparation_obeys_remaining_deadline(monkeypatch, tmp_path):
    from app.api.v1 import routes
    from software_recommend_system import kb_versions as kb

    monkeypatch.setattr(kb, "manifest_path", lambda: tmp_path / "manifest.sqlite3")

    async def prepare(_request):
        await asyncio.sleep(0.2)

    monkeypatch.setattr(routes, "_prepare_multimodal_request", prepare)
    with pytest.raises(HTTPException) as stopped:
        await routes._prepare_pinned_request(RecommendationRequest(query="q", execution_budget_seconds=0.01))
    assert stopped.value.status_code == 408
    assert kb.current_snapshot_id() is None
