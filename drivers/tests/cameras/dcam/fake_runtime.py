"""Read-only DCAM runtime for the controller's property-discovery and disposal test."""

from __future__ import annotations

import ctypes
from dataclasses import dataclass, field

from vxl_drivers.cameras.dcam.sdk import dcamapi

E = dcamapi.DCAMERR
PA = dcamapi.PROPATTR
TYPE = {"mode": 1, "long": 2, "real": 3}
UNIT = {"s": 1, "C": 2, "um": 7}


@dataclass
class Property:
    id: int
    name: str
    type: str
    value: float
    min: float
    max: float
    step: float = 0.0
    texts: dict[int, str] = field(default_factory=dict)
    writable: bool = True
    ready: bool = False  # ACCESSREADY: writable with a buffer allocated
    busy: bool = False  # ACCESSBUSY: writable while capturing
    unit: str = ""
    elements: int = 0  # >0: array base with this many elements; NUMBER-OF id given by count_id
    count_id: int = 0
    step_element: int = 0


def orca_properties() -> list[Property]:
    """The C13440-20CU property set in AREA mode (values measured on the camera, trimmed)."""
    on_off = {1: "OFF", 2: "ON"}
    pol = {1: "NEGATIVE", 2: "POSITIVE"}
    props = [
        Property(
            0x400210,
            "SENSOR MODE",
            "mode",
            1,
            1,
            16,
            texts={1: "AREA", 12: "PROGRESSIVE", 14: "SPLIT VIEW", 16: "DUAL LIGHT SHEET"},
        ),
        Property(0x400110, "READOUT SPEED", "long", 2, 1, 2, 1),
        Property(0x400130, "READOUT DIRECTION", "mode", 5, 5, 5, texts={5: "DIVERGE"}, writable=False),
        Property(0x420120, "COLORTYPE", "mode", 1, 1, 1, texts={1: "B/W"}, writable=False),
        Property(0x420130, "BIT PER CHANNEL", "long", 16, 12, 16, 4),
        Property(
            0x100110,
            "TRIGGER SOURCE",
            "mode",
            1,
            1,
            4,
            texts={1: "INTERNAL", 2: "EXTERNAL", 3: "SOFTWARE", 4: "MASTER PULSE"},
            ready=True,
            busy=True,
        ),
        Property(0x100210, "TRIGGER MODE", "mode", 1, 1, 6, texts={1: "NORMAL", 6: "START"}, ready=True),
        Property(
            0x100120, "TRIGGER ACTIVE", "mode", 1, 1, 3, texts={1: "EDGE", 2: "LEVEL", 3: "SYNCREADOUT"}, ready=True
        ),
        Property(0x1F0300, "TRIGGER GLOBAL EXPOSURE", "mode", 3, 3, 5, texts={3: "DELAYED", 5: "GLOBAL RESET"}),
        Property(0x100220, "TRIGGER POLARITY", "mode", 1, 1, 2, texts=pol, ready=True, busy=True),
        Property(0x100230, "TRIGGER CONNECTOR", "mode", 2, 2, 2, texts={2: "BNC"}, writable=False),
        Property(0x100240, "TRIGGER TIMES", "long", 1, 1, 10000, 1, ready=True, busy=True),
        Property(0x100260, "TRIGGER DELAY", "real", 0, 0, 10, 1e-6, ready=True, busy=True, unit="s"),
        Property(
            0x100270, "INTERNAL TRIGGER HANDLING", "mode", 1, 1, 1, texts={1: "SHORTER EXPOSURE TIME"}, writable=False
        ),
        Property(0x200310, "SENSOR TEMPERATURE", "real", -10, -50, 100, 1, writable=False, unit="C"),
        Property(
            0x200340, "SENSOR COOLER STATUS", "mode", 2, 1, 3, texts={1: "OFF", 2: "READY", 3: "BUSY"}, writable=False
        ),
        Property(
            0x1F0110, "EXPOSURE TIME", "real", 0.01, 0.001003669, 10.000004211, 1e-8, ready=True, busy=True, unit="s"
        ),
        Property(0x470010, "DEFECT CORRECT MODE", "mode", 2, 1, 2, texts=on_off, ready=True, busy=True),
        Property(
            0x470030,
            "HOT PIXEL CORRECT LEVEL",
            "mode",
            1,
            1,
            3,
            texts={1: "STANDARD", 2: "MINIMUM", 3: "AGGRESSIVE"},
            ready=True,
            busy=True,
        ),
        Property(0x401110, "BINNING", "mode", 1, 1, 4, texts={1: "1x1", 2: "2x2", 4: "4x4"}),
        Property(0x402110, "SUBARRAY HPOS", "long", 0, 0, 2044, 4),
        Property(0x402120, "SUBARRAY HSIZE", "long", 2048, 4, 2048, 4),
        Property(0x402130, "SUBARRAY VPOS", "long", 0, 0, 2044, 4),
        Property(0x402140, "SUBARRAY VSIZE", "long", 2048, 4, 2048, 4),
        Property(0x402150, "SUBARRAY MODE", "mode", 1, 1, 2, texts=on_off),
        Property(0x380510, "INTENSITY LUT MODE", "mode", 1, 1, 2, texts={1: "THROUGH", 2: "PAGE"}, ready=True),
        Property(0x380520, "INTENSITY LUT PAGE", "mode", 1, 1, 1, writable=False),
        Property(0x400620, "EXTRACTION MODE", "mode", 1, 1, 1, texts={1: "OFF"}, writable=False),
        Property(0x403010, "TIMING READOUT TIME", "real", 0.0249942857, 0, 0, writable=False, unit="s"),
        Property(0x403020, "TIMING CYCLIC TRIGGER PERIOD", "real", 0, 0, 0, writable=False, unit="s"),
        Property(0x403030, "TIMING MIN TRIGGER BLANKING", "real", 0, 0, 0, writable=False, unit="s"),
        Property(0x403050, "TIMING MIN TRIGGER INTERVAL", "real", 0.0249942857, 0, 0, writable=False, unit="s"),
        Property(
            0x403090, "TIMING GLOBAL EXPOSURE DELAY", "real", 0.0149965714, 0, 0.0249943, writable=False, unit="s"
        ),
        Property(
            0x403060, "TIMING EXPOSURE", "mode", 3, 1, 3, texts={1: "AFTER READOUT", 3: "ROLLING"}, writable=False
        ),
        Property(
            0x403070, "TIMING INVALID EXPOSURE PERIOD", "real", 0.0149965714, 0, 0.0149966, writable=False, unit="s"
        ),
        Property(0x403810, "INTERNAL FRAME RATE", "real", 40.009144947, 0.1, 40.009144947, writable=False),
        Property(0x403820, "INTERNAL FRAME INTERVAL", "real", 0.0249942857, 0.0249943, 10, writable=False, unit="s"),
        Property(0x403840, "INTERNAL LINE SPEED", "real", 0.6670524691, 0.667052, 0.667052, writable=False),
        Property(
            0x403850,
            "INTERNAL LINE INTERVAL",
            "real",
            9.74436090225564e-06,
            9.744e-06,
            9.744e-06,
            writable=False,
            unit="s",
        ),
        Property(0x421010, "FRAMEBUNDLE MODE", "mode", 1, 1, 1, texts={1: "OFF"}, writable=False),
        Property(0x421020, "FRAMEBUNDLE NUMBER", "long", 2, 2, 2, writable=False),
        Property(0x421030, "FRAMEBUNDLE ROWBYTES", "long", 4096, 4096, 4096, 4096, writable=False),
        Property(0x421040, "FRAMEBUNDLE FRAME STEP BYTES", "long", 8388608, 8388608, 8388608, writable=False),
        Property(0x420210, "IMAGE WIDTH", "long", 2048, 4, 2048, 1, writable=False),
        Property(0x420220, "IMAGE HEIGHT", "long", 2048, 4, 2048, 1, writable=False),
        Property(0x420230, "IMAGE ROWBYTES", "long", 4096, 2, 4096, 2, writable=False),
        Property(0x420240, "IMAGE FRAMEBYTES", "long", 8388608, 2, 8388608, 2, writable=False),
        Property(0x420250, "IMAGE TOP OFFSET BYTES", "long", 0, 0, 0, writable=False),
        Property(0x420270, "IMAGE PIXEL TYPE", "mode", 2, 1, 3, texts={1: "MONO8", 2: "MONO16", 3: "MONO12"}),
        Property(0x420300, "IMAGE CAMERA STAMP", "long", 0, 0, 65535, 1),
        Property(0x420330, "BUFFER ROWBYTES", "long", 4096, 2, 4096, 1, writable=False),
        Property(0x420340, "BUFFER FRAMEBYTES", "long", 8388608, 2, 8388608, 1, writable=False),
        Property(0x420350, "BUFFER TOP OFFSET BYTES", "long", 0, 0, 0, writable=False),
        Property(
            0x420360, "BUFFER PIXEL TYPE", "mode", 2, 1, 3, texts={1: "MONO8", 2: "MONO16", 3: "MONO12"}, writable=False
        ),
        Property(0x420410, "RECORD FIXED BYTES PER FILE", "long", 256, 256, 256, 1, writable=False),
        Property(0x420420, "RECORD FIXED BYTES PER SESSION", "long", 800, 0, 1104, 1, writable=False),
        Property(0x420430, "RECORD FIXED BYTES PER FRAME", "long", 8388656, 0, 8388688, 1, writable=False),
        Property(0x1C0010, "NUMBER OF OUTPUT TRIGGER CONNECTOR", "long", 3, 3, 3, writable=False),
        Property(0x1C0190, "OUTPUT TRIGGER PRE HSYNC COUNT", "long", 0, 0, 2047, 1, ready=True, busy=True),
        Property(
            0x1E0020,
            "MASTER PULSE MODE",
            "mode",
            1,
            1,
            3,
            texts={1: "CONTINUOUS", 2: "START", 3: "BURST"},
            ready=True,
            busy=True,
        ),
        Property(
            0x1E0030,
            "MASTER PULSE TRIGGER SOURCE",
            "mode",
            1,
            1,
            2,
            texts={1: "EXTERNAL", 2: "SOFTWARE"},
            ready=True,
            busy=True,
        ),
        Property(0x1E0040, "MASTER PULSE INTERVAL", "real", 0.1, 1e-5, 10, 1e-6, ready=True, busy=True, unit="s"),
        Property(0x1E0050, "MASTER PULSE BURST TIMES", "long", 1, 1, 10000, 1, ready=True, busy=True),
        Property(0xFF0010, "SYSTEM ALIVE", "mode", 2, 1, 2, texts={1: "OFFLINE", 2: "ONLINE"}, writable=False),
        Property(0xFFE010, "CONVERSION FACTOR COEFF", "real", 0.45, 0, 255.99, 0.01, writable=False),
        Property(0xFFE020, "CONVERSION FACTOR OFFSET", "real", 100, -65535, 65535, 1, writable=False),
        Property(0x4201C0, "NUMBER OF VIEW", "long", 1, 1, 2, 1, writable=False),
        Property(0x420810, "IMAGE DETECTOR PIXEL WIDTH", "real", 6.5, 6.5, 6.5, writable=False, unit="um"),
        Property(0x420820, "IMAGE DETECTOR PIXEL HEIGHT", "real", 6.5, 6.5, 6.5, writable=False, unit="um"),
        Property(0x420830, "IMAGE DETECTOR PIXEL NUM HORZ", "long", 2048, 2048, 2048, writable=False),
        Property(0x420840, "IMAGE DETECTOR PIXEL NUM VERT", "long", 2048, 2048, 2048, writable=False),
        Property(0x410A10, "TIME STAMP PRODUCER", "mode", 5, 5, 5, texts={5: "IMAGING DEVICE"}, writable=False),
        Property(0x410A20, "FRAME STAMP PRODUCER", "mode", 5, 5, 5, texts={5: "IMAGING DEVICE"}, writable=False),
    ]
    # output trigger arrays: 3 elements, element step 0x100, count in NUMBER OF OUTPUT TRIGGER CONNECTOR
    arrays = [
        (0x1C0110, "SOURCE", "mode", 2, 2, 6, 0, {2: "READOUT END", 3: "VSYNC", 6: "TRIGGER"}, True, ""),
        (0x1C0120, "POLARITY", "mode", 1, 1, 2, 0, pol, True, ""),
        (0x1C0130, "ACTIVE", "mode", 1, 1, 1, 0, {1: "EDGE"}, False, ""),
        (0x1C0140, "DELAY", "real", 0, 0, 10, 1e-6, {}, True, "s"),
        (0x1C0150, "PERIOD", "real", 1e-6, 1e-6, 10, 1e-6, {}, True, "s"),
        (
            0x1C0160,
            "KIND",
            "mode",
            1,
            1,
            5,
            0,
            {1: "LOW", 2: "EXPOSURE", 3: "PROGRAMABLE", 4: "TRIGGER READY", 5: "HIGH"},
            True,
            "",
        ),
        (
            0x1C0170,
            "BASE SENSOR",
            "mode",
            16,
            1,
            16,
            0,
            {1: "VIEW 1", 2: "VIEW 2", 15: "ANY VIEW", 16: "ALL VIEWS"},
            True,
            "",
        ),
    ]
    for base, what, t, v, lo, hi, st, texts, wr, unit in arrays:
        for k in range(3):
            props.append(
                Property(
                    base + k * 0x100,
                    f"OUTPUT TRIGGER {what}[{k}]",
                    t,
                    v,
                    lo,
                    hi,
                    st,
                    dict(texts),
                    wr,
                    ready=True,
                    busy=True,
                    unit=unit,
                    elements=3 if k == 0 else 0,
                    count_id=0x1C0010,
                    step_element=0x100,
                )
            )
    return props


class FakeDcamLib:
    """Expose one ORCA-Flash4.0 V3 with the properties it reports in AREA mode."""

    def __init__(self):
        self.open_index: int | None = None
        properties = orca_properties()
        self.props = {p.id: p for p in properties}
        # DCAM enumerates an array's base ID. The remaining IDs come from its element count and stride.
        self.base_ids = sorted(p.id for p in properties if "[" not in p.name or p.name.endswith("[0]"))

    def dcamapi_init(self, param):
        param._obj.iDeviceCount = 1
        return 1

    def dcamdev_open(self, param):
        device = param._obj
        if device.index != 0:
            return E.INVALIDCAMERA
        self.open_index = device.index
        device.hdcam = 0x1000
        return 1

    def dcamdev_close(self, _handle):
        self.open_index = None
        return 1

    def dcamdev_getstring(self, _handle, param):
        info = param._obj
        strings = {
            dcamapi.IDSTR.BUS: "USB3",
            dcamapi.IDSTR.CAMERAID: "S/N: 303083",
            dcamapi.IDSTR.VENDOR: "Hamamatsu",
            dcamapi.IDSTR.MODEL: "C13440-20CU",
            dcamapi.IDSTR.CAMERAVERSION: "4.31.B",
            dcamapi.IDSTR.DRIVERVERSION: "1.2.6.7243",
            dcamapi.IDSTR.MODULEVERSION: "26.11.4322.7243",
            dcamapi.IDSTR.DCAMAPIVERSION: "4.00",
            dcamapi.IDSTR.CAMERA_SERIESNAME: "ORCA-Flash4.0 V3",
        }
        value = strings.get(info.iString)
        if value is None:
            return E.UNKNOWNSTRID
        self._write_text(info, value)
        return 1

    @staticmethod
    def _write_text(param, value: str) -> None:
        address = ctypes.c_void_p.from_address(ctypes.addressof(param) + type(param).text.offset).value
        assert address is not None
        encoded = value.encode()[: param.textbytes - 1] + b"\0"
        ctypes.memmove(address, encoded, len(encoded))

    def dcamprop_getattr(self, _handle, param):
        attr = param._obj
        prop = self.props[attr.iProp]
        flags = TYPE[prop.type] | PA.READABLE | PA.HASRANGE
        if prop.writable:
            flags |= PA.WRITABLE
        if prop.ready:
            flags |= PA.ACCESSREADY
        if prop.busy:
            flags |= PA.ACCESSBUSY
        if prop.texts:
            flags |= PA.HASVALUETEXT
        attr.attribute = ctypes.c_int32(flags).value
        attr.iUnit = UNIT.get(prop.unit, 0)
        attr.valuemin, attr.valuemax, attr.valuestep, attr.valuedefault = prop.min, prop.max, prop.step, prop.value
        if prop.elements:
            attr.iProp_NumberOfElement, attr.iProp_ArrayBase, attr.iPropStep_Element = (
                prop.count_id,
                prop.id,
                prop.step_element,
            )
        return 1

    def dcamprop_getvalue(self, _handle, pid, pvalue):
        pvalue._obj.value = self.props[pid].value
        return 1

    def dcamprop_queryvalue(self, _handle, pid, pvalue, _option):
        current = pvalue._obj
        higher = [value for value in self.props[pid].texts if value > current.value]
        if not higher:
            return E.OUTOFRANGE
        current.value = min(higher)
        return 1

    def dcamprop_getnextid(self, _handle, pprop, _option):
        current = pprop._obj
        next_id = next((pid for pid in self.base_ids if pid > current.value), None)
        if next_id is None:
            return E.NOPROPERTY
        current.value = next_id
        return 1

    def dcamprop_getname(self, _handle, pid, buf, size):
        buf.value = self.props[pid].name.encode()[: size - 1]
        return 1

    def dcamprop_getvaluetext(self, _handle, param):
        info = param._obj
        text = self.props[info.iProp].texts.get(int(info.value))
        if text is None:
            return E.NOVALUETEXT
        self._write_text(info, text)
        return 1
