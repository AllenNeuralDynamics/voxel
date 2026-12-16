"""Models of the ACS scan controller: its config and the global variables of its ACSPL+ programs.

Each ``*Parameters`` model lists the variables one program reads, named and typed as the ``global real`` /
``global int`` declarations in ``scan_pass.acsp`` and ``home.acsp`` (``tests/test_acs_model.py`` checks that they
agree). Building a model converts the values (``50`` becomes ``50.0`` in a ``float`` field), so the type written to
the controller is always the declared one.
"""

from typing import Literal, Self

from pydantic import Field, model_validator
from vxlib.schema import FrozenModel


class AcsControllerConfig(FrozenModel):
    """Connection, wiring and motion settings of the ACS controller (mm, mm/s).

    Every value comes from the config; no defaults.
    """

    communication_option: Literal["ethernet_tcp", "simulator"] = Field(
        description="How the host talks to the controller; 'simulator' uses the SPiiPlus stand-alone simulator"
    )
    address: str | None = Field(default=None, min_length=1, description="Controller IP or host name; ethernet_tcp only")
    port: int | None = Field(
        default=None,
        gt=0,
        le=65535,
        description="Controller TCP port (701 is the SPiiPlus stream port); ethernet_tcp only",
    )
    axis_x: int = Field(ge=0, description="Controller axis index of the scan axis (X)")
    axis_y: int = Field(ge=0, description="Controller axis index of the strip axis (Y)")
    scan_buffer: int = Field(
        ge=0, description="Controller program buffer that holds the scan pass; it is overwritten on connect"
    )
    home_buffer: int = Field(
        ge=0, description="Controller program buffer that holds the home move; it is overwritten on connect"
    )
    lci_off_buffer: int = Field(
        ge=0,
        description="Controller program buffer that holds the LCI-off cleanup; it is overwritten on connect",
    )
    d_buffer: int = Field(
        ge=0,
        description="Index of the controller's D-Buffer, where the global LCI struct is declared; firmware-dependent",
    )
    line_pulse_width_ms: float = Field(gt=0, description="Width of each line trigger pulse, in ms")
    scan_accel: float = Field(gt=0, description="Acceleration of the scan axis, in mm/s²")
    scan_decel: float = Field(gt=0, description="Deceleration of the scan axis, in mm/s²")
    home_mm: tuple[float, float] = Field(
        description="Home position (X, Y); reached by the home buffer, so it may lie outside limits_mm"
    )
    home_tolerance_mm: float = Field(
        gt=0,
        allow_inf_nan=False,
        description="How far each axis may be from home_mm and still count as at home: Z is referenced with XY at "
        "home, and the reference move must not reach the sample",
    )
    limits_mm: dict[Literal["x", "y"], tuple[float, float]] = Field(description="Reachable range per axis")

    @model_validator(mode="after")
    def _check_ranges(self) -> Self:
        if self.communication_option == "ethernet_tcp" and (self.address is None or self.port is None):
            raise ValueError("address and port are required when communication_option is ethernet_tcp")
        buffers = (self.scan_buffer, self.home_buffer, self.lci_off_buffer)
        if len(set(buffers)) != len(buffers):
            raise ValueError("scan_buffer, home_buffer and lci_off_buffer must be different buffers")
        if max(buffers) >= self.d_buffer:
            raise ValueError(f"scan_buffer, home_buffer and lci_off_buffer must be below d_buffer {self.d_buffer}")
        for axis, (low, high) in self.limits_mm.items():
            if low >= high:
                raise ValueError(f"limits_mm.{axis} must be [min, max], got [{low}, {high}]")
        return self


class HomeParameters(FrozenModel):
    """Variables of ``home.acsp``, written once when the program is loaded."""

    home_x_mm: float
    home_y_mm: float
    move_velocity_mm_s: float
    home_axis_x: int
    home_axis_y: int


class ScanParameters(FrozenModel):
    """Variables of ``scan_pass.acsp`` that stay the same for every strip of a job, written by ``configure``."""

    scan_margin_mm: float
    pixel_size_mm: float
    scan_speed_mm_s: float
    line_pulse_width_ms: float
    move_velocity_mm_s: float
    scan_accel: float
    scan_decel: float
    limit_min_mm: float
    limit_max_mm: float
    scan_axis: int


class StripParameters(FrozenModel):
    """Variables of ``scan_pass.acsp`` that change from strip to strip, written by ``run``."""

    scan_start_mm: float
    scan_end_mm: float
    scan_dir: int
