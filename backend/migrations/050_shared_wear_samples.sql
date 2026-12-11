-- 050: shared wear samples and survey-keyed replacement tickets.
--
-- A crease group is "shared damage" when the same physical spot was recorded on
-- more than one map copy (crease_groups.copy_count counts distinct copy codes).
-- Each survey supplies at most one physical sample to the paper mill: one copy
-- taken from the shared group that affects the most maps.  A single-copy wound
-- never counts as shared, no matter how many readings it has.

CREATE TABLE survey_samples (
    survey_id bigint PRIMARY KEY,
    group_id bigint NOT NULL,
    copy_code text NOT NULL,
    copy_count integer NOT NULL CHECK (copy_count >= 2),
    point_count integer NOT NULL CHECK (point_count > 0),
    max_stretch_pct double precision NOT NULL,
    span_from double precision NOT NULL,
    span_to double precision NOT NULL CHECK (span_to >= span_from),
    created_at timestamptz NOT NULL DEFAULT now(),
    -- The retained wound must belong to the survey that retains it.
    FOREIGN KEY (group_id, survey_id) REFERENCES crease_groups(id, survey_id)
);

CREATE INDEX survey_samples_group_idx ON survey_samples(group_id);

-- A replacement ticket opened from a survey number is keyed by that survey, so a
-- retried request (the counter never saw the first answer) returns the same
-- ticket instead of holding stock twice.  Tickets opened directly from group ids
-- keep survey_id NULL and are not affected by this uniqueness.
ALTER TABLE replacement_issues ADD COLUMN survey_id bigint REFERENCES fold_surveys(id);
CREATE UNIQUE INDEX replacement_issues_survey_uidx
    ON replacement_issues(survey_id) WHERE survey_id IS NOT NULL;
