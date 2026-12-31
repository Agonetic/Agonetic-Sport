-- vega:brief-lock
-- Calendar observations and webhooks may advance a scheduled check up to this provider deadline.
SET LOCAL lock_timeout = '3s';

ALTER TABLE ops.fetch_jobs ADD COLUMN provider_retry_at timestamptz;
