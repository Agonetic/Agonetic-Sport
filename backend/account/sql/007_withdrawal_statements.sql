-- vega:brief-lock
-- Preserve the declaration before the first payment call. Stripe retains the
-- individual payment/refund statuses; a cancelled contract is still a member.
SET LOCAL lock_timeout = '3s';

CREATE TABLE account.withdrawals (
  account_id text NOT NULL REFERENCES account.accounts ON DELETE CASCADE,
  customer_id text NOT NULL CHECK (customer_id ~ '^cus_[A-Za-z0-9]{1,64}$'),
  subscription_id text NOT NULL CHECK (subscription_id ~ '^sub_[A-Za-z0-9]{1,64}$'),
  statement_id uuid NOT NULL,
  requested_at bigint NOT NULL CHECK (requested_at > 0),
  ordinal integer NOT NULL CHECK (ordinal > 0),
  -- One statement can be retried after every subscription has stopped.
  -- Pin the billed and due amounts before the first refund for each one.
  paid bigint,
  due bigint,
  currency text,
  -- Stripe has no refund object when a dispute blocks the request. Keep
  -- that refusal even if the following cancellation never reaches Stripe.
  refused boolean NOT NULL DEFAULT false CHECK (NOT refused OR due IS NOT NULL),
  CHECK ((paid IS NULL AND due IS NULL AND currency IS NULL) OR
         (paid IS NOT NULL AND due IS NOT NULL AND currency IS NOT NULL
          AND due BETWEEN 0 AND paid AND currency ~ '^[a-z]{3}$')),
  created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
  PRIMARY KEY (account_id, customer_id, subscription_id),
  UNIQUE (statement_id, ordinal)
);
GRANT SELECT, INSERT, UPDATE (paid, due, currency, refused) ON account.withdrawals TO vega_account;
