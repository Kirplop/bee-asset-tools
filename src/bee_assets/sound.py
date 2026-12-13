"""Prepare loaded sounds and alias lists for S2 ZoneTool."""

import json
import math
import re
import struct
from dataclasses import dataclass
from graphlib import CycleError, TopologicalSorter
from pathlib import Path
from tempfile import TemporaryDirectory

import numpy as np
from scipy.io import wavfile
from scipy.signal import resample_poly

from .paths import check_keys, device_name, input_file, mapping, reference_name
from .zone import write_csv

_RATE = 48000
_MAX_SECONDS = 120
_MAX_VALUES = 12_000_000
_MAX_FILES = 1024
_MAX_LAYERS = 128
_MAX_VARIATIONS = 8192
_MAX_WAV_BYTES = 64 * 1024**2
_SAMPLE_TYPES = {
    1: {8: "u1", 16: "<i2", 24: "<i4", 32: "<i4"},
    3: {32: "<f4", 64: "<f8"},
}

_REFERENCES = {
    "volumeFalloffCurve": "sndcurve",
    "lpfCurve": "distcurve",
    "reverbSendCurve": "reverbsendcurve",
    "sndContext": "sndcontext",
    "combatCone": "aliascombatcone",
}


@dataclass
class _Limits:
    audio_values: int = 128_000_000
    inputs: int = 4096
    template_bytes: int = 64 * 1024**2

    def count_audio(self, values):
        self.audio_values -= values
        if self.audio_values < 0:
            raise ValueError("Too much audio in one build. Split the manifest into smaller groups.")


def _number(value, label, low, high):
    if type(value) not in (int, float) or not low <= value <= high:
        raise ValueError(f"{label} must be between {low} and {high}")
    return value


def _range(spec, key, low, high):
    pair = spec[key]
    if not isinstance(pair, list):
        pair = [pair, pair]
    if len(pair) != 2:
        raise ValueError(f"Expected a number or [min, max] for {key}")
    first = _number(pair[0], key, low, high)
    return first, _number(pair[1], key, first, high)


def _names(items, label):
    if not isinstance(items, dict):
        raise ValueError(f"{label} must be an object")
    if len(items) > _MAX_FILES:
        raise ValueError(f"At most {_MAX_FILES} {label} per build")
    if len({name.casefold() for name in items}) != len(items):
        raise ValueError(f"Case-insensitive name collision in {label}")
    for name in items:
        if not re.fullmatch(r"[A-Za-z0-9_-]{1,128}", name) or device_name(name):
            raise ValueError(f"Invalid {label} name {name!r}")


def _wav_layout(stream):
    size = stream.seek(0, 2)
    if not 44 <= size <= _MAX_WAV_BYTES:
        raise ValueError("Expected a WAV file between 44 bytes and 64 MiB")
    stream.seek(0)
    riff, length, kind = struct.unpack("<4sI4s", stream.read(12))
    if riff != b"RIFF" or kind != b"WAVE" or length + 8 != size:
        raise ValueError("Expected a complete little-endian RIFF/WAVE file")

    fmt = payload = None
    for _ in range(512):
        if stream.tell() == size:
            break
        tag, length = struct.unpack("<4sI", stream.read(8))
        start = stream.tell()
        end = start + length
        if end > size:
            raise ValueError("WAV chunk extends beyond the file")
        if tag == b"fmt ":
            if fmt is not None or length not in (16, 18, 40):
                raise ValueError("Expected one standard WAV format chunk")
            fmt = stream.read(length)
        elif tag == b"data":
            if payload is not None or length == 0:
                raise ValueError("Expected one nonempty WAV data chunk")
            payload = start, length
        stream.seek(end + (length % 2 if end < size else 0))
    if stream.tell() != size or fmt is None or payload is None:
        raise ValueError("Invalid or excessive WAV chunks")

    code, channels, rate, byte_rate, align, bits = struct.unpack_from("<HHIIHH", fmt)
    if code == 0xfffe:
        # WAVE_FORMAT_EXTENSIBLE stores the actual encoding in a subtype GUID.
        extra, valid, _, code = struct.unpack_from("<HHII", fmt, 16)
        if (extra != 22 or valid > bits
                or fmt[28:] != bytes.fromhex("00001000800000aa00389b71")):
            raise ValueError("Invalid extensible WAV format")
    elif len(fmt) > 16 and fmt[16:] != b"\0\0":
        raise ValueError("Unsupported WAV format extension")
    dtype = _SAMPLE_TYPES.get(code, {}).get(bits)
    if not dtype or channels not in (1, 2):
        raise ValueError("Expected mono or stereo PCM (8/16/24/32-bit) or float (32/64-bit)")
    _number(rate, "WAV sample rate", 1000, 384000)
    if max(rate, _RATE) // math.gcd(rate, _RATE) > 1024:
        raise ValueError("Resampling ratio too complex. Convert the source to 48000 Hz first.")
    start, length = payload
    if align != channels * bits // 8 or byte_rate != rate * align or length % align:
        raise ValueError("Invalid WAV frame size, byte rate or data length")
    frames = length // align
    if frames > rate * _MAX_SECONDS or frames * channels > _MAX_VALUES:
        raise ValueError("WAV exceeds 120 seconds or 12 million sample values")
    stream.seek(start)
    return rate, frames, channels, bits, dtype, length


def _wav(path, limits=None, offset=0):
    try:
        with path.open("rb") as stream:
            rate, frames, channels, bits, dtype, length = _wav_layout(stream)
            out_frames = (frames * _RATE + rate - 1) // rate
            if offset + out_frames > _MAX_SECONDS * _RATE:
                raise ValueError(f"Mix exceeds {_MAX_SECONDS} seconds")
            if limits is not None:
                limits.count_audio(channels * max(frames, out_frames))
            payload = stream.read(length)
            if len(payload) != length:
                raise ValueError("Truncated WAV data")
    except (ValueError, OSError, struct.error) as exc:
        raise ValueError(f"Cannot read WAV {path}: {exc}") from exc
    if bits == 24:
        data = np.zeros(frames * channels, dtype="<i4")
        data.view("u1").reshape(-1, 4)[:, 1:] = np.frombuffer(payload, "u1").reshape(-1, 3)
    else:
        data = np.frombuffer(payload, dtype)
    if not np.isfinite(data).all():
        raise ValueError(f"Non-finite audio in {path}")
    return rate, data.reshape(frames, channels)


def inspect(path: Path) -> dict:
    """Describe an input WAV without changing its format."""
    rate, data = _wav(path)
    return {
        "format": "wav",
        "rate": rate,
        "channels": data.shape[1],
        "frames": len(data),
        "seconds": len(data) / rate,
        "dtype": data.dtype.name,
    }


def _audio(path, limits, offset=0):
    limits.inputs -= 1
    if limits.inputs < 0:
        raise ValueError("At most 4096 input WAVs per build, counting every layer")
    rate, raw = _wav(path, limits, offset)
    data = raw.astype(np.float64)
    if raw.dtype.kind == "u":
        data -= 128
    if raw.dtype.kind in "iu":
        data /= 2 ** (8 * raw.itemsize - 1)
    if rate != _RATE:
        div = math.gcd(rate, _RATE)
        data = resample_poly(data, _RATE // div, rate // div, axis=0)
    return data


def _mix(base, spec, limits):
    if isinstance(spec, str):
        return _audio(input_file(base, spec), limits)
    check_keys(spec, {"fps", "channels", "layers"}, "mix")
    layers = spec.get("layers")
    if not isinstance(layers, list) or not 1 <= len(layers) <= _MAX_LAYERS:
        raise ValueError(f"A mix requires 1 to {_MAX_LAYERS} layers")
    fps = _number(spec.get("fps", 30), "fps", 0.001, 10000)
    channels = spec.get("channels", 1)
    if type(channels) is not int or channels not in (1, 2):
        raise ValueError("channels must be 1 or 2")
    result = np.zeros((0, channels))
    for layer in layers:
        check_keys(layer, {"file", "frame", "gain_db"}, "layer")
        frame = _number(layer.get("frame", 0), "frame", 0, fps * _MAX_SECONDS)
        offset = round(frame * _RATE / fps)
        gain = _number(layer.get("gain_db", 0), "gain_db", -120, 24)
        data = _audio(input_file(base, layer.get("file")), limits, offset)
        end = offset + len(data)
        if channels == 1:
            data = data.mean(axis=1, keepdims=True)
        if end > len(result):
            limits.count_audio((end - len(result)) * channels)
            result.resize((end, channels))
        result[offset:end] += data * 10 ** (gain / 20)
    return result


def _write_sample(base, spec, target, limits):
    audio = _mix(base, spec, limits)
    if not np.isfinite(audio).all():
        raise ValueError(f"Non-finite mix for {target.name}")
    scale = 32768 / max(1.0, audio.max() * (32768 / 32767), -audio.min())
    sample = np.rint(audio * scale).astype("<i2")
    wavfile.write(target, _RATE, sample)
    rate, check = _wav(target)
    if rate != _RATE or check.dtype != np.int16 or not np.array_equal(sample, check):
        raise ValueError(f"WAV verification failed for {target.name}")
    return max(1, round(len(sample) * 1000 / _RATE))


def _template(path, spec, limits):
    limits.template_bytes -= path.stat().st_size
    if limits.template_bytes < 0:
        raise ValueError("Alias templates exceed 64 MiB in one build")
    donor = mapping(path)
    try:
        row = donor["aliases"][0]
        flags = row["flags"]
    except (KeyError, IndexError, TypeError) as exc:
        raise ValueError(f"Expected a ZoneTool alias list with flags in {path}") from exc
    if type(flags) is not int or not 0 <= flags <= 0xffffffff:
        raise ValueError(f"Invalid alias flags in {path}")
    if len(json.dumps(row, allow_nan=False)) > 32 * 1024:
        raise ValueError(f"Alias template row exceeds 32 KiB in {path}")
    speaker = row.get("speakerMap")
    if speaker is not None:
        if not isinstance(speaker, dict):
            raise ValueError("Invalid speaker map")
        if speaker.get("name"):
            reference_name(speaker["name"])
    if row.get("squelchName"):
        reference_name(row["squelchName"])
    mode = "2d" if flags & 128 else "3d"
    if spec.get("mode", mode) != mode:
        raise ValueError(f"Template {path} has mode {mode}")
    if "loop" in spec and spec["loop"] is not bool(flags & 1):
        raise ValueError(f"Loop setting disagrees with template {path}")
    if "volume_db" in spec:
        lo, hi = _range(spec, "volume_db", -120, 24)
        row.update(volMin=10 ** (lo / 20), volMax=10 ** (hi / 20))
    if "pitch_cents" in spec:
        lo, hi = _range(spec, "pitch_cents", -4800, 4800)
        row.update(pitchMin=2 ** (lo / 1200), pitchMax=2 ** (hi / 1200))
    if "polyphony" in spec:
        count = spec["polyphony"]
        if type(count) is not int or not 1 <= count <= 255:
            raise ValueError("polyphony requires an integer from 1 to 255")
        row["polyCount"] = count
    if "falloff" in spec:
        if mode != "3d":
            raise ValueError("falloff requires a 3d template")
        row["volumeFalloffCurve"] = reference_name(spec["falloff"])
    if "distance" in spec:
        lo, hi = _range(spec, "distance", 0, 1e9)
        if mode != "3d" or not isinstance(spec["distance"], list) or hi == 0:
            raise ValueError("distance requires a 3d template and [min, max] with max > 0")
        row.update(distMin=lo, distMax=hi)
    return row


def _alias(name, spec, base, lengths, refs, limits):
    items = spec["samples"]
    template = _template(input_file(base, spec.get("template")), spec, limits)
    modifiers = template.get("parameterModifiers") or []
    if not isinstance(modifiers, list) or len(modifiers) > 8:
        raise ValueError(f"Invalid parameter modifiers for {name}")
    for modifier in modifiers:
        if modifier:
            refs.add(("aliasparametermodifier", reference_name(modifier)))
    rows = []
    contexts = {}
    for index, item in enumerate(items):
        if isinstance(item, str):
            item = {"sample": item}
        check_keys(item, {"sample", "context"}, "variation")
        sample = item.get("sample")
        if not isinstance(sample, str) or sample not in lengths:
            raise ValueError(f"Unknown sample {sample!r} for alias {name}")
        context = item.get("context", "")
        if not isinstance(context, str) or (context and "" not in contexts):
            raise ValueError(f"Expected a default variation before named contexts in {name}")
        group = contexts.setdefault(context, {"aliasOffset": index, "count": 0})
        if group["aliasOffset"] + group["count"] != index:
            raise ValueError(f"Variations for each context must be contiguous in {name}")
        group["count"] += 1
        row = dict(
            template, aliasName=name, secondaryAliasName=spec.get("secondary"),
            chainAliasName=None, subtitle=None, subtitleCharacterName=None, subtitleFlags=0,
            soundFile={"type": 1, "exists": True, "loadedSound": sample},
            sequence=index + 1 if len(items) > 1 else 0, probability=1.0, variationType=4,
            sndContext=context, length=lengths[sample], normalize=0, normalizeLevel=1.0,
        )
        for prop, kind in _REFERENCES.items():
            value = row.get(prop)
            if value:
                refs.add((kind, reference_name(value)))
        rows.append(row)
    groups = list(contexts.values()) if len(contexts) > 1 else None
    return {"name": name, "aliases": rows, "contextList": groups}


def _order(aliases):
    graph = TopologicalSorter()
    variations = 0
    for name, spec in aliases.items():
        check_keys(spec, {"samples", "template", "secondary", "mode", "loop",
                          "volume_db", "pitch_cents", "distance", "falloff", "polyphony"}, "alias")
        items = spec.get("samples")
        if not isinstance(items, list) or not 1 <= len(items) <= 255:
            raise ValueError(f"Alias {name} requires 1 to 255 samples")
        variations += len(items)
        if variations > _MAX_VARIATIONS:
            raise ValueError(f"At most {_MAX_VARIATIONS} alias variations per build")
        graph.add(name)
        if "secondary" in spec:
            dep = spec["secondary"]
            if not isinstance(dep, str) or dep not in aliases:
                raise ValueError(f"Unknown secondary alias {dep!r} for {name}")
            graph.add(name, dep)
    try:
        return list(graph.static_order())
    except CycleError as exc:
        raise ValueError(f"Circular secondary alias dependency: {exc.args[1]}") from exc


def stage(manifest: Path, root: Path):
    """Write audio assets and return typed zone entries and external references."""
    config = mapping(manifest)
    check_keys(config, {"samples", "aliases"}, "manifest")
    samples = config.get("samples")
    aliases = config.get("aliases", {})
    _names(samples, "samples")
    _names(aliases, "aliases")
    if not samples:
        raise ValueError("Expected at least one sample")
    order = _order(aliases)
    limits = _Limits()
    sounds, wavs = root / "sounds", root / "loaded_sound"
    wavs.mkdir(parents=True)
    lengths = {}
    for name, spec in samples.items():
        lengths[name] = _write_sample(manifest.parent, spec, wavs / f"{name}.wav", limits)
    refs = set()
    if aliases:
        sounds.mkdir()
    for name in order:
        data = _alias(name, aliases[name], manifest.parent, lengths, refs, limits)
        (sounds / f"{name}.json").write_text(
            json.dumps(data, allow_nan=False) + "\n", encoding="utf-8"
        )
    entries = [("loaded_sound", name) for name in samples]
    entries.extend(("sound", name) for name in order)
    return entries, refs


def build(manifest: Path, output: Path) -> dict:
    """Prepare WAVs, alias lists and a zone fragment in an empty directory."""
    if not output.is_dir() or output.is_symlink() or any(output.iterdir()):
        raise ValueError("Sound output must be an empty directory")
    with TemporaryDirectory(dir=output) as tmp:
        root = Path(tmp)
        entries, refs = stage(manifest, root)
        write_csv(root / "zone.csv", entries, sorted(refs))
        for path in list(root.iterdir()):
            path.rename(output / path.name)
    samples = sum(kind == "loaded_sound" for kind, _ in entries)
    return {"samples": samples, "aliases": len(entries) - samples, "zone": "zone.csv"}
