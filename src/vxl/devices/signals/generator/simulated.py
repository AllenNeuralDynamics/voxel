"""A signal generator on a simulated card, for tests and simulated rigs."""

import queue
import threading
import time

from vxlib.vector import Span

from vxl.devices.base import Pin
from vxl.devices.signals.cards.simulated import SimulatedDaqmx
from vxl.devices.simulated import SimulatedWiring

from .base import Cycle, Generator, InputEdges, OwnClock


class SimulatedGenerator(Generator):
    """A generator on a simulated card. It reserves pins on the card as a real one would, keeps the armed cycle, and
    plays in time: a run of ``count`` cycles on its own clock takes ``count`` cycle lengths.

    With ``wiring``, it plays on the simulated wires: each cycle turns its digital wires on and off as its volts do,
    and a cycle that starts on input edges plays once for each rising edge at its pin, until stopped. An edge that
    comes while a cycle plays is missed. A cycle starts at the time of its edge, and an edge is missed by that time,
    so a late thread neither shifts a cycle nor costs one. Without ``wiring``, nothing sends it edges."""

    def __init__(self, device_id: str, *, hub: SimulatedDaqmx, wiring: SimulatedWiring | None = None) -> None:
        super().__init__(device_id=device_id)
        self._hub = hub
        self._wiring = wiring
        if wiring is not None:  # the wiring may run on its own thread already, so join it on that thread
            wiring.call_soon(lambda: wiring.register(self))
        self._armed: Cycle | None = None
        self._ends_at: float | None = None
        self._running = False
        self._edges: list[tuple[float, str, bool]] = []
        self._player: _Player | None = None

    @property
    def pins(self) -> list[Pin]:
        outputs = [Pin(name=name, direction="out", kind="analog") for name in self._hub.ao_pins]
        return outputs + [Pin(name=name, direction="in", kind="digital") for name in self._hub.pfi_pins]

    @property
    def voltage_range(self) -> Span:
        voltage = self._hub.voltage_range
        return Span(float(voltage.min), float(voltage.max))

    @property
    def armed(self) -> Cycle | None:
        """The cycle that is armed now."""
        return self._armed

    @property
    def running(self) -> bool:
        return self._running

    def arm(self, cycle: Cycle) -> None:
        if self._armed is not None:
            raise RuntimeError(f"{self.id} already has a cycle armed: release it first")
        try:
            for pin in cycle.volts:
                self._hub.assign_pin(self.id, pin)
            if isinstance(cycle.start, InputEdges):
                self._hub.assign_pin(self.id, cycle.start.pin)
        except Exception:
            self._hub.release_pins_for_owner(self.id)
            raise
        self._armed = cycle
        if self._wiring is not None:
            rate = float(cycle.sample_rate)
            edges = [
                (index / rate, pin, on)
                for pin, volts in cycle.volts.items()
                for index, on in self._wiring.turns(self.id, pin, volts)
            ]
            self._edges = sorted(edges)

    def start(self) -> None:
        cycle = self._armed
        if cycle is None:
            raise RuntimeError(f"{self.id} has no cycle armed")
        count = cycle.start.count if isinstance(cycle.start, OwnClock) else None
        if self._wiring is not None:
            self._player = _Player(self, self._wiring, cycle, self._edges, cycle.duration, count)
            self._running = True
            return
        self._ends_at = None if count is None else time.monotonic() + count * cycle.duration
        self._running = True

    def stop(self) -> None:
        if self._player is not None:
            self._player.stop()
            self._player = None
        self._running = False
        self._ends_at = None

    def release(self) -> None:
        self.stop()
        self._hub.release_pins_for_owner(self.id)
        self._armed = None
        self._edges = []

    def wait_until_done(self, timeout_s: float) -> None:
        if self._player is not None:
            if not self._player.counted:
                raise RuntimeError(f"{self.id} is not playing a counted run")
            if not self._player.done.wait(timeout_s):
                raise TimeoutError(f"{self.id} did not finish its cycles within {timeout_s} s")
            self.stop()
            return
        if self._ends_at is None:
            raise RuntimeError(f"{self.id} is not playing a counted run")
        remaining = self._ends_at - time.monotonic()
        if remaining > timeout_s:
            raise TimeoutError(f"{self.id} needs {remaining:.3f} s more, longer than {timeout_s} s")
        time.sleep(max(0.0, remaining))
        self.stop()


class _Player:
    """Plays an armed cycle on the simulated wires, on its own thread: back to back on the generator's own clock, or
    once for each edge at the input pin."""

    def __init__(
        self,
        generator: SimulatedGenerator,
        wiring: SimulatedWiring,
        cycle: Cycle,
        edges: list[tuple[float, str, bool]],
        length: float,
        count: int | None,
    ) -> None:
        self._id = generator.id
        self._wiring = wiring
        self._edges = edges
        self._length = length
        self._left = count
        self.counted = count is not None
        self.done = threading.Event()
        self._stopped = threading.Event()
        self._triggers: queue.SimpleQueue[float | None] = queue.SimpleQueue()
        self._free_at = 0.0
        self._input = cycle.start.pin if isinstance(cycle.start, InputEdges) else None
        if self._input is not None:
            wiring.listen(self._id, self._input, self._on_edge)
        self._thread = threading.Thread(target=self._run, name=f"{self._id}-player", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._stopped.set()
        self._triggers.put(None)
        if self._input is not None:
            self._wiring.unlisten(self._id, self._input, self._on_edge)
        if self._thread is not threading.current_thread():
            self._thread.join()

    def _on_edge(self, on: bool, at: float) -> None:
        """Start a cycle at ``at`` unless the last one still plays then."""
        if on and at >= self._free_at:
            self._free_at = at + self._length
            self._triggers.put(at)

    def _run(self) -> None:
        began = time.monotonic()
        while not self._stopped.is_set() and self._left != 0:
            if self._input is not None:
                edge = self._triggers.get()
                if edge is None or self._stopped.is_set():
                    return
                began = edge
            self._play(began)
            began += self._length
            if self._left is not None:
                self._left -= 1
        if self._left == 0:
            self.done.set()

    def _play(self, began: float) -> None:
        """Play 1 cycle that began at ``began`` on :func:`time.monotonic`. Turns already due go at once."""
        for at, pin, on in self._edges:
            due = began + at
            if self._stopped.wait(max(0.0, due - time.monotonic())):
                return
            # This thread is not a device's: hand each turn to the wiring's own thread, with the time it was due.
            self._wiring.call_soon(lambda pin=pin, on=on, due=due: self._wiring.send(self._id, pin, on, due))
        self._stopped.wait(max(0.0, began + self._length - time.monotonic()))


__all__ = ["SimulatedGenerator"]
