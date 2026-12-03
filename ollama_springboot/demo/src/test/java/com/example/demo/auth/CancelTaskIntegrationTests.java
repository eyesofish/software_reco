package com.example.demo.auth;

import com.fasterxml.jackson.databind.JsonNode;
import com.fasterxml.jackson.databind.ObjectMapper;
import com.sun.net.httpserver.HttpExchange;
import com.sun.net.httpserver.HttpServer;
import org.junit.jupiter.api.AfterAll;
import org.junit.jupiter.api.Test;
import org.junit.jupiter.api.io.TempDir;
import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.boot.test.context.SpringBootTest;
import org.springframework.boot.test.web.client.TestRestTemplate;
import org.springframework.http.*;
import org.springframework.jdbc.core.JdbcTemplate;
import org.springframework.test.context.DynamicPropertyRegistry;
import org.springframework.test.context.DynamicPropertySource;
import org.springframework.transaction.support.TransactionTemplate;

import java.io.IOException;
import java.net.InetSocketAddress;
import java.nio.charset.StandardCharsets;
import java.nio.file.Files;
import java.nio.file.Path;
import java.nio.file.StandardOpenOption;
import java.time.Duration;
import java.util.List;
import java.util.Map;
import java.util.concurrent.*;
import java.util.concurrent.atomic.AtomicInteger;

import static org.assertj.core.api.Assertions.assertThat;
import static org.awaitility.Awaitility.await;

@SpringBootTest(webEnvironment = SpringBootTest.WebEnvironment.RANDOM_PORT, properties = {
        "spring.datasource.url=${CHAT_TEST_DB_URL:jdbc:h2:mem:cancel_tests;DB_CLOSE_DELAY=-1}",
        "spring.flyway.url=${spring.datasource.url}",
        "spring.flyway.user=${spring.datasource.username}",
        "spring.flyway.password=${spring.datasource.password}",
        "spring.datasource.hikari.maximum-pool-size=1",
        "spring.datasource.hikari.connection-timeout=1000",
        "app.routing.mode=off",
        "app.cancel.reconcile-delay-ms=250",
        "app.cancel.retry-base-ms=1000",
        "app.cancel.http-timeout-ms=5000"
})
class CancelTaskIntegrationTests {
    private static final String WAIT = "input-1";
    private static final String CONFIRM = "confirm-1";
    private static final ObjectMapper JSON = new ObjectMapper();
    private static final Map<String, AgentCheckpoint> CHECKPOINTS = new ConcurrentHashMap<>();
    private static final ExecutorService AGENT_EXECUTOR = Executors.newVirtualThreadPerTaskExecutor();
    private static HttpServer agent;
    @TempDir Path directory;
    @Autowired TestRestTemplate http;
    @Autowired JdbcTemplate database;
    @Autowired TransactionTemplate transactions;

    /** The fake commits its own receipt before it can drop or delay an HTTP reply. */
    private static final class AgentCheckpoint {
        final Path receipt;
        final String waitId;
        final AtomicInteger writes = new AtomicInteger();
        final AtomicInteger attempts = new AtomicInteger();
        final CountDownLatch committed = new CountDownLatch(1);
        final CountDownLatch release = new CountDownLatch(1);
        volatile boolean dropReplies;
        volatile boolean wrongReceipt;
        volatile boolean remoteMovedToNextWait;

        AgentCheckpoint(Path directory, String waitId) {
            this.receipt = directory.resolve("receipt.json");
            this.waitId = waitId;
        }

        void cancel(HttpExchange exchange, JsonNode request) throws IOException {
            String session = request.path("session_id").asText();
            String wait = request.path("wait_id").asText(request.path("clarification_id").asText());
            attempts.incrementAndGet();
            if (remoteMovedToNextWait || !waitId.equals(wait) || (Files.exists(receipt) && !request.hasNonNull("wait_id"))) {
                reply(exchange, 409, Map.of("detail", Map.of("code", "stale_wait"))); return;
            }
            commitReceipt(session, wait);
            committed.countDown();
            try {
                if (!release.await(8, TimeUnit.SECONDS)) throw new IOException("Test did not release Agent response");
            } catch (InterruptedException interrupted) {
                Thread.currentThread().interrupt(); throw new IOException(interrupted);
            }
            if (dropReplies) {
                exchange.close(); return;
            }
            JsonNode durableReceipt = JSON.readTree(Files.readAllBytes(receipt));
            reply(exchange, 200, wrongReceipt
                    ? Map.of("status", "CANCELLED", "session_id", session, "wait_id", "another-round")
                    : durableReceipt);
        }

        private synchronized void commitReceipt(String session, String wait) throws IOException {
            if (Files.exists(receipt)) return;
            Files.write(receipt, JSON.writeValueAsBytes(Map.of("status", "CANCELLED", "session_id", session,
                    "wait_id", wait)), StandardOpenOption.CREATE_NEW);
            writes.incrementAndGet();
        }
    }

    @DynamicPropertySource
    static void properties(DynamicPropertyRegistry registry) throws IOException {
        agent = HttpServer.create(new InetSocketAddress("127.0.0.1", 0), 0);
        agent.setExecutor(AGENT_EXECUTOR);
        agent.createContext("/api/v1/recommend", exchange -> {
            JsonNode request = JSON.readTree(exchange.getRequestBody());
            String session = request.path("session_id").asText();
            if (exchange.getRequestURI().getPath().endsWith("/cancel")) {
                CHECKPOINTS.get(session).cancel(exchange, request);
            } else if (exchange.getRequestURI().getPath().endsWith("/stream")) {
                byte[] frame = "event: final\ndata: {\"status\":\"success\",\"final_answer\":\"Done\"}\n\n".getBytes(StandardCharsets.UTF_8);
                exchange.getResponseHeaders().set("Content-Type", "text/event-stream");
                exchange.sendResponseHeaders(200, frame.length);
                try (exchange) { exchange.getResponseBody().write(frame); }
            } else if (request.path("query").asText().equals("needs confirmation")) {
                reply(exchange, 200, Map.of("status", "awaiting_confirmation", "wait_id", CONFIRM,
                        "awaiting_human_confirmation", true, "pending_sub_questions", List.of("Confirm?"), "session_id", session));
            } else if (request.path("query").asText().equals("needs input")) {
                reply(exchange, 200, Map.of("status", "awaiting_input", "wait_id", WAIT, "session_id", session,
                        "pending_input", Map.of("clarification_id", WAIT, "kind", "execution", "prompt", "Which?")));
            } else {
                reply(exchange, 200, Map.of("status", "success", "session_id", session, "final_answer", "Done"));
            }
        });
        agent.createContext("/api/v1/session-state", exchange -> reply(exchange, 200, Map.of()));
        agent.start();
        registry.add("app.fastapi.base-url", () -> "http://127.0.0.1:" + agent.getAddress().getPort());
    }

    @AfterAll static void stopAgent() {
        if (agent != null) agent.stop(0);
        AGENT_EXECUTOR.shutdownNow();
        CHECKPOINTS.clear();
    }

    private static void reply(HttpExchange exchange, int status, Object value) throws IOException {
        byte[] bytes = JSON.writeValueAsBytes(value);
        exchange.getResponseHeaders().set("Content-Type", "application/json");
        exchange.sendResponseHeaders(status, bytes.length);
        try (exchange) { exchange.getResponseBody().write(bytes); }
    }

    private record Waiting(String token, String session, String task, AgentCheckpoint agent) {}

    private ResponseEntity<JsonNode> request(HttpMethod method, String path, String token, Object body) {
        var headers = new HttpHeaders();
        headers.setContentType(MediaType.APPLICATION_JSON);
        if (token != null) headers.setBearerAuth(token);
        return http.exchange(path, method, new HttpEntity<>(body, headers), JsonNode.class);
    }

    private Waiting waiting(String waitId) {
        String token = request(HttpMethod.POST, "/api/auth/login", null,
                Map.of("username", "alice", "password", "alice-test-password")).getBody().get("access_token").asText();
        String session = request(HttpMethod.POST, "/api/v1/conversations", token, Map.of()).getBody()
                .get("conversation_id").asText();
        boolean confirmation = CONFIRM.equals(waitId);
        var remote = new AgentCheckpoint(directory, waitId);
        CHECKPOINTS.put(session, remote);
        var response = request(HttpMethod.POST, "/api/v1/recommend", token,
                Map.of("conversation_id", session, "query", confirmation ? "needs confirmation" : "needs input"));
        assertThat(response.getBody().path("status").asText()).isEqualTo(confirmation ? "PENDING_CONFIRM" : "PENDING_INPUT");
        return new Waiting(token, session, response.getBody().get("task_id").asText(), remote);
    }

    private ResponseEntity<JsonNode> cancel(Waiting waiting) {
        return request(HttpMethod.POST, "/api/v1/recommend/tasks/" + waiting.task + "/cancel", waiting.token,
                Map.of("wait_id", waiting.agent.waitId));
    }

    private JsonNode state(Waiting waiting) {
        return request(HttpMethod.GET, "/api/v1/tasks/" + waiting.task, waiting.token, null).getBody();
    }

    @Test void lostReplyAfterCommitIsRecoverableWithoutDuplicatingTheCancellation() throws Exception {
        Waiting waiting = waiting(WAIT);
        waiting.agent.release.countDown();
        waiting.agent.dropReplies = true;
        var first = cancel(waiting);
        assertThat(JSON.readTree(Files.readAllBytes(waiting.agent.receipt)).path("status").asText()).isEqualTo("CANCELLED");
        assertThat(first.getStatusCode().is5xxServerError()).isTrue();
        assertThat(state(waiting).path("status").asText()).isEqualTo("PENDING_INPUT");
        waiting.agent.dropReplies = false;
        var second = cancel(waiting);
        assertThat(second.getStatusCode()).isEqualTo(HttpStatus.OK);
        assertThat(second.getBody().path("status").asText()).isEqualTo("CANCELLED");
        assertThat(state(waiting).hasNonNull("pending_input")).isFalse();
        assertThat(waiting.agent.writes).hasValue(1);
        var headers = new HttpHeaders();
        headers.setBearerAuth(waiting.token);
        headers.setContentType(MediaType.APPLICATION_JSON);
        var next = http.postForEntity("/api/chat/stream", new HttpEntity<>(Map.of("conversation_id", waiting.session,
                "messages", List.of(Map.of("role", "user", "content", "new request"))), headers), String.class);
        assertThat(next.getStatusCode()).isEqualTo(HttpStatus.OK);
        assertThat(next.getBody()).contains("event:final", "Done");
        assertThat(database.queryForObject("SELECT count(*) FROM recommend_tasks WHERE conversation_id=?", Integer.class, waiting.session)).isEqualTo(2);
        assertThat(database.queryForObject("SELECT count(*) FROM conversation_messages WHERE conversation_id=? AND role='user' AND content='new request'",
                Integer.class, waiting.session)).isOne();
    }

    @Test void cancelReleasesOnlyPoolConnectionAndTaskLockWhileAwaitingAgent() throws Exception {
        Waiting waiting = waiting(WAIT);
        var pool = Executors.newSingleThreadExecutor();
        try {
            var response = pool.submit(() -> cancel(waiting));
            assertThat(waiting.agent.committed.await(5, TimeUnit.SECONDS)).isTrue();
            var intent = transactions.execute(tx -> database.queryForObject(
                    "SELECT cancel_operation_id FROM recommend_tasks WHERE id=? FOR UPDATE NOWAIT", String.class, waiting.task));
            assertThat(intent).isNotBlank();
            assertThat(state(waiting).path("cancel_pending").asBoolean()).isTrue();
            assertThat(cancel(waiting).getStatusCode()).isEqualTo(HttpStatus.SERVICE_UNAVAILABLE);
            assertThat(waiting.agent.attempts).hasValue(1);
            assertThat(request(HttpMethod.POST, "/api/v1/recommend/clarify", waiting.token, Map.of(
                    "task_id", waiting.task, "clarification_id", WAIT, "answer", "late")).getStatusCode()).isEqualTo(HttpStatus.CONFLICT);
            assertThat(request(HttpMethod.POST, "/api/v1/recommend", waiting.token, Map.of(
                    "conversation_id", waiting.session, "query", "blocked")).getStatusCode()).isEqualTo(HttpStatus.CONFLICT);
            waiting.agent.release.countDown();
            assertThat(response.get(5, TimeUnit.SECONDS).getBody().path("status").asText()).isEqualTo("CANCELLED");
        } finally {
            waiting.agent.release.countDown();
            pool.shutdownNow();
        }
    }

    @Test void backgroundWorkerRecoversAnAcknowledgementForAConfirmationWithoutAnotherClick() throws Exception {
        Waiting waiting = waiting(CONFIRM);
        waiting.agent.release.countDown();
        waiting.agent.dropReplies = true;
        var pending = cancel(waiting);
        assertThat(pending.getStatusCode()).isEqualTo(HttpStatus.SERVICE_UNAVAILABLE);
        assertThat(pending.getHeaders().getFirst(HttpHeaders.RETRY_AFTER)).isNotBlank();
        assertThat(JSON.readTree(Files.readAllBytes(waiting.agent.receipt)).get("wait_id").asText()).isEqualTo(CONFIRM);
        database.update("UPDATE recommend_tasks SET expire_at=? WHERE id=?",
                java.sql.Timestamp.from(java.time.Instant.now().minusSeconds(60)), waiting.task);
        assertThat(state(waiting).path("status").asText()).isEqualTo("PENDING_CONFIRM");
        assertThat(state(waiting).path("cancel_pending").asBoolean()).isTrue();
        assertThat(request(HttpMethod.POST, "/api/v1/recommend/confirm?taskId=" + waiting.task,
                waiting.token, Map.of()).getStatusCode()).isEqualTo(HttpStatus.CONFLICT);
        waiting.agent.dropReplies = false;
        await().atMost(Duration.ofSeconds(12)).untilAsserted(() ->
                assertThat(state(waiting).path("status").asText()).isEqualTo("CANCELLED"));
        assertThat(waiting.agent.attempts.get()).isGreaterThanOrEqualTo(2);
        assertThat(waiting.agent.writes).hasValue(1);
        assertThat(state(waiting).path("cancel_pending").asBoolean()).isFalse();
    }

    @Test void staleCallerAndReceiptCannotCancelADifferentWaitingRound() {
        Waiting waiting = waiting(WAIT);
        var stale = request(HttpMethod.POST, "/api/v1/recommend/tasks/" + waiting.task + "/cancel", waiting.token,
                Map.of("wait_id", "previous-wait"));
        assertThat(stale.getStatusCode()).isEqualTo(HttpStatus.CONFLICT);
        assertThat(waiting.agent.attempts).hasValue(0);

        waiting.agent.release.countDown();
        waiting.agent.wrongReceipt = true;
        assertThat(cancel(waiting).getStatusCode()).isEqualTo(HttpStatus.SERVICE_UNAVAILABLE);
        assertThat(state(waiting).path("status").asText()).isEqualTo("PENDING_INPUT");
        waiting.agent.wrongReceipt = false;
        await().atMost(Duration.ofSeconds(12)).untilAsserted(() ->
                assertThat(state(waiting).path("status").asText()).isEqualTo("CANCELLED"));
        assertThat(waiting.agent.writes).hasValue(1);
    }

    @Test void definitiveRemoteConflictStopsDeliveryAndPreservesTheWaitingRound() {
        Waiting waiting = waiting(WAIT);
        waiting.agent.remoteMovedToNextWait = true;
        assertThat(cancel(waiting).getStatusCode()).isEqualTo(HttpStatus.CONFLICT);
        var result = state(waiting);
        assertThat(result.path("status").asText()).isEqualTo("PENDING_INPUT");
        assertThat(result.path("cancel_pending").asBoolean()).isFalse();
        assertThat(result.path("error_message").asText()).isNotBlank();
        assertThat(cancel(waiting).getStatusCode()).isEqualTo(HttpStatus.CONFLICT);
        assertThat(waiting.agent.attempts).hasValue(1);
        assertThat(waiting.agent.writes).hasValue(0);
    }

    @Test void legacyWaitsReuseTheirClarificationIdAndKeepUnidentifiedConfirmationsAvailable() {
        Waiting input = waiting(WAIT);
        database.update("UPDATE recommend_tasks SET wait_id=NULL WHERE id=?", input.task);
        input.agent.release.countDown();
        assertThat(cancel(input).getBody().path("status").asText()).isEqualTo("CANCELLED");

        Waiting confirmation = waiting(CONFIRM);
        database.update("UPDATE recommend_tasks SET wait_id=NULL WHERE id=?", confirmation.task);
        var oldClient = request(HttpMethod.POST, "/api/v1/recommend/tasks/" + confirmation.task + "/cancel",
                confirmation.token, Map.of());
        assertThat(oldClient.getStatusCode()).isEqualTo(HttpStatus.CONFLICT);
        assertThat(confirmation.agent.attempts).hasValue(0);
        assertThat(state(confirmation).path("cancel_pending").asBoolean()).isFalse();
        assertThat(request(HttpMethod.POST, "/api/v1/recommend/confirm?taskId=" + confirmation.task,
                confirmation.token, Map.of()).getStatusCode().is2xxSuccessful()).isTrue();
    }
}
