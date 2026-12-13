"""Collect S2 definitions in load order and resolve references before writing the zone."""

import csv
from pathlib import Path


def write_csv(path, entries, references):
    with path.open("w", encoding="utf-8", newline="") as stream:
        writer = csv.writer(stream, lineterminator="\n")
        writer.writerows((kind, "", name) for kind, name in references)
        writer.writerows(entries)


class Zone:
    def __init__(self, root: Path, name: str):
        self.assets = root / "zonetool" / name
        self.csv = root / "zone_source" / (name + ".csv")
        self.entries = []
        self.references = set()
        self.remaining = 2 << 30

    def reserve(self, size):
        self.remaining -= size
        if self.remaining < 0:
            raise ValueError("Asset data exceed 2 GiB. Split the project.")

    def write(self, folder, filename, data):
        self.reserve(len(data))
        path = self.assets / folder / filename
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)

    def finish(self):
        defined = {(kind, name.casefold()): name for kind, name in self.entries}
        external = []
        for kind, name in sorted(self.references):
            actual = defined.get((kind, name.casefold()))
            if actual is None:
                external.append([kind, name])
            elif actual != name:
                raise ValueError(f"Reference {name!r} differs in case from {actual!r}")
        if self.entries:
            self.csv.parent.mkdir()
            write_csv(self.csv, self.entries, external)
        return external
