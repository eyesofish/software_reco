ALTER TABLE recommend_tasks ADD COLUMN wait_id VARCHAR(128);
ALTER TABLE recommend_tasks ADD COLUMN cancel_operation_id VARCHAR(36);
ALTER TABLE recommend_tasks ADD COLUMN cancel_retry_at TIMESTAMP WITH TIME ZONE;
ALTER TABLE recommend_tasks ADD COLUMN cancel_lease_until TIMESTAMP WITH TIME ZONE;
ALTER TABLE recommend_tasks ADD COLUMN cancel_attempts INTEGER NOT NULL DEFAULT 0;

CREATE INDEX idx_recommend_tasks_cancel_retry ON recommend_tasks(cancel_retry_at, id);
