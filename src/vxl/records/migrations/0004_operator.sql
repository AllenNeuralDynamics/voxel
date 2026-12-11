-- The operator of each acquisition becomes {id, name}. The name that a person typed stays the name, and its id is
-- local:<name>, as for a window on the station's own computer.
UPDATE acquisitions
SET acquisition_json = json_set(
    acquisition_json,
    '$.operator',
    json_object('id', 'local:' || json_extract(acquisition_json, '$.operator'),
                'name', json_extract(acquisition_json, '$.operator'))
)
WHERE json_type(acquisition_json, '$.operator') = 'text';
