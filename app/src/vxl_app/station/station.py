"""Installed instruments, the active session and its lifetime."""

import asyncio
from collections.abc import AsyncGenerator, Mapping
from contextlib import asynccontextmanager
from pathlib import Path
from typing import TYPE_CHECKING, Any, Final, Self
from uuid import UUID, uuid4

from pydantic import SerializeAsAny, model_validator
from vxlib.domain.inspection import InstalledInstrument
from vxlib.domain.machine import instruments_dir
from vxlib.issues import BusyError, Failure, NotFoundError, RejectedError, RequestError, RequestIssueCode
from vxlib.reactivity import Cell, Emitter, Readable, Subscribable
from vxlib.schema import FrozenModel, RandomId, TopicModel, check_identifier

from vxl.acquisition import AcquisitionRecorder
from vxl.instrument.base import Instrument, InstrumentView
from vxl.instrument.folder import InstrumentFolder
from vxl.live import LiveSourceEmission, LiveStreamEnded
from vxl.machine import Machine
from vxl_app.api.station import SessionInfo, StationOperations, StationStatus
from vxl_app.settings import StationComputer
from vxl_app.station.db import InstrumentEntry, StationDatabase

if TYPE_CHECKING:
    from vxlib.lifecycle import Teardown

type AnyInstrument = Instrument[Any, Any, Any]
_CLOSE_WAIT_S = 10.0
"""How long a close waits for the operations that run to end."""


class SessionView(TopicModel, frozen=True):
    """1 session as a screen sees it: its identity and its instrument."""

    info: SessionInfo
    instrument: SerializeAsAny[InstrumentView]


class Session:
    """An open instrument. Closing waits for outstanding operations to return it."""

    def __init__(self, info: SessionInfo, instrument: AnyInstrument) -> None:
        self.info: Final = info
        self.instrument: Final = instrument
        self._loans = 0
        self._returned = asyncio.Condition()
        self._closing = False

    @property
    def view(self) -> SessionView:
        """The session as a screen sees it now."""
        return SessionView(info=self.info, instrument=self.instrument.view.value)

    @asynccontextmanager
    async def lend(self) -> AsyncGenerator[AnyInstrument]:
        """Lend the instrument for 1 operation. Raise :class:`BusyError` once the session closes. A task that holds a
        loan must give it back before it closes the session."""
        async with self._returned:
            if self._closing:
                raise BusyError(f"The session of '{self.info.instrument_name}' is closing.")
            self._loans += 1
        try:
            yield self.instrument
        finally:
            async with self._returned:
                self._loans -= 1
                self._returned.notify_all()

    async def close(self) -> None:
        """Lend the instrument no more, wait for each loan to end, and close the instrument. Raise
        :class:`BusyError`, and lend again, when a loan is still out after 10 seconds. An error of the instrument's
        own close goes on up: the instrument is in an unknown state."""
        async with self._returned:
            self._closing = True
            try:
                async with asyncio.timeout(_CLOSE_WAIT_S):
                    await self._returned.wait_for(lambda: self._loans == 0)
            except TimeoutError:
                self._closing = False
                msg = f"An operation still runs on the instrument after {_CLOSE_WAIT_S:g} seconds."
                raise BusyError(msg) from None
        await self.instrument.close()


class StationInfo(FrozenModel):
    """Stable public identity of a Voxel control station."""

    id: RandomId
    name: str


def _fault(error: BaseException, msg: str) -> Failure:
    """The failure of a session that did not open or close: the base code of a :class:`RequestError`, else
    ``request.failed``."""
    code = error.code if isinstance(error, RequestError) else RequestIssueCode.FAILED
    return Failure.from_error(error, code=code, msg=msg)


class StationView(TopicModel, frozen=True):
    """The live station as a screen sees it: who it is, its phase, its open session, and the failure of the last
    session that did not open or close. An active or closing station has a session, and no other has."""

    station: StationInfo
    status: StationStatus = StationStatus.IDLE
    session: SessionView | None = None
    fault: Failure | None = None

    @model_validator(mode="after")
    def _check_session(self) -> Self:
        if (self.session is not None) != (self.status in {StationStatus.ACTIVE, StationStatus.CLOSING}):
            raise ValueError(f"A {self.status} station {'has no' if self.session is not None else 'needs a'} session")
        return self


class Station(StationOperations):
    """Own the station of ``voxel.yaml`` and at most 1 open instrument: its :attr:`session`. It does not read the hub:
    what it uses of the hub is in the instrument's state, as a window chose it. The ``target`` of an instrument's
    ``rig.yaml`` names the class that runs it, and that class names the classes of its files.

    Its lifecycle calls run 1 at a time, so the instrument and :attr:`view` change in 1 order. A station whose
    instrument did not close is faulted, and refuses every change until it restarts."""

    def __init__(
        self, settings: StationComputer, machine: Machine, db: StationDatabase, recorder: AcquisitionRecorder
    ) -> None:
        self._settings = settings
        self._machine = machine
        self._db = db
        self._recorder = recorder
        self.instruments_dir.mkdir(parents=True, exist_ok=True)
        self._session: Session | None = None
        self._links: list[Teardown] = []
        self._view = Cell(StationView(station=self.info))
        self._live = Emitter[LiveSourceEmission | LiveStreamEnded]()
        self._lock = asyncio.Lock()

    @property
    def settings(self) -> StationComputer:
        """This computer's settings, which hold the station's."""
        return self._settings

    @property
    def info(self) -> StationInfo:
        """The bounded station identity safe to expose to clients."""
        return StationInfo(id=self._settings.id, name=self._settings.station.name)

    @property
    def view(self) -> Readable[StationView]:
        """The live station as a screen sees it."""
        return self._view

    @property
    def live(self) -> Subscribable[LiveSourceEmission | LiveStreamEnded]:
        """Each live frame of the open instrument, unopened, as :attr:`Instrument.live` gives it."""
        return self._live

    @property
    def session(self) -> Session | None:
        """The open session; ``None`` while no instrument is open."""
        return self._session

    @property
    def instruments_dir(self) -> Path:
        """Root holding the station's ``<name>.voxel`` instrument directories."""
        return instruments_dir()

    def _folders(self) -> list[Path]:
        return [path for path in sorted(self.instruments_dir.glob("*.voxel")) if path.is_dir()]

    def discover_instruments(self) -> dict[str, InstalledInstrument]:
        """List installed folders without inspecting their configuration."""
        return {path.stem: InstrumentFolder.identify(path) for path in self._folders()}

    async def record_instruments(self) -> None:
        """Record each instrument of the instruments folder that has an ID in the station's records, and archive the
        others there. An instrument whose rig file does not read stays as it is."""
        rigs = await asyncio.to_thread(
            lambda: {path.stem: InstrumentFolder.read(path).rig.model for path in self._folders()}
        )
        found = [InstrumentEntry(id=rig.id, name=name, model=rig.model) for name, rig in rigs.items() if rig and rig.id]
        unread = [name for name, rig in rigs.items() if rig is None]
        await self._db.write(self._db.instruments.found, found, unread)

    def inspect(self, name: str) -> InstrumentFolder:
        """Inspect 1 installed instrument without opening hardware. Raise :class:`NotFoundError` when no folder has
        that name."""
        home = self._instrument_home(name)
        if not home.is_dir():
            raise NotFoundError(f"No instrument '{name}' under {self.instruments_dir}.")
        return InstrumentFolder.read(home)

    async def create_instrument(self, name: str, template: Mapping[str, Any]) -> InstrumentFolder:
        """Create and inspect one installed instrument from a template: a ``rig`` and a ``default``."""
        async with self._lock:
            self._check_usable()
            self._instrument_home(name)
            return InstrumentFolder.create(template, name, self.instruments_dir)

    async def archive_state(self, instrument_name: str) -> Path:
        """Archive an inactive installed instrument's state under the next available name."""
        async with self._lock:
            self._check_usable()
            if self._session is not None and self._session.info.instrument_name == instrument_name:
                raise BusyError(f"'{instrument_name}' is active; close it first.")
            directory = self._instrument_home(instrument_name)
            if not directory.is_dir():
                raise NotFoundError(f"No instrument '{instrument_name}' under {self.instruments_dir}.")
            state_path = directory / "state.json"
            if not state_path.exists():
                raise NotFoundError(f"No state.json to archive for '{instrument_name}'.")
            archive = directory / "state.bak.json"
            index = 2
            while archive.exists():
                archive = directory / f"state.bak.{index}.json"
                index += 1
            state_path.rename(archive)
            return archive

    async def open_session(self, instrument_name: str) -> SessionInfo:
        """Open an installed instrument as the station's session. A failed open returns the station to ``idle`` once
        the instrument closed; an instrument that does not close leaves it ``faulted``."""
        async with self._lock:
            self._check_usable()
            if self._session is not None:
                raise BusyError(f"'{self._session.info.instrument_name}' is active; close it first.")
            if not self._instrument_home(instrument_name).is_dir():
                raise NotFoundError(f"No instrument '{instrument_name}' under {self.instruments_dir}.")
            await self._show(StationStatus.OPENING)
            instrument: AnyInstrument | None = None
            try:
                folder = await asyncio.to_thread(self.inspect, instrument_name)
                instrument = folder.instrument(recorder=self._recorder, machine=self._machine)
                await instrument.open()
                # First open may have assigned an ID to a handwritten rig.
                config = instrument.config
                if config.id:
                    entry = InstrumentEntry(id=config.id, name=instrument.name, model=config.model)
                    await self._db.write(self._db.instruments.save, entry)
                session = Session(SessionInfo(id=uuid4(), instrument_name=instrument_name), instrument)
            except BaseException as error:
                await self._failed_open(instrument, error)
                raise
            self._session = session
            self._links = [
                instrument.view.subscribe(self._on_instrument),
                instrument.live.subscribe(self._live.emit),
            ]
            await self._show(StationStatus.ACTIVE, session.view)
            return session.info

    def require_session(self, session_id: UUID) -> Session:
        """Resolve the requested session even when the same instrument has since reopened."""
        session = self._session
        if session is None or session.info.id != session_id:
            raise NotFoundError(f"No active session '{session_id}'.")
        if self._view.value.status is not StationStatus.ACTIVE:
            raise BusyError("The instrument is not available.")
        return session

    async def close_session(self, session_id: UUID) -> None:
        """Check the requested identity under the lifecycle lock before closing."""
        async with self._lock:
            await self._close_session(self.require_session(session_id))

    async def close(self) -> None:
        """Close the open session, if any, and mark the station closed for good."""
        async with self._lock:
            status = self._view.value.status
            if status is StationStatus.CLOSED:
                return
            try:
                if self._session is not None and status is not StationStatus.FAULTED:
                    await self._close_session(self._session)
            finally:
                await self._show(StationStatus.CLOSED)

    async def _close_session(self, session: Session) -> None:
        await self._show(StationStatus.CLOSING, session.view)
        try:
            await session.close()  # before the links end: the last view and the ended live streams still arrive
        except BusyError:
            await self._show(StationStatus.ACTIVE, session.view)
            raise
        except BaseException as error:
            self._end_session()
            await self._show(StationStatus.FAULTED, fault=_fault(error, "The instrument did not close."))
            raise
        self._end_session()
        await self._show(StationStatus.IDLE)

    def _end_session(self) -> None:
        for teardown in self._links:
            teardown()
        self._links = []
        self._session = None

    async def _failed_open(self, instrument: AnyInstrument | None, error: BaseException) -> None:
        not_opened = _fault(error, "The session did not open.")
        if instrument is not None:
            try:
                await instrument.close()
            except BaseException as close_error:
                close_error.__cause__ = error  # as the raise below sets it, so that the fault has both
                fault = _fault(close_error, "The session did not open, and the instrument did not close.")
                await self._show(StationStatus.FAULTED, fault=fault)
                raise close_error from error
        await self._show(StationStatus.IDLE, fault=not_opened)

    async def _on_instrument(self, _value: object) -> None:
        view = self._view.value
        if self._session is not None and view.status in {StationStatus.ACTIVE, StationStatus.CLOSING}:
            await self._show(view.status, self._session.view, view.fault)

    async def _show(
        self, status: StationStatus, session: SessionView | None = None, fault: Failure | None = None
    ) -> None:
        await self._view.set(StationView(station=self.info, status=status, session=session, fault=fault))

    def _check_usable(self) -> None:
        status = self._view.value.status
        if status is StationStatus.CLOSED:
            raise BusyError("The station is closed.")
        if status is StationStatus.FAULTED:
            raise BusyError("The station is faulted: restart the station.")

    def _instrument_home(self, instrument_name: str) -> Path:
        try:
            check_identifier(instrument_name, "Instrument name")
        except ValueError as error:
            raise RejectedError(str(error)) from None
        return self.instruments_dir / f"{instrument_name}.voxel"
