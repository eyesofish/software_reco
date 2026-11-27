package com.example.demo.conversation.service;

import com.example.demo.client.FastApiClient;
import com.example.demo.conversation.entity.RecommendTaskEntity;
import com.example.demo.conversation.entity.RecommendTaskStatus;
import com.example.demo.conversation.repository.RecommendTaskRepository;
import com.example.demo.dto.RecommendTaskStateResponse;
import org.slf4j.Logger;
import org.slf4j.LoggerFactory;
import org.springframework.beans.factory.annotation.Value;
import org.springframework.data.domain.PageRequest;
import org.springframework.http.HttpStatus;
import org.springframework.scheduling.annotation.Scheduled;
import org.springframework.stereotype.Service;
import org.springframework.transaction.PlatformTransactionManager;
import org.springframework.transaction.annotation.Propagation;
import org.springframework.transaction.annotation.Transactional;
import org.springframework.transaction.support.TransactionTemplate;
import org.springframework.web.server.ResponseStatusException;

import java.time.Instant;
import java.util.Objects;
import java.util.UUID;

/** The task row is the durable cancellation queue. Only short registration and settlement steps lock it. */
@Service
public class TaskCancellationService {
    private static final Logger logger = LoggerFactory.getLogger(TaskCancellationService.class);
    private final RecommendTaskRepository tasks;
    private final RecommendTaskStateService states;
    private final FastApiClient agent;
    private final TransactionTemplate transactions;
    private final long retryBaseMs;
    private final long leaseMs;

    public TaskCancellationService(RecommendTaskRepository tasks, RecommendTaskStateService states, FastApiClient agent,
                                   PlatformTransactionManager manager,
                                   @Value("${app.cancel.retry-base-ms:2000}") long retryBaseMs,
                                   @Value("${app.cancel.http-timeout-ms:4000}") long httpTimeoutMs) {
        this.tasks = tasks;
        this.states = states;
        this.agent = agent;
        this.transactions = new TransactionTemplate(manager);
        this.retryBaseMs = Math.clamp(retryBaseMs, 1, 60_000);
        this.leaseMs = Math.max(1000, httpTimeoutMs) + 2000;
    }

    public record Result(RecommendTaskStateResponse task, String conflict) {}
    private record Attempt(String taskId, String sessionId, String waitId, String clarificationId,
                           String operationId, int number) {}
    private record Registration(Result result, Attempt attempt) {}

    @Transactional(propagation = Propagation.NEVER)
    public Result cancel(String owner, String taskId, String expectedWait) {
        Registration registration = transactions.execute(tx -> {
            RecommendTaskEntity task = tasks.lockOwnedById(owner, taskId)
                    .orElseThrow(() -> new ResponseStatusException(HttpStatus.NOT_FOUND, "Task not found"));
            Instant now = Instant.now();
            states.applyLifecycleRules(task, now);
            String waitId = states.currentWaitId(task);
            if (expectedWait != null && !expectedWait.equals(waitId))
                return result(task, "This request belongs to a different waiting round");
            if (task.getStatus() == RecommendTaskStatus.CANCELLED) return result(task, null);
            if (task.getStatus() != RecommendTaskStatus.PENDING_INPUT && task.getStatus() != RecommendTaskStatus.PENDING_CONFIRM)
                return result(task, "Only a waiting task can be cancelled");
            if (waitId == null) return result(task, "This legacy confirmation has no verifiable waiting identifier");
            if (task.getCancelOperationId() == null) {
                if (task.getErrorMessage() != null) return result(task, task.getErrorMessage());
                task.setWaitId(waitId);
                task.setCancelOperationId(UUID.randomUUID().toString());
                task.setCancelAttempts(0);
                task.setErrorMessage(null);
            }
            Attempt attempt = claim(task, now);
            return attempt == null ? result(task, null) : new Registration(null, attempt);
        });
        return registration.attempt() == null ? registration.result() : deliver(registration.attempt());
    }

    private Registration result(RecommendTaskEntity task, String conflict) {
        return new Registration(new Result(states.toResponse(task), conflict), null);
    }

    private Attempt claim(RecommendTaskEntity task, Instant now) {
        if (task.getCancelLeaseUntil() != null && task.getCancelLeaseUntil().isAfter(now)) return null;
        Instant leaseUntil = now.plusMillis(leaseMs);
        task.setCancelLeaseUntil(leaseUntil);
        task.setCancelRetryAt(leaseUntil);
        int number = Math.incrementExact(task.getCancelAttempts());
        task.setCancelAttempts(number);
        String clarification = task.getStatus() == RecommendTaskStatus.PENDING_INPUT ? task.getWaitId() : null;
        return new Attempt(task.getId(), task.getFastapiSessionId(), task.getWaitId(), clarification,
                task.getCancelOperationId(), number);
    }

    private Result deliver(Attempt attempt) {
        FastApiClient.CancelReply reply;
        try {
            reply = agent.cancelWaiting(attempt.sessionId(), attempt.waitId(), attempt.clarificationId());
        } catch (RuntimeException error) {
            logger.warn("Agent cancellation not acknowledged task_id={} attempt={} error_type={}",
                    attempt.taskId(), attempt.number(), error.getClass().getSimpleName());
            reply = FastApiClient.CancelReply.RETRY;
        }
        FastApiClient.CancelReply outcome = reply;
        return transactions.execute(tx -> settle(attempt, outcome));
    }

    private Result settle(Attempt attempt, FastApiClient.CancelReply reply) {
        RecommendTaskEntity task = tasks.lockById(attempt.taskId())
                .orElseThrow(() -> new ResponseStatusException(HttpStatus.NOT_FOUND, "Task not found"));
        if (!Objects.equals(task.getWaitId(), attempt.waitId()))
            return new Result(states.toResponse(task), "The task moved to a different waiting round");
        if (task.getStatus() == RecommendTaskStatus.CANCELLED) return new Result(states.toResponse(task), null);
        if (task.getStatus() != RecommendTaskStatus.PENDING_INPUT && task.getStatus() != RecommendTaskStatus.PENDING_CONFIRM)
            return new Result(states.toResponse(task), "The task is no longer waiting");
        if (!Objects.equals(task.getCancelOperationId(), attempt.operationId())
                || task.getCancelAttempts() != attempt.number())
            return new Result(states.toResponse(task), task.getErrorMessage());

        task.setCancelLeaseUntil(null);
        if (reply == FastApiClient.CancelReply.RETRY) {
            long multiplier = 1L << Math.min(attempt.number() - 1, 16);
            task.setCancelRetryAt(Instant.now().plusMillis(Math.min(60_000L, retryBaseMs * multiplier)));
            return new Result(states.toResponse(task), null);
        }
        task.setCancelOperationId(null);
        task.setCancelRetryAt(null);
        task.setCancelAttempts(0);
        if (reply == FastApiClient.CancelReply.STALE) {
            String reason = "The Agent no longer has this waiting round";
            task.setErrorMessage(reason);
            logger.warn("Agent rejected stale cancellation task_id={} wait_id={}", task.getId(), task.getWaitId());
            return new Result(states.toResponse(task), reason);
        }
        states.finishCancellation(task);
        return new Result(states.toResponse(task), null);
    }

    @Scheduled(fixedDelayString = "${app.cancel.reconcile-delay-ms:1000}")
    public void reconcileCancellations() {
        var due = tasks.findDueCancellationIds(Instant.now(), PageRequest.of(0, 8));
        for (String id : due) {
            try {
                Attempt attempt = transactions.execute(tx -> {
                    RecommendTaskEntity task = tasks.lockById(id).orElse(null);
                    Instant now = Instant.now();
                    if (task == null || task.getCancelOperationId() == null
                            || task.getCancelRetryAt().isAfter(now)) return null;
                    return claim(task, now);
                });
                if (attempt != null) deliver(attempt);
            } catch (RuntimeException error) {
                logger.warn("Cancellation reconciliation failed task_id={} error_type={}", id, error.getClass().getSimpleName());
            }
        }
    }
}
