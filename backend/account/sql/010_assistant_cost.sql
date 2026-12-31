-- What the model cost for an account's questions of a day, in millionths of a dollar: the assistant's weekly limit is
-- counted on it (dashboard/shared/assistant-plans.js). Nothing for a question given back.
SET LOCAL lock_timeout = '3s';

ALTER TABLE account.assistant_usage ADD COLUMN cost bigint NOT NULL DEFAULT 0 CHECK (cost >= 0);
