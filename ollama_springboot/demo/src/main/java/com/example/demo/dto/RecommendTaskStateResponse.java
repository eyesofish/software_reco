package com.example.demo.dto;

import com.fasterxml.jackson.annotation.JsonProperty;

import java.time.Instant;
import java.util.List;
import java.util.Map;

public class RecommendTaskStateResponse {
    @JsonProperty("wait_id")
    private String waitId;
    public String getWaitId() { return waitId; }
    public void setWaitId(String value) { waitId = value; }

    @JsonProperty("pending_input")
    private Map<String, Object> pendingInput;
    private Map<String, Object> clarification;
    public Map<String, Object> getPendingInput() { return pendingInput; }
    public void setPendingInput(Map<String, Object> value) { pendingInput = value; }
    public Map<String, Object> getClarification() { return clarification; }
    public void setClarification(Map<String, Object> value) { clarification = value; }

    @JsonProperty("cancel_pending")
    private boolean cancelPending;
    public boolean isCancelPending() { return cancelPending; }
    public void setCancelPending(boolean value) { cancelPending = value; }

    @JsonProperty("task_id")
    private String taskId;
    @JsonProperty("conversation_id")
    private String conversationId;
    private String status;
    @JsonProperty("sub_questions")
    private List<String> subQuestions;
    @JsonProperty("final_result")
    private String finalResult;
    @JsonProperty("result_metadata")
    private Map<String, Object> resultMetadata = Map.of();
    public Map<String, Object> getResultMetadata() { return resultMetadata; }
    public void setResultMetadata(Map<String, Object> value) { resultMetadata = value; }
    @JsonProperty("error_message")
    private String errorMessage;
    private Integer progress;
    @JsonProperty("last_heartbeat_at")
    private Instant lastHeartbeatAt;
    @JsonProperty("expire_at")
    private Instant expireAt;
    @JsonProperty("created_at")
    private Instant createdAt;
    @JsonProperty("updated_at")
    private Instant updatedAt;

    public String getTaskId() {
        return taskId;
    }

    public void setTaskId(String taskId) {
        this.taskId = taskId;
    }

    public String getConversationId() {
        return conversationId;
    }

    public void setConversationId(String conversationId) {
        this.conversationId = conversationId;
    }

    public String getStatus() {
        return status;
    }

    public void setStatus(String status) {
        this.status = status;
    }

    public List<String> getSubQuestions() {
        return subQuestions;
    }

    public void setSubQuestions(List<String> subQuestions) {
        this.subQuestions = subQuestions;
    }

    public String getFinalResult() {
        return finalResult;
    }

    public void setFinalResult(String finalResult) {
        this.finalResult = finalResult;
    }

    public String getErrorMessage() {
        return errorMessage;
    }

    public void setErrorMessage(String errorMessage) {
        this.errorMessage = errorMessage;
    }

    public Integer getProgress() {
        return progress;
    }

    public void setProgress(Integer progress) {
        this.progress = progress;
    }

    public Instant getLastHeartbeatAt() {
        return lastHeartbeatAt;
    }

    public void setLastHeartbeatAt(Instant lastHeartbeatAt) {
        this.lastHeartbeatAt = lastHeartbeatAt;
    }

    public Instant getExpireAt() {
        return expireAt;
    }

    public void setExpireAt(Instant expireAt) {
        this.expireAt = expireAt;
    }

    public Instant getCreatedAt() {
        return createdAt;
    }

    public void setCreatedAt(Instant createdAt) {
        this.createdAt = createdAt;
    }

    public Instant getUpdatedAt() {
        return updatedAt;
    }

    public void setUpdatedAt(Instant updatedAt) {
        this.updatedAt = updatedAt;
    }
}
