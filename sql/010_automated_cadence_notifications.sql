ALTER TABLE outreach.campaigns
  ADD COLUMN IF NOT EXISTS cadence_enabled boolean NOT NULL DEFAULT false,
  ADD COLUMN IF NOT EXISTS cadence_delay_days smallint NOT NULL DEFAULT 7,
  ADD COLUMN IF NOT EXISTS cadence_max_steps smallint NOT NULL DEFAULT 6;

ALTER TABLE outreach.messages
  ADD COLUMN IF NOT EXISTS template_id bigint REFERENCES outreach.templates(id);

ALTER TABLE outreach.messages
  DROP CONSTRAINT IF EXISTS messages_sequence_step_check;

ALTER TABLE outreach.messages
  ADD CONSTRAINT messages_sequence_step_check
  CHECK (sequence_step BETWEEN 0 AND 31);

CREATE INDEX IF NOT EXISTS idx_messages_cadence_progress
  ON outreach.messages (campaign_id, lead_id, sequence_step DESC);

CREATE INDEX IF NOT EXISTS idx_messages_template_id
  ON outreach.messages (template_id)
  WHERE template_id IS NOT NULL;

CREATE TABLE IF NOT EXISTS outreach.operational_notifications (
  id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
  notification_type text NOT NULL,
  dedupe_key text NOT NULL UNIQUE,
  destination text NOT NULL,
  subject text NOT NULL,
  body_text text NOT NULL,
  status text NOT NULL DEFAULT 'pending'
    CHECK (status IN ('pending','sent','failed')),
  attempt_count integer NOT NULL DEFAULT 0,
  provider_message_id text,
  last_error text,
  created_at timestamptz NOT NULL DEFAULT now(),
  updated_at timestamptz NOT NULL DEFAULT now(),
  sent_at timestamptz
);

CREATE INDEX IF NOT EXISTS idx_operational_notifications_created
  ON outreach.operational_notifications (created_at DESC);

