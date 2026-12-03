"""Exercise a single chat task against a deterministic business API in Chromium."""

import json
from collections import Counter
from urllib.parse import urlsplit

from playwright.sync_api import Page, Route, expect


CONVERSATION = "smoke-conversation"
TASK = "smoke-task"
INTERRUPTION = "deployment-platform"
IDS = {"conversation_id": CONVERSATION, "task_id": TASK}
ARTIFACT = "".join(f"{i:04x}" for i in range(125))  # One uninterrupted 500-character identifier.
QUESTION = f"Recommend a local deployment tool for this artifact: {ARTIFACT}"
PROMPT = f"Which platform will run this artifact? {ARTIFACT}"
DRAFT = "Ubuntu Linux on an air-gapped workstation."
ANSWER = f"Use Podman for the offline Linux deployment. Artifact: {ARTIFACT}"
QUESTIONS = [
    f"What are your requirements for {topic}?"
    for topic in (
        "platform support", "offline installation", "image storage", "network access",
        "deployment size", "CPU architecture", "GPU support", "disk space",
        "secret storage", "audit logs", "team access", "dependency updates",
        "backups", "rollbacks", "metrics", "logging", "build time", "testing",
        "availability", "licensing",
    )
]


def send_events(route: Route, *events: tuple[str, dict]) -> None:
    frames = [
        f"event: {name}\ndata: {json.dumps({**IDS, **data})}\n\n"
        for name, data in events
    ]
    route.fulfill(content_type="text/event-stream", body="".join(frames))


def run_scenario(page: Page, origin: str, width: int, capture, check_layout) -> None:
    """Run the same real UI interactions in a fresh page for each viewport."""
    user = {"id": "smoke-reader", "username": "reviewer"}
    status_path = f"/api/v1/tasks/{TASK}"
    clarify_path = "/api/v1/recommend/clarify/stream"
    calls = []
    counts = Counter()

    def business_api(route: Route) -> None:
        req = route.request
        path = urlsplit(req.url).path
        method = req.method
        if (method, path) == ("POST", "/api/auth/login"):
            route.fulfill(json={"user": user, "token_type": "Bearer", "access_token": "smoke-token", "expires_in": 1800})
            return
        if (method, path) == ("GET", "/api/auth/me"):
            route.fulfill(json=user)
            return

        calls.append((method, path, req.post_data_json))
        counts[(method, path)] += 1
        if (method, path) == ("POST", "/api/chat/stream"):
            send_events(route, ("meta", {"status": "GENERATING"}), ("awaiting_confirmation", {"sub_questions": QUESTIONS}))
        elif (method, path) == ("POST", "/api/chat/confirm/stream"):
            # The server accepted the confirmation, but the browser lost its response.
            route.abort("internetdisconnected")
        elif (method, path) == ("GET", status_path):
            if counts[(method, path)] == 1:
                route.abort("internetdisconnected")
            else:
                route.fulfill(json={**IDS, "status": "PENDING_INPUT", "pending_input": {
                    "clarification_id": INTERRUPTION, "kind": "execution", "prompt": PROMPT,
                }})
        elif (method, path) == ("POST", clarify_path):
            if counts[(method, path)] == 1:
                # This attempt never reached the server. The same interruption remains open.
                route.abort("internetdisconnected")
            else:
                send_events(route, ("meta", {"status": "GENERATING"}), ("final", {"status": "success", "final_answer": ANSWER}))
        else:
            route.fulfill(status=404, json={"detail": f"Unexpected smoke request: {method} {path}"})

    page.route(f"{origin}/api/**", business_api)
    page.goto(f"{origin}/login")
    page.get_by_label("用户名 / Username").fill(user["username"])
    page.get_by_label("密码 / Password").fill("smoke-only")
    page.get_by_role("button", name="进入工作空间 →").click()

    composer = page.get_by_placeholder("ask any questions")
    send = page.get_by_role("button", name="Send", exact=True)
    chat_selector = "div:has(> div > label.routingMode)"
    chat_pane = page.locator(chat_selector)
    expect(composer).to_be_visible()
    expect(page.locator(".splash-container")).to_be_hidden(timeout=12000)
    if width == 768:
        page.wait_for_function(
            "selector => Math.abs(document.querySelector(selector).getBoundingClientRect().left) <= 1",
            arg=chat_selector,
        )
    check_layout(page, "chat", [composer, send], [chat_pane])
    expect(send).to_be_enabled()
    initial_chat_width = chat_pane.evaluate("el => el.clientWidth")
    if width == 1440:
        capture(page, "01-desktop-chat.png")
    composer.fill(QUESTION)
    send.click()

    confirm = page.get_by_role("button", name="Confirm and Continue")
    questions = page.locator(".hitlQuestionList")
    user_bubble = page.locator(".userMessage").first
    history = user_bubble.locator("..")
    expect(questions.get_by_role("listitem")).to_have_text(QUESTIONS)
    expect(user_bubble).to_have_text(QUESTION)
    expect(send).to_be_disabled()
    current_chat_width = chat_pane.evaluate("el => el.clientWidth")
    assert abs(current_chat_width - initial_chat_width) <= 1, (
        f"{width}px / confirm: the conversation title resized the chat pane "
        f"from {initial_chat_width}px to {current_chat_width}px"
    )
    # Scroll only the list, then restore its position for the screenshot.
    last_question_reachable = questions.evaluate("""list => {
      list.scrollTop = list.scrollHeight
      const visible = list.scrollTop > 0 && list.lastElementChild.getBoundingClientRect().bottom
        <= list.getBoundingClientRect().bottom + 1
      list.scrollTop = 0
      return visible
    }""")
    assert last_question_reachable, "All 20 questions must be reachable within the scrollable list"
    check_layout(page, "confirm", [confirm], [chat_pane, page.locator(".hitlPanel"), questions, user_bubble, history])
    if width == 1440:
        capture(page, "02-desktop-confirm.png")
    confirm.click()

    check = page.get_by_role("button", name="Check confirmation status")
    alert = page.get_by_role("alert")
    expect(alert).to_contain_text("Could not verify confirmation")
    expect(confirm).to_have_count(0)
    expect(send).to_be_disabled()
    check_layout(page, "offline", [check], [chat_pane, alert])
    if width == 1440:
        capture(page, "03-desktop-offline.png")
    check.click()

    panel = page.get_by_role("region", name="Add details to continue")
    details = panel.get_by_role("textbox", name="Additional details")
    resume = panel.get_by_role("button", name="Continue with details")
    cancel = panel.get_by_role("button", name="Cancel this task")
    prompt = panel.get_by_text(PROMPT, exact=True)
    expect(prompt).to_be_visible()
    expect(check).to_have_count(0)
    expect(alert).to_have_count(0)
    details.fill(DRAFT)
    check_layout(page, "clarify", [details, resume, cancel], [chat_pane, panel, prompt])
    resume.click()
    expect(alert).to_be_visible()
    expect(details).to_have_value(DRAFT)
    expect(send).to_be_disabled()
    expect(details).to_be_editable()
    expect(resume).to_be_enabled()
    expect(cancel).to_be_enabled()
    check_layout(page, "draft", [details, resume, cancel], [chat_pane, panel, prompt, alert])
    if width == 768:
        capture(page, "04-narrow-draft.png")
    resume.click()

    assistant = page.locator(".assistantMessage")
    expect(assistant).to_have_count(1)
    expect(assistant).to_have_text(ANSWER)
    expect(page.locator(".userMessage")).to_have_text([QUESTION, DRAFT])
    expect(panel).to_have_count(0)
    expect(alert).to_have_count(0)
    expect(composer).to_be_editable()
    expect(send).to_be_enabled()
    check_layout(page, "answer", [composer, send], [chat_pane, history, assistant, user_bubble])
    if width == 768:
        capture(page, "05-narrow-answer.png")

    expected_calls = [
        ("POST", "/api/chat/stream"), ("POST", "/api/chat/confirm/stream"),
        ("GET", status_path), ("GET", status_path), ("POST", clarify_path), ("POST", clarify_path),
    ]
    actual_calls = [(method, path) for method, path, _ in calls]
    assert actual_calls == expected_calls, f"Unexpected business request sequence: {actual_calls}"
    assert calls[0][2]["messages"] == [{"role": "user", "content": QUESTION}]
    confirm_body = calls[1][2]
    assert confirm_body["task_id"] == TASK and confirm_body["conversation_id"] == CONVERSATION
    assert confirm_body["action"] == "confirm" and confirm_body["sub_questions"] == QUESTIONS
    expected_answer = {"task_id": TASK, "clarification_id": INTERRUPTION, "answer": DRAFT}
    assert [body for _, path, body in calls if path == clarify_path] == [expected_answer, expected_answer]
