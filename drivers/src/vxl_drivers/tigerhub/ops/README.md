# Tiger serial protocol reference

The operations, parser, and models that make up the ASI Tiger / MS2000 serial command layer used by the ASI drivers (`vxl_drivers.axes`). `TigerHub` and `TigerBox` drive these operations; this document is the wire-level reference behind them.

## Common shape

Each operation is a small class in [`ops/`](.) with a `request(...)` factory. The factory returns a typed
`Request[T]` containing:

- `payload: bytes` — the ASCII command line to send.
- `decode: Callable[[Sequence[Reply]], T]` — the response decoder.
- `retry_safe: bool` — whether the serial exchange may resend the command after an unusable reply.

Decoders consume a sequence because a single command can produce several reply frames. Commands that accumulate or
start work, such as relative moves, buffered loads, and scan starts, are marked non-retryable.

Command lines are assembled by helpers in [`../protocol/linefmt.py`](../protocol/linefmt.py): `_line(verb, payload=None, addr=None)` joins the verb, an optional payload, and an optional card address, terminating with `\r`. When an operation targets a specific card, its hex address is prepended to the verb (e.g. `V` → `31V`).

Replies are parsed by `asi_parse` (see the Parser section below) into a `Reply`. Operation decoders enforce their own reply
contract and raise `ASIDecodeError` when the response cannot be interpreted. The shared helpers in
[`../protocol/replies.py`](../protocol/replies.py) distinguish missing, error, acknowledgement, and data replies.

## Motion — [`motion.py`](motion.py)

| Op | Verb | Input | Example command | Output |
|----|------|-------|-----------------|--------|
| `WhereOp` | `W` | axes | `W X Y\r` | `dict[str, float]` |
| `MoveAbsOp` | `M` | `Mapping[axis, float]` | `M X=1.000000 Y=2.500000\r` | `None` |
| `MoveRelOp` | `R` | `Mapping[axis, float]` | `R X=0.010000\r` | `None` |
| `HereOp` | `H` | `Mapping[axis, float]` | `H X=0.000000\r` | `None` |
| `HomeOp` | `!` | axes | `! X Y\r` | `None` |
| `HaltOp` | `\` | none | `\\r` | `None` |
| `CardHaltOp` | `HALT` | card | `31HALT\r` | `None` |
| `StatusByteOp` | `RS` | axis | `RS X\r` | Decimal status byte as an `int` |
| `IsAxisBusyOp` | `RS` | axes | `RS X? Y?\r` | `dict[str, bool]` (`B` → moving, `N` → idle) |

The bare halt stops every card. The axis driver uses the addressed halt, which stops all axes on one card.
Its decoder accepts `:N-21` when the halt interrupts a move. `RS X` reads the status bits for X, while
`RS X?` asks whether X is moving.

## Parameters — [`params.py`](params.py)

Parameter access is generic over a `TigerParam` spec:

```python
@dataclass(frozen=True)
class TigerParam[T: (int | float | str | bool)]:
    name: str  # "SPEED"
    verb: str  # "S"
    typ: Callable[[str], T]  # converter applied to each reply value
    per_axis: bool = True
```

| Op | Command form | Input | Example | Output |
|----|--------------|-------|---------|--------|
| `GetParamOp` | `<verb> <axis>?…` | `(TigerParam, axes)` | `S X? Y?\r` | `dict[str, T]` |
| `SetParamOp` | `<verb> <axis>=<value>…` | `(TigerParam, Mapping[axis, T])` | `S X=5.5 Y=6.0\r` | `None` |

Parameter reads deliberately return an empty mapping when a firmware/axis combination is silent or refuses an
unsupported parameter. Parameter writes still raise when refused.

The `TigerParams` registry defines the known parameters:

| Name | Verb | Type | Name | Verb | Type |
|------|------|------|------|------|------|
| `SPEED` | `S` | float | `CONTROL_MODE` | `PM` | str |
| `ACCEL` | `AC` | float | `ENCODER_CNTS` | `CNTS` | float |
| `BACKLASH` | `B` | float | `AXIS_ID` | `Z2B` | int |
| `HOME_POS` | `HM` | float | `PID_P` | `KP` | float |
| `LIMIT_LOW` | `SL` | float | `PID_I` | `KI` | float |
| `LIMIT_HIGH` | `SU` | float | `PID_D` | `KD` | float |
| `JOYSTICK_MAP` | `J` | int | `HOME_SPEED` | `HS` | float |

## Status — [`status.py`](status.py)

| Op | Verb | Input | Output | Errors |
|----|------|-------|--------|--------|
| `GetWhoOp` | `N` | none | `list[WhoReportItem]` | returns `[]` on empty |
| `IsBoxBusyOp` | `/` | none | `bool` (`B` → busy) | raises `ASIDecodeError("STATUS")` |
| `GetVersionOp` | `V` | addr? | `str` | returns reply text |
| `SetModeOp` | `VB` | `(ASIMode, addr?)` | `None` | raises `ASIDecodeError("VB")` |
| `GetAxisStateOp` | `INFO` | axis | `AxisState` | delegates to `AxisState.from_text` |
| `GetPiezoInfoOp` | `PZINFO` | addr | `str` | returns reply text |
| `GetBuildOp` | `BU X` | addr? | `BuildReport` | delegates to `BuildReport.from_text` |
| `GetCardMods` | `BU X` | addr? | `set[str]` | returns parsed module names |

`SetModeOp` sends `VB F=1` for Tiger mode and `VB F=0` for MS2000.

## Scan — [`scan.py`](scan.py)

| Op | Verb | Input | Output |
|----|------|-------|--------|
| `ScanBindAxesOp` | `SCAN` | `(card, *, fast_axis_id, slow_axis_id, pattern)` | `None` |
| `ScanROp` | `SCANR` | `(card, key_values)` | `None` |
| `ScanVOp` | `SCANV` | `(card, key_values)` | `None` |
| `ScanRunOp` | `SCAN` | `(card, "S"` start `/ "P"` stop`)` | `None` |
| `ArrayOp` | `AR` | `(card, ArrayScanConfig?)` | `None` |
| `AutoHomeOp` | `AH` | `(card, AutoHomeConfig)` | `None` |

All scan ops are card-addressed and raise `ASIDecodeError` on an error reply. The `SCANR` / `SCANV` key/value fields are built by `ScanRConfig.to_kv()` / `ScanVConfig.to_kv()`:

- **`SCANR`** (fast axis): `X` start [mm], `Y` stop [mm] (distance mode), `Z` encoder ticks between pulses, `F` pixel count (pixel-count mode), `R` retrace speed [%].
- **`SCANV`** (slow axis): `X` start [mm], `Y` stop [mm], `Z` number of lines, `F` overshoot time [ms], `T` overshoot factor.

## Step-and-shoot and TTL — [`step_shoot.py`](step_shoot.py)

| Op | Verb | Input | Output |
|----|------|-------|--------|
| `SetRingBufferModeOp` | `RM` | `(addr?, *, clear_buffer?, enabled_mask?, mode?)` | `None` |
| `LoadBufferedMoveOp` | `LD` | `(addr?, Mapping[axis, float])` | `None` |
| `SetTTLModesOp` | `TTL` | `(addr?, TTLConfig)` | `None` |
| `GetTTLModesOp` | `TTL` | addr | `TTLConfig` |
| `ProbeTTLOutOp` | `TTL O?` | addr | `bool` |
| `ProbeTTLOutOp2` | `TTL` | addr? | `bool` (legacy fallback) |

### TTL configuration

`TTLConfig` is the same object for SET (`to_kv`) and GET (`from_reply`). Each field maps to one TTL key:

| Field | Key | Type | Meaning |
|-------|-----|------|---------|
| `in0_mode` | `X` | `TTLIn0Mode \| int \| None` | IN0 input function |
| `out0_mode` | `Y` | `TTLOut0Mode \| int \| None` | OUT0 output function |
| `aux_state` | `Z` | `int \| None` | Auxiliary state / immediate latch |
| `out_polarity_inverted` | `F` | `bool \| None` | Output polarity — encoded `-1` if inverted, else `1` |
| `aux_mask` | `R` | `int \| None` | Auxiliary mask / enable bits |
| `aux_mode` | `T` | `int \| None` | Auxiliary mode / timing parameter |
| `raw` | — | `str \| None` | Normalized raw GET response retained for diagnostics |

Setters accept the named `X` and `Y` enums or raw integers; decoded values remain integers. `Z`, `R`, and `T` are
also raw integers because their meaning is card- and firmware-specific.

```python
class RingBufferMode(Enum):
    CONSUME = 0
    TTL_TRIGGERED = 1
    ONE_SHOT_AUTOPLAY = 2
    REPEAT_AUTOPLAY = 3
    ONE_SHOT_AUTOPLAY_NO_RETURN = 4


class TTLIn0Mode(Enum):
    OFF = 0
    MOVE_TO_NEXT_ABS_POSITION = 1
    REPEAT_LAST_REL_MOVE = 2
    AUTOFOCUS = 3
    ZSTACK_ENABLE = 4
    POSITION_REPORTING = 5
    INTERRUPT_ENABLED = 6
    ARRAY_MODE_MOVE_TO_NEXT_POSITION = 7
    IN0_LOCK_TOGGLE = 9
    OUT0_TOGGLE_STATE = 10
    SERVOLOCK_MODE = 11
    MOVE_TO_NEXT_REL_POSITION = 12
    SINGLE_AXIS_FUNCTION = 30


class TTLOut0Mode(Enum):
    ALWAYS_LOW = 0
    ALWAYS_HIGH = 1
    PULSE_AFTER_MOVING = 2
```

## Card — [`card.py`](card.py)

| Op | Verb | Input | Output |
|----|------|-------|--------|
| `CardAssistOp` | `CCA` | `(addr?, dict[str, Any])` | `None` |

## Joystick — [`joystick.py`](joystick.py)

| Op | Command form | Input | Output |
|----|--------------|-------|--------|
| `JoystickSetMappingOp` | `J X=2 Y=3…` | `(card, Mapping[axis, JoystickInput])` | `None` |
| `JoystickGetMappingOp` | `J X? Y?…` | `(card, axes)` | `dict[str, JoystickInput]` |
| `JoystickEnableOp` | `J X+ Y-…` | `(card, enable_axes, disable_axes)` | `None` |
| `JoystickPolarityOp` | `CCA Z=<code>` | `(card, axis_index, inverted)` | `None` |

Joystick inputs are selected from the `JoystickInput` enum (`NONE=0`, `DEFAULT=1`, `JOYSTICK_X=2`, `JOYSTICK_Y=3`, `CONTROL_KNOB=4`, wheels, `FOOTSWITCH=8`, `Z_WHEEL=22`, `F_WHEEL=23`, …). `JoystickPolarityOp` maps to a `CCA Z` code: `22 + axis_index * 2`, plus one when not inverted.

## Parser — [`../protocol/parser.py`](../protocol/parser.py)

```python
def asi_parse(raw: bytes) -> tuple[Reply, ASIMode | None]
```

- Detects framing automatically: documented `:N-<code>` replies are errors, acknowledgement markers imply MS2000
  syntax, and unprefixed data implies Tiger syntax.
- An empty read produces `Reply("EMPTY")` with unknown mode; it is not treated as an acknowledgement.
- Returns the parsed `Reply` and the detected `ASIMode` (`TIGER` / `MS2000`).
- Parsing is purely syntactic. An operation such as `WhereOp` maps positional values back to the axes captured in its
  request decoder.

## Models — [`../model/`](../model/)

- **`Reply`**, **`Request[T]`**, **`ASIMode`**, **`ASIAxisInfo`** ([`models.py`](../model/models.py)) — parsed reply,
  typed command/decoder pair, controller dialect, and per-axis descriptors.
- **`WhoReportItem`**, **`CardInfo`** ([`card_info.py`](../model/card_info.py)) — one entry of a `WHO` roster and its per-card aggregation.
- **`AxisState`** ([`axis_state.py`](../model/axis_state.py)) — decoded `INFO` axis state.
- **`BuildReport`** ([`build_report.py`](../model/build_report.py)) — decoded `BU X` build/module report.
- **`BoxInfo`** ([`box_info.py`](../model/box_info.py)) — the assembled controller inventory, built from structured reports rather than raw text:

  ```python
  BoxInfo(who: list[CardInfo], build: BuildReport | None = None, *,
          pzinfo=None, version=None, axis_ids=None, enc_cnts_per_mm=None)
  ```

  Key properties: `comm_addr` (`int | None`), `cards` (`list[CardInfo]`), `axes` (`dict[str, ASIAxisInfo]`), `motor_axes` (motors only), `axes_by_card` (`dict[int, set[ASIAxisInfo]]`), `build`, `version`, `controller`, and `issues` (diagnostics).
