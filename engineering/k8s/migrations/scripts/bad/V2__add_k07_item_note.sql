-- K07 bad migration copy V2: changes structure then fails, must be rolled back as a unit.
ALTER TABLE hh_k07_item ADD COLUMN bad_column text;

INSERT INTO hh_k07_item (business_key, payload)
VALUES ('k07-bad-0003', 'synthetic-bad-row');

SELECT 1 / 0;
