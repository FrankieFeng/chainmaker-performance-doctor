"""Collect byte ranges from live system.log files and scope existing parser input."""
import gzip
import json
import os
import re
import threading
from dataclasses import dataclass

CHAIN = re.compile(r"^[^\t]+\t\[[^\]]+\]\t[^\t]*\s@([^\s\t]+)\t")
TX = re.compile(r"\btx id:([0-9a-fA-F]+)\b")
HEIGHT = re.compile(
    r"FetchTx(?:s|Batches), height:(\d+)|(?:proposer success |(?:verify success |commit block )|put block)\[(\d+)"
    r"|\((\d+)/\d+/(?:PROPOSE|PRECOMMIT)\)|consensus cost:\s*\{\s*\"Height\"\s*:\s*(\d+)"
)
HASH = re.compile(r"(?:verify success \[\d+,\s*|\bhash\s*[:\[])\s*([0-9a-fA-F]{64})\b")


@dataclass
class Segment:
    source: object
    path: str
    offset: int
    anchor: bytes
    compressed: bool
    size: int


class Capture:
    def __init__(self, folders, output):
        self.folders = folders
        self.output = output
        self.segments = {node: {} for node in folders}
        self.errors = []
        self.stop = threading.Event()
        self.thread = threading.Thread(target=self.watch, daemon=True)

    def __enter__(self):
        try:
            self.scan(initial=True)
            unavailable = [node for node, files in self.segments.items() if not files]
            if unavailable:
                raise RuntimeError(f"No system.log files for {', '.join(unavailable)}")
            self.save_manifest("log-start.json")
            self.thread.start()
        except BaseException:
            self.close_files()
            raise
        return self

    def scan(self, initial=False):
        for node, folder in self.folders.items():
            files = self.segments[node]
            # Discover regular archives first. The active symlink may point to one of them.
            candidates = sorted(folder.glob("system.log*"), key=lambda path: (path.is_symlink(), path.name))
            for path in candidates:
                if not path.is_file():
                    continue
                try:
                    before = path.stat()
                    key = (before.st_dev, before.st_ino)
                    if key in files:
                        continue
                    handle = path.open("rb")
                except FileNotFoundError:
                    continue
                stat = os.fstat(handle.fileno())
                key = (stat.st_dev, stat.st_ino)
                if key in files:
                    handle.close()
                    continue
                offset = stat.st_size if initial else 0
                handle.seek(max(0, offset - 256))
                anchor = handle.read(min(256, offset))
                files[key] = Segment(handle, str(path), offset, anchor,
                                     path.suffix == ".gz", stat.st_size)
                handle.seek(0)
            for seg in files.values():
                size = os.fstat(seg.source.fileno()).st_size
                if size < seg.size:
                    error = f"{node}: log shortened during collection: {seg.path}"
                    if error not in self.errors:
                        self.errors.append(error)
                seg.size = size

    def save_manifest(self, name, records=None):
        if records is None:
            records = {node: [{"device": dev, "inode": ino, "source": seg.path,
                               "offset": seg.offset} for (dev, ino), seg in files.items()]
                       for node, files in self.segments.items()}
        (self.output / name).write_text(json.dumps(
            {"nodes": records, "errors": self.errors}, indent=2, ensure_ascii=False),
            encoding="utf-8")

    def watch(self):
        while not self.stop.wait(0.15):
            try:
                self.scan()
            except OSError as exc:
                self.errors.append(str(exc))

    def close_files(self):
        for files in self.segments.values():
            for seg in files.values():
                seg.source.close()

    def __exit__(self, *exception):
        self.stop.set()
        self.thread.join()
        records = {}
        try:
            self.scan()
            for node, files in self.segments.items():
                folder = self.output / "raw-logs" / node
                folder.mkdir(parents=True)
                records[node] = []
                plain_paths = {seg.path for seg in files.values() if not seg.compressed}
                for index, ((dev, ino), seg) in enumerate(files.items()):
                    state = os.fstat(seg.source.fileno())
                    seg.source.seek(seg.offset - len(seg.anchor))
                    changed = seg.source.read(len(seg.anchor)) != seg.anchor or state.st_size < seg.offset
                    if changed:
                        self.errors.append(f"{node}: original log offset invalid after truncation: {seg.path}")
                    start = 0 if changed else seg.offset
                    length = state.st_size - start
                    if not length:
                        continue
                    seg.source.seek(start)
                    name = f"segment-{index:04d}.log" + (".gz" if seg.compressed else "")
                    dest = folder / name
                    with dest.open("wb") as out:
                        remaining = length
                        while remaining:
                            chunk = seg.source.read(min(remaining, 1024 * 1024))
                            if not chunk:
                                self.errors.append(f"{node}: short read while saving {seg.path}")
                                break
                            out.write(chunk)
                            remaining -= len(chunk)
                    records[node].append({"device": dev, "inode": ino, "source": seg.path,
                                          "start": start, "end": state.st_size,
                                          "file": dest.relative_to(self.output).as_posix(),
                                          "partial_first_line": bool(start and not seg.anchor.endswith(b"\n")),
                                          "compressed_alias": seg.compressed and seg.path[:-3] in plain_paths})
        except OSError as exc:
            self.errors.append(str(exc))
        finally:
            self.close_files()
            self.save_manifest("log-capture.json", records)


def correlate(output, chain_id, transactions):
    """Match transaction lines by ID, block lines by confirmed height/hash.

    Keep timestamps of other chain lines to preserve log continuity calculations.
    """
    manifest = json.loads((output / "log-capture.json").read_text(encoding="utf-8"))
    if manifest["errors"]:
        return [], manifest["errors"]
    tx_ids = {r["tx_id"].lower() for r in transactions if r["status"] in ("success", "failed")}
    blocks = {r["block_height"]: r["block_hash"] for r in transactions if r["tx_id"].lower() in tx_ids}
    paths = []
    errors = []
    counts = {}
    evidence = {}
    for node, segments in manifest["nodes"].items():
        dest = output / "scoped-logs" / node / "system.log"
        dest.parent.mkdir(parents=True)
        matched = 0
        evidence[node] = []
        with dest.open("w", encoding="utf-8", newline="") as scoped:
            scoped_line = 0
            for segment in segments:
                if segment.get("compressed_alias"):
                    continue
                src = output / segment["file"]
                opener = gzip.open if src.suffix == ".gz" else open
                try:
                    with opener(src, "rt", encoding="utf-8", errors="replace", newline="") as source:
                        for index, line in enumerate(source, 1):
                            if (index == 1 and segment["partial_first_line"]) or not line.endswith("\n"):
                                continue
                            tag = CHAIN.match(line)
                            if not tag or tag[1] != chain_id:
                                continue
                            message = line.split("\t", 4)[-1]
                            tx = TX.search(message)
                            height = HEIGHT.search(message)
                            h = int(next(v for v in height.groups() if v is not None)) if height else None
                            block_hash = HASH.search(message)
                            if h in blocks and block_hash and block_hash[1].lower() != blocks[h]:
                                errors.append(f"{node}: log hash conflicts with receipt at block {h}")
                            scoped_line += 1
                            scoped_tx = tx is not None and tx[1].lower() in tx_ids
                            scoped_block = tx is None and h in blocks and (
                                not block_hash or block_hash[1].lower() == blocks[h]
                            )
                            if scoped_tx or scoped_block:
                                scoped.write(line)
                                matched += 1
                                evidence[node].append({"scoped_line": scoped_line, "raw": segment["file"],
                                                       "raw_line": index, "height": h,
                                                       "tx_id": tx[1] if tx else None})
                            else:
                                scoped.write(line.split("\t", 1)[0] + "\t[scope] heartbeat\n")
                except (OSError, EOFError) as exc:
                    errors.append(f"{node}: {exc}")
        counts[node] = matched
        if matched:
            paths.append(dest)
    absent = [node for node, count in counts.items() if not count]
    if absent:
        errors.append("缺少匹配日志的节点 " + ", ".join(absent))
    (output / "log-correlation.json").write_text(json.dumps(
        {"chain_id": chain_id, "tx_ids": sorted(tx_ids), "blocks": blocks,
         "matched": counts, "evidence": evidence, "errors": errors}, ensure_ascii=False, indent=2),
        encoding="utf-8")
    return ([] if errors else paths), errors
