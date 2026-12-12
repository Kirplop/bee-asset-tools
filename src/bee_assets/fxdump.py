"""Read the supported subset of x64-zt's S2 FxEffectDef dump format."""
import math
from pathlib import Path
from struct import iter_unpack, pack_into, unpack_from

from .paths import asset_name, read_bytes, reference_name

HEADER_SIZE = 72
ELEMENT_SIZE = 360
_TYPES = {0: "billboard", 1: "oriented", 2: "rotated", 3: "tail", 4: "line",
          8: "cloud", 9: "spark_cloud", 11: "model", 12: "omni_light", 14: "sound", 17: "runner"}
_VISUALS = {11: "xmodel", 14: "sound", 17: "fx"}


def _finite(data):
    if any(not math.isfinite(x) for x, in iter_unpack("<f", data)):
        raise ValueError("Non-finite FX data")


def _pointer(record, offset, required=True):
    # Dumps contain process addresses. Only presence matters to the reader.
    present = any(record[offset:offset + 8])
    if required and not present:
        raise ValueError("Missing FX pointer")
    pack_into("<Q", record, offset, int(present))
    return present


class _Reader:
    def __init__(self, data):
        self.data = data
        self.pos = 0
        self.entries = []
        self.refs = set()
        self.runtime_size = 0
        self.reference_bytes = 0

    def take(self, size):
        start = self.pos
        self.pos += size
        if self.pos > len(self.data):
            raise ValueError("Truncated FX dump")
        return memoryview(self.data)[start:self.pos]

    def array(self, count, stride=1):
        if unpack_from("<BBI", self.take(6)) != (8, 1, count):
            raise ValueError("Expected an inline FX array with matching length")
        self.entries.append(None)
        self.runtime_size += count * stride
        return self.take(count * stride)

    def text(self, kind, present=True):
        # Only complete, previously read strings and same-kind assets can be shared.
        tag = 7 if kind in ("xmodel", "material") else 6
        marker = self.take(1)[0]
        if marker == 9 and present:
            index, offset = unpack_from("<II", self.take(8))
            if (offset or index >= len(self.entries) or not self.entries[index]
                    or self.entries[index][0] != kind):
                raise ValueError("Invalid FX reference offset")
            name = self.entries[index][1]
        else:
            if marker != tag or self.take(1)[0] != present:
                raise ValueError(f"Invalid FX {kind} tag")
            if not present:
                return
            end = self.data.find(b"\0", self.pos, self.pos + 1021)
            if end == -1:
                raise ValueError("Missing or oversized FX string")
            name = self.data[self.pos:end].decode()
            self.pos = end + 1
            if kind != "label":
                reference_name(name)
            if kind not in ("label", "root"):
                self.refs.add((kind, name))
                if len(self.refs) > 4096:
                    raise ValueError("Too many FX dependencies")
            self.entries.append((kind, name))
        if kind == "label":
            self.runtime_size += len(name.encode()) + 1
        elif kind in ("sound", "fx"):
            self.reference_bytes += len(name.encode()) + 1
        return name

    def element(self, record, looping):
        typ, _, count, velocity, visual = record[188:193]
        if typ not in _TYPES or not count:
            raise ValueError(f"Unsupported FX element type {typ} or empty visual list")
        base, amount = unpack_from("<ii", record, 8)
        if looping:
            if min(base, amount) <= 0:
                raise ValueError("Invalid FX loop interval or count")
        elif min(base, amount) < 0 or base + amount > 65535:
            raise ValueError("Invalid FX spawn count")
        delay, extra_delay, life, extra_life = unpack_from("<4i", record, 44)
        if (life <= 0 or min(delay, extra_delay, extra_life) < 0
                or delay + extra_delay + life + extra_life > 0x7fffffff):
            raise ValueError("Invalid FX delay or lifetime")
        for start, end in ((16, 44), (60, 180), (224, 248), (272, 288), (308, 348)):
            _finite(record[start:end])
        cols, rows, frames = unpack_from("<BBh", record, 184)
        if cols + rows > 14 or not 0 <= frames <= 1 << (cols + rows):
            raise ValueError("Invalid FX atlas dimensions")

        for offset, length in ((200, (velocity + 1) * 148), (208, (visual + 1) * 120)):
            _pointer(record, offset)
            _finite(self.array(length))
        if typ == 12:  # Omni lights have an extended definition instead of a visual.
            if count != 1 or _pointer(record, 216, False):
                raise ValueError("Unexpected FX omni light visual")
        else:
            _pointer(record, 216)
            if count > 1:
                visuals = self.array(count, 8)
                for index in range(count):
                    _pointer(visuals, index * 8)
            for _ in range(count):
                self.text(_VISUALS.get(typ, "material"))
        for offset in (248, 256, 264):
            self.text("fx", _pointer(record, offset, False))
        if typ == 12:
            _pointer(record, 288)
            light = self.array(1, 32)
            _finite(light[:16])
            self.text("label", _pointer(light, 24, False))
        elif _pointer(record, 288, False) or self.take(2) != b"\x08\0":
            raise ValueError("Unsupported extended FX data")
        self.text("label", _pointer(record, 352, False))
        return _TYPES[typ]


def read(path: Path, name: str | None = None):
    """Validate a dump, normalize pointers and optionally rename the root effect."""
    if name is not None:
        asset_name(name, nested=True)
    data = bytearray(read_bytes(path, 16 << 20))
    reader = _Reader(data)
    header = reader.array(1, HEADER_SIZE)
    _pointer(header, 0)
    _pointer(header, 64)
    _finite(header[32:44])
    _finite(header[52:60])
    size, life, loops, single, emitted = unpack_from("<5i", header, 12)
    count = loops + single + emitted
    if min(loops, single, emitted, life) < 0 or not 1 <= count <= 255 or (loops and not life):
        raise ValueError("Invalid FX element counts or loop duration")
    source = reader.text("root")
    name_end = reader.pos
    records = reader.array(count, ELEMENT_SIZE)
    types = []
    for i in range(count):
        try:
            record = records[i * ELEMENT_SIZE:(i + 1) * ELEMENT_SIZE]
            types.append(reader.element(record, i < loops))
        except ValueError as exc:
            raise ValueError(f"{source} element {i}: {exc}") from exc
    if reader.pos != len(data):
        raise ValueError("Trailing data in FX dump")
    # String references may be shared. Tags and asset names are never runtime data.
    if not reader.runtime_size <= size <= reader.runtime_size + reader.reference_bytes:
        raise ValueError("Invalid FX runtime size")
    if any(kind == "fx" and ref.casefold() == (name or source).casefold()
           for kind, ref in reader.refs):
        raise ValueError("Self-referencing FX")
    summary = {"format": "S2 FX", "name": source, "looping": loops, "one_shot": single,
               "emitted": emitted, "elements": types, "dependencies": sorted(reader.refs)}
    if name is None or source == name:
        return bytes(data), summary, reader.refs
    return bytes(data[:6 + HEADER_SIZE + 2] + name.encode() + data[name_end - 1:]), summary, reader.refs
