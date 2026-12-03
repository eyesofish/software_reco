package com.example.demo.dto;

import com.fasterxml.jackson.annotation.JsonProperty;

import java.util.List;
import java.util.Map;

public class RecommendResponse {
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

    private String status;
    @JsonProperty("final_answer")
    private String finalAnswer;
    @JsonProperty("awaiting_human_confirmation")
    private Boolean awaitingHumanConfirmation;
    @JsonProperty("pending_sub_questions")
    private Object pendingSubQuestions;
    @JsonProperty("session_id")
    private String sessionId;
    @JsonProperty("retrieved_images")
    private List<Map<String, Object>> retrievedImages;

    public String getStatus() { return status; }
    public void setStatus(String status) { this.status = status; }
    public String getFinalAnswer() { return finalAnswer; }
    public void setFinalAnswer(String finalAnswer) { this.finalAnswer = finalAnswer; }
    public Boolean getAwaitingHumanConfirmation() { return awaitingHumanConfirmation; }
    public void setAwaitingHumanConfirmation(Boolean awaitingHumanConfirmation) { this.awaitingHumanConfirmation = awaitingHumanConfirmation; }
    public Object getPendingSubQuestions() { return pendingSubQuestions; }
    public void setPendingSubQuestions(Object pendingSubQuestions) { this.pendingSubQuestions = pendingSubQuestions; }
    public String getSessionId() { return sessionId; }
    public void setSessionId(String sessionId) { this.sessionId = sessionId; }
    public List<Map<String, Object>> getRetrievedImages() { return retrievedImages; }
    public void setRetrievedImages(List<Map<String, Object>> retrievedImages) { this.retrievedImages = retrievedImages; }
}
