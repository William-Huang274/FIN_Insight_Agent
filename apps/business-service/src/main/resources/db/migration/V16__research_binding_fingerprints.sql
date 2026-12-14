-- Keep authorization live. Only fingerprint immutable JSON values, never roles,
-- visibility, grants or the result of an authorization check.
ALTER TABLE space_resource
    ADD COLUMN binding_fingerprint bytea GENERATED ALWAYS AS (sha256(jsonb_send(binding))) STORED;
ALTER TABLE organization_research_input
    ADD COLUMN binding_fingerprint bytea GENERATED ALWAYS AS (sha256(jsonb_send(binding))) STORED;
ALTER TABLE organization_research_draft
    ADD COLUMN frozen_research_date text GENERATED ALWAYS AS (manifest_text::json->>'research_as_of') STORED;
