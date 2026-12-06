-- schema: monitor
DROP TABLE collusion_shadow_results;
ALTER TABLE group_footprints DROP COLUMN volume_breach;
ALTER TABLE access.access_grants DROP COLUMN pull_limit_rows;
