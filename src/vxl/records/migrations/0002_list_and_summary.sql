-- The list of acquisitions: what a row shows, written on each save, and indexes that end in the id, so a page can
-- start after the last row of the one before (created time, then id).
ALTER TABLE acquisitions ADD COLUMN summary_json TEXT NOT NULL DEFAULT '{}';

UPDATE acquisitions SET summary_json = json_object(
    'operator', json_extract(acquisition_json, '$.operator'),
    'tasks', (
        SELECT json_group_array(task) FROM (
            SELECT json_extract(value, '$.task') AS task, min(key) AS first
            FROM json_each(acquisition_json, '$.visits') GROUP BY task ORDER BY first
        )
    ),
    'visits', json_array_length(acquisition_json, '$.visits'),
    'completed', (
        SELECT count(*) FROM json_each(acquisition_json, '$.visits')
        WHERE json_extract(value, '$.result') = 'completed'
    )
);

-- A record saved before this migration holds no statuses. Its own status is in its column; those of its visits and
-- images come back with its next save.
UPDATE acquisitions SET acquisition_json = json_set(acquisition_json, '$.status', status)
WHERE json_extract(acquisition_json, '$.status') IS NULL;

DROP INDEX acquisitions_active_created;
DROP INDEX acquisitions_status_created;

CREATE INDEX acquisitions_created
    ON acquisitions(created_at_us DESC, id DESC)
    WHERE archived_at_us IS NULL;

CREATE INDEX acquisitions_status_created
    ON acquisitions(status, created_at_us DESC, id DESC)
    WHERE archived_at_us IS NULL;

CREATE INDEX acquisitions_instrument_created
    ON acquisitions(instrument, created_at_us DESC, id DESC)
    WHERE archived_at_us IS NULL;

CREATE INDEX acquisitions_instrument_status_created
    ON acquisitions(instrument, status, created_at_us DESC, id DESC)
    WHERE archived_at_us IS NULL;
