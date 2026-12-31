-- K07 good migration V2: compatible additive column, update and second deterministic row.
ALTER TABLE hh_k07_item ADD COLUMN note text;

UPDATE hh_k07_item SET note = 'synthetic-v2-note' WHERE business_key = 'k07-seed-0001';

INSERT INTO hh_k07_item (business_key, payload, note)
VALUES ('k07-seed-0002', 'synthetic-v2-seed', 'synthetic-v2-note');
