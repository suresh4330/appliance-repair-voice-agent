-- What the workers need: a time to call, and a lease that shows who holds a job and until when.

ALTER TABLE calls
    ADD COLUMN run_after    timestamptz NOT NULL DEFAULT now(),
    ADD COLUMN lease_token  uuid,
    ADD COLUMN lease_until  timestamptz,
    ADD COLUMN claims       integer NOT NULL DEFAULT 0,  -- 1 = first worker, 2 = taken over once
    ADD COLUMN worker       text;
DROP INDEX calls_by_status;
CREATE INDEX calls_by_status ON calls (status, run_after);

-- One row per day that was started for the workers. `make day` does not add a row, so workers leave it alone.
-- calling -> deciding -> done -> cutting_off -> closed
CREATE TABLE call_days (
    visit_date   date PRIMARY KEY,
    status       text NOT NULL DEFAULT 'calling'
                 CHECK (status IN ('calling', 'deciding', 'done', 'cutting_off', 'closed')),
    cutoff_at    timestamptz NOT NULL,
    started_at   timestamptz NOT NULL DEFAULT now(),
    decided_at   timestamptz,
    lease_token  uuid,
    lease_until  timestamptz
);

-- Set when a held slot is given up at the cut-off because no human had decided.
ALTER TABLE visits ADD COLUMN given_up_slot text REFERENCES time_slots (code);
