"""Sample records, physical lineage and the procedure history shown in the directory."""

from contextlib import closing
from pathlib import Path

from vxl_app.hub.db import HubDatabase
from vxl_app.hub.procedures import NewProcedure
from vxl_app.hub.samples import NewSample, SampleChange, SampleQuery
from vxlib.domain.metadata import IMAGING_TYPE_ID, MetadataSchema, MetadataSchemaRef

BY = "computer:test"


async def test_a_change_keeps_the_old_revision_and_each_takes_a_change_number(tmp_path: Path) -> None:
    hub = HubDatabase(tmp_path / "hub.sqlite3")
    added = await hub.write(hub.samples.add, NewSample(name="Brains"), BY)
    changed = await hub.write(hub.samples.change, added.id, SampleChange(name="Mouse brains"), BY)
    numbers = hub.database.query(
        dict[str, int],
        "SELECT change_seq FROM samples_history UNION ALL SELECT change_seq FROM samples WHERE id = ?",
        (added.id,),
    )
    hub.close()

    assert (added.revision, changed.revision, changed.name) == (1, 2, "Mouse brains")
    assert [row["change_seq"] for row in numbers] == [hub.changes.value - 1, hub.changes.value]  # history first


async def test_filtering_by_sample_preserves_lineage_and_all_procedure_roles(tmp_path: Path) -> None:
    with closing(HubDatabase(tmp_path / "hub.sqlite3")) as hub:
        parent = await hub.write(hub.samples.add, NewSample(name="Brain"), BY)
        child = await hub.write(hub.samples.add, NewSample(name="Slice", parents=[parent.id]), BY)
        procedure = NewProcedure(
            type=MetadataSchemaRef(type_id=IMAGING_TYPE_ID, version=1),
            status="completed",
            performed_by=BY,
            performed_by_name="Operator",
            started_at=1,
            ended_at=2,
            inputs=[parent.id],
            outputs=[child.id],
        )
        recorded = await hub.write(hub.procedures.record, procedure, BY)
        assert child.parents == [parent.id]
        assert (recorded.inputs, recorded.outputs) == ([parent.id], [child.id])
        assert await hub.read(hub.procedures.listed, child.id) == [recorded]
        page = await hub.read(hub.samples.search, SampleQuery())
        assert [row.id for row in page.items] == [parent.id, child.id]
        for row in page.items:
            assert (row.procedure_count, row.run_count) == (1, 0)
            assert row.last_procedure
            assert row.last_procedure.id == recorded.id
        await hub.write(hub.procedures.archive, recorded.id, BY)
        assert await hub.read(hub.procedures.listed, parent.id) == []
        page = await hub.read(hub.samples.search, SampleQuery())
        assert all(row.last_procedure is None and row.procedure_count == 0 for row in page.items)


async def test_sample_detail_follows_only_direct_physical_links(tmp_path: Path) -> None:
    with closing(HubDatabase(tmp_path / "hub.sqlite3")) as hub:
        schema = MetadataSchema(
            {
                "title": "Tissue",
                "type": "object",
                "properties": {"region": {"type": "string"}},
                "x-voxel-applies-to": "sample",
            }
        )
        kind, _ = await hub.write(hub.metadata_types.import_schema, schema, BY)
        first = await hub.write(hub.samples.add, NewSample(name="Mouse"), BY)
        second = await hub.write(hub.samples.add, NewSample(name="Mouse"), BY)
        brain = NewSample(
            name="Brain",
            type=MetadataSchemaRef(type_id=kind.id, version=kind.version),
            metadata={"region": "cortex"},
            parents=[first.id, second.id],
        )
        await hub.write(hub.samples.add, brain, BY)
        slab = await hub.write(hub.samples.add, NewSample(name="Slab", parents=[brain.id]), BY)
        await hub.write(hub.samples.add, NewSample(name="Slice", parents=[slab.id]), BY)
        await hub.write(hub.samples.change, first.id, SampleChange(name="A"), BY)
        archived = await hub.write(hub.samples.archive, second.id, BY)

        detail = await hub.read(hub.samples.detail, brain.id)
        assert (detail.name, detail.type_name, detail.type_version, detail.metadata) == (
            "Brain",
            "Tissue",
            1,
            brain.metadata,
        )
        assert [(p.id, p.name, p.archived_at) for p in detail.parents] == [
            (first.id, "A", None),
            (second.id, "Mouse", archived.archived_at),
        ]
        assert [(c.id, c.name) for c in detail.children] == [(slab.id, slab.name)]
        assert (await hub.read(hub.samples.detail, second.id)).children[0].id == brain.id
        assert (await hub.read(hub.samples.search, SampleQuery())).total == 4
        matches = await hub.read(hub.samples.search, SampleQuery(type_id=[kind.id], parent=[second.id]))
        assert [(s.id, s.type_name) for s in matches.items] == [(brain.id, "Tissue")]
        assert (await hub.read(hub.samples.search, SampleQuery(type_id=[kind.id], parent=[brain.id]))).total == 0


async def test_directory_orders_by_procedure_start_then_id_and_keeps_unprocessed_samples(tmp_path: Path) -> None:
    with closing(HubDatabase(tmp_path / "hub.sqlite3")) as hub:
        samples = [await hub.write(hub.samples.add, NewSample(name=name), BY) for name in ("A", "B", "C", "D")]
        # The newest procedure was entered first. A tie follows the existing history's ID ordering.
        for i, start in [(1, 10), (0, 5), (0, 5), (1, 1)]:
            procedure = NewProcedure(
                type=MetadataSchemaRef(type_id=IMAGING_TYPE_ID, version=1),
                status="completed",
                performed_by=BY,
                performed_by_name="Operator",
                started_at=start,
                ended_at=start,
                inputs=[samples[i].id],
            )
            await hub.write(hub.procedures.record, procedure, BY)

        for desc in (True, False):
            cursor = None
            rows = []
            for _ in samples:
                query = SampleQuery(sort="last_procedure", desc=desc, cursor=cursor, limit=1)
                page = await hub.read(hub.samples.search, query)
                assert page.total == 4
                (row,) = page.items
                rows.append(row)
                cursor = page.next_cursor
            assert cursor is None
            assert [row.name for row in rows[:2]] == (["B", "A"] if desc else ["A", "B"])
            assert {row.name for row in rows[2:]} == {"C", "D"}
            for row in rows[:2]:
                history = await hub.read(hub.procedures.listed, row.id)
                assert row.last_procedure
                assert row.last_procedure.id == history[-1].id
                assert row.procedure_count == len(history) == 2
