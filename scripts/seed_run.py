"""Store a made-up run of an instrument's plan in the station's records, to build the Last run views against.

Run from the repo root while the instrument is not open: ``uv run python scripts/seed_run.py <name>``. The run is the
plan as it is now: the first two thirds of its visits completed, the next one failed with part of its frames, and
the rest skipped. No ``acquisition.json`` is written. A station that runs at the same time shows the run once it
restarts, since the records tell only the process that saved it."""

import argparse
import asyncio
import datetime
import platform
import uuid
from pathlib import PurePosixPath

from vxl_instruments.spim.instrument import Microscope, SPIMView
from vxlib.issues import Failure

from vxl.records import Acquisition, Image, Visit
from vxl.station.config import StationConfig
from vxl.station.station import AnyInstrument, Station
from vxl.storage import StorageSpec

_VISIT = datetime.timedelta(minutes=2)
_DONE = 2 / 3


class RunSeeder:
    """Opens 1 instrument of the station and stores a run of its plan."""

    def __init__(self, station: Station) -> None:
        self._station = station

    @classmethod
    def main(cls) -> None:
        parser = argparse.ArgumentParser(description=__doc__)
        parser.add_argument("name", help="the instrument whose plan the run takes")
        args = parser.parse_args()
        asyncio.run(cls(Station(StationConfig.load())).run(args.name))

    async def run(self, name: str) -> None:
        info = await self._station.open_session(name)
        try:
            async with self._station.instrument(info.id) as instrument:
                acquisition = self._acquisition(name, instrument)
        finally:
            await self._station.close_session(info.id)
        if acquisition is None:
            print(f"{name}: not SPIM, or its plan has no volumes")
            return
        await self._station.records.acquisitions.save(acquisition, write_file=False)
        results = [visit.result for visit in acquisition.visits]
        counts = ", ".join(f"{results.count(result)} {result}" for result in dict.fromkeys(results))
        print(f"{name}: stored run {acquisition.id} with {len(results)} visits ({counts})")

    def _acquisition(self, name: str, instrument: AnyInstrument) -> Acquisition | None:
        if not isinstance(instrument, Microscope) or not isinstance(view := instrument.view.value, SPIMView):
            return None
        # The instrument offers its planned volumes to nobody; this made-up run reads them as Start does.
        volumes = instrument._plan.value.volumes
        if not volumes:
            return None
        created = datetime.datetime.now(tz=datetime.UTC) - datetime.timedelta(hours=2)
        started = created + datetime.timedelta(minutes=1)
        done = int(len(volumes) * _DONE)
        visits: list[Visit] = []
        for index, volume in enumerate(volumes):
            begin = started + index * _VISIT
            channels = view.state.profiles[volume.profile].channels.items()
            images = {
                channel: {camera: Image(transform=volume.transforms[camera]) for camera in cameras}
                for channel, cameras in channels
            }
            visit = Visit(task=volume.task, profile=volume.profile, channels=images)
            if index < done:
                visit = self._ended(visit, begin, "completed", 1.0)
            elif index == done:
                visit = self._ended(visit, begin, "failed", 0.4)
            visits.append(visit)
        acquisition = Acquisition(
            id=uuid.uuid4(),
            operator="seed",
            host=platform.node(),
            created_at=created,
            started_at=started,
            storage=StorageSpec(),
            folder=PurePosixPath(f"{name}/seeded-run"),
            instrument_config=instrument.config.model_dump(mode="json"),
            instrument_state=view.state.model_dump(mode="json"),
            visits=visits,
        )
        failure = Failure(code="camera.timeout", msg="A camera stopped sending frames.")
        return acquisition.ended("failed", started + (done + 1) * _VISIT, [failure])

    @staticmethod
    def _ended(visit: Visit, begin: datetime.datetime, result: str, share: float) -> Visit:
        """The visit run from ``begin`` for 1 visit's time, with ``share`` of each image's frames collected."""
        end = begin + _VISIT
        images = {
            camera: image.model_copy(
                update={
                    "frames_collected": int(image.frames_total * share),
                    "closed_at": end if result == "completed" else None,
                }
            )
            for camera, image in visit.images().items()
        }
        return visit.with_images(images).model_copy(update={"started_at": begin, "ended_at": end, "result": result})


if __name__ == "__main__":
    RunSeeder.main()
