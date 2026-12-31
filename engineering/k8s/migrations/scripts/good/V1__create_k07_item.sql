-- K07 good migration V1: independent sample table, deterministic seed row and a short
-- synthetic pause to widen the concurrency window for the dual-Job mutual-exclusion test.
CREATE TABLE hh_k07_item (
  id bigserial PRIMARY KEY,
  business_key text NOT NULL UNIQUE,
  payload text NOT NULL
);

SELECT pg_sleep(4);

INSERT INTO hh_k07_item (business_key, payload) VALUES ('k07-seed-0001', 'synthetic-v1-seed');
