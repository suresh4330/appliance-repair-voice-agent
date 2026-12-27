-- A case that exists because our system failed, not because of what the customer did.
-- Like urgent cases, it keeps its slot at the cut-off.
ALTER TABLE human_cases ADD COLUMN our_failure boolean NOT NULL DEFAULT false;

-- Set when MongoDB was down, so that the copy is saved later.
ALTER TABLE calls ADD COLUMN records_missing boolean NOT NULL DEFAULT false;
ALTER TABLE call_days ADD COLUMN records_missing boolean NOT NULL DEFAULT false;
