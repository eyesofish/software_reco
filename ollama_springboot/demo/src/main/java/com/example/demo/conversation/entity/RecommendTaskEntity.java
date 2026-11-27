package com.example.demo.conversation.entity;

import jakarta.persistence.Column;
import jakarta.persistence.Entity;
import jakarta.persistence.EnumType;
import jakarta.persistence.Enumerated;
import jakarta.persistence.FetchType;
import jakarta.persistence.Id;
import jakarta.persistence.JoinColumn;
import jakarta.persistence.ManyToOne;
import jakarta.persistence.PrePersist;
import jakarta.persistence.PreUpdate;
import jakarta.persistence.Table;
import lombok.Getter;
import lombok.Setter;

import java.time.Instant;
import java.util.UUID;

@Getter
@Setter
@Entity
@Table(name = "recommend_tasks")
public class RecommendTaskEntity {
    @Id
    @Column(length = 36, nullable = false, updatable = false)
    private String id;

    @ManyToOne(fetch = FetchType.LAZY, optional = false)
    @JoinColumn(name = "conversation_id", nullable = false)
    private ConversationEntity conversation;

    @Column(name = "fastapi_session_id", nullable = false, length = 64)
    private String fastapiSessionId;

    @Enumerated(EnumType.STRING)
    @Column(nullable = false, length = 32)
    private RecommendTaskStatus status;

    @Column(name = "pending_input", columnDefinition = "TEXT")
    private String pendingInput;

    @Column(name = "wait_id", length = 128)
    private String waitId;

    @Column(name = "cancel_operation_id", length = 36)
    private String cancelOperationId;

    @Column(name = "cancel_retry_at")
    private Instant cancelRetryAt;

    @Column(name = "cancel_lease_until")
    private Instant cancelLeaseUntil;

    @Column(name = "cancel_attempts", nullable = false)
    private int cancelAttempts;

    @Column(name = "sub_questions", columnDefinition = "TEXT")
    private String subQuestions;

    @Column(name = "final_result", columnDefinition = "TEXT")
    private String finalResult;

    @Column(name = "result_metadata", columnDefinition = "TEXT")
    private String resultMetadata;

    @Column(name = "error_message", columnDefinition = "TEXT")
    private String errorMessage;

    @Column
    private Integer progress;

    @Column(name = "last_heartbeat_at")
    private Instant lastHeartbeatAt;

    @Column(name = "expire_at")
    private Instant expireAt;

    @Column(name = "created_at", nullable = false, updatable = false)
    private Instant createdAt;

    @Column(name = "updated_at", nullable = false)
    private Instant updatedAt;

    @PrePersist
    public void prePersist() {
        Instant now = Instant.now();
        if (id == null || id.isBlank()) {
            id = UUID.randomUUID().toString();
        }
        if (createdAt == null) {
            createdAt = now;
        }
        if (updatedAt == null) {
            updatedAt = now;
        }
        if (lastHeartbeatAt == null) {
            lastHeartbeatAt = now;
        }
    }

    @PreUpdate
    public void preUpdate() {
        updatedAt = Instant.now();
    }
}
