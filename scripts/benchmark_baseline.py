"""Baseline benchmark harness for the headless-measurable parts of the viewer
pipeline: structure snapshot (T2), geometry extraction/streaming (T3/T6 proxy),
and warm cache reopen. GUI-side metrics (T1/T4, FPS, draw calls) are measured
separately inside the running viewer.

Each stage must run in a FRESH process: back-to-back extraction runs in one
process are non-representative (docs/DECISIONS.md #16, thermal throttling).
The `all` orchestrator therefore spawns one subprocess per stage and only
aggregates results.

Cold runs are guaranteed by benchmarking a copy of the source IFC (new path +
mtime -> new cache identity), so the user's real caches are never touched or
invalidated. Bench copies and their derived caches are deleted afterwards
unless --keep is passed.

Usage:
    python scripts/benchmark_baseline.py all SOURCE.ifc [SOURCE2.ifc ...] \
        [--out-dir reports/benchmarks] [--keep] [--label NAME]
    python scripts/benchmark_baseline.py probe|structure|geometry SOURCE.ifc
"""

from __future__ import annotations

import argparse
import ctypes
import hashlib
import json
import os
import platform
import shutil
import subprocess
import sys
import time
from datetime import UTC, datetime
from pathlib import Path

# Source models carry Cyrillic names; a cp1252 console would crash every print.
for _stream in (sys.stdout, sys.stderr):
    if _stream.encoding and _stream.encoding.lower() not in ("utf-8", "utf8"):
        _stream.reconfigure(encoding="utf-8", errors="replace")

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))


def _memory_mb() -> dict[str, float | None]:
    """Current and peak working set of this process in MB (Windows)."""
    if sys.platform != "win32":
        return {"rss_mb": None, "peak_rss_mb": None}
    from ctypes import wintypes

    class PMC(ctypes.Structure):
        _fields_ = [
            ("cb", wintypes.DWORD),
            ("PageFaultCount", wintypes.DWORD),
            ("PeakWorkingSetSize", ctypes.c_size_t),
            ("WorkingSetSize", ctypes.c_size_t),
            ("QuotaPeakPagedPoolUsage", ctypes.c_size_t),
            ("QuotaPagedPoolUsage", ctypes.c_size_t),
            ("QuotaPeakNonPagedPoolUsage", ctypes.c_size_t),
            ("QuotaNonPagedPoolUsage", ctypes.c_size_t),
            ("PagefileUsage", ctypes.c_size_t),
            ("PeakPagefileUsage", ctypes.c_size_t),
        ]

    counters = PMC()
    counters.cb = ctypes.sizeof(counters)
    try:
        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        fn = kernel32.K32GetProcessMemoryInfo
        fn.argtypes = [wintypes.HANDLE, ctypes.POINTER(PMC), wintypes.DWORD]
        fn.restype = wintypes.BOOL
        get_current = kernel32.GetCurrentProcess
        get_current.restype = wintypes.HANDLE
        if not fn(get_current(), ctypes.byref(counters), counters.cb):
            return {"rss_mb": None, "peak_rss_mb": None}
    except Exception:
        return {"rss_mb": None, "peak_rss_mb": None}
    return {
        "rss_mb": counters.WorkingSetSize / 1_048_576.0,
        "peak_rss_mb": counters.PeakWorkingSetSize / 1_048_576.0,
    }


def _geometry_chunk_dir(source: Path) -> Path:
    digest = hashlib.sha1(str(source.resolve()).encode("utf-8")).hexdigest()[:16]
    return ROOT / ".cache" / "native_viewer_geometry" / digest


def cmd_probe(source: Path) -> dict:
    """File-level facts: size, schema, STEP entity count (one buffered scan)."""
    stat = source.stat()
    schema = ""
    with source.open("rb") as fh:
        head = fh.read(8192)
        marker = b"FILE_SCHEMA"
        pos = head.find(marker)
        if pos != -1:
            quote_start = head.find(b"'", pos)
            quote_end = head.find(b"'", quote_start + 1)
            if quote_start != -1 and quote_end != -1:
                schema = head[quote_start + 1 : quote_end].decode("ascii", "replace")
        fh.seek(0)
        entity_count = 0
        prev_tail = b""
        started = time.perf_counter()
        while True:
            block = fh.read(16 * 1024 * 1024)
            if not block:
                break
            buf = prev_tail + block
            entity_count += buf.count(b"\n#")
            prev_tail = buf[-1:]
        scan_s = time.perf_counter() - started
    return {
        "stage": "probe",
        "source": str(source),
        "file_size_mb": stat.st_size / 1_048_576.0,
        "ifc_schema": schema,
        "step_entity_count": entity_count,
        "scan_s": scan_s,
    }


def cmd_structure(source: Path) -> dict:
    """Structure snapshot timing - the exact code path SnapshotWorker runs."""
    from ifc_backend import build_snapshot, load_cached_snapshot, snapshot_cache_path

    cache_dir = ROOT / ".cache" / "ifc"
    cache_dir.mkdir(parents=True, exist_ok=True)
    t0 = time.perf_counter()
    cached = load_cached_snapshot(source, cache_dir)
    cache_hit = cached is not None
    build_s = write_s = 0.0
    if cached is not None:
        snapshot_file, snapshot = cached
        load_s = time.perf_counter() - t0
    else:
        load_s = time.perf_counter() - t0
        t1 = time.perf_counter()
        snapshot = build_snapshot(source)
        build_s = time.perf_counter() - t1
        snapshot_file = snapshot_cache_path(source, cache_dir)
        t2 = time.perf_counter()
        snapshot_file.write_text(json.dumps(snapshot, ensure_ascii=False), encoding="utf-8")
        write_s = time.perf_counter() - t2
    total_s = time.perf_counter() - t0
    return {
        "stage": "structure",
        "source": str(source),
        "cache_hit": cache_hit,
        "load_cached_s": load_s,
        "build_s": build_s,
        "write_s": write_s,
        "total_s": total_s,
        "snapshot_bytes": snapshot_file.stat().st_size,
        "element_count": snapshot.get("element_count"),
        "entity_count": snapshot.get("entity_count"),
        **_memory_mb(),
    }


def cmd_geometry(source: Path) -> dict:
    """Geometry extraction + chunk serialization (cold), or cached chunk
    deserialization (warm) - mirrors StreamingGeometryWorker.run() without Qt."""
    from native_geometry_stream import (
        deserialize_chunk,
        serialize_chunk,
        stream_geometry,
    )
    from native_viewer_app import (
        _load_geometry_cache_manifest,
        _write_geometry_cache_manifest,
    )

    chunk_dir = _geometry_chunk_dir(source)
    chunk_dir.mkdir(parents=True, exist_ok=True)
    t0 = time.perf_counter()
    manifest = _load_geometry_cache_manifest(source, chunk_dir)

    if manifest is not None:
        read_s = deser_s = 0.0
        vertices = triangles = 0
        chunk_count = 0
        for record in manifest["chunks"]:
            path = chunk_dir / str(record["file"])
            t1 = time.perf_counter()
            data = path.read_bytes()
            read_s += time.perf_counter() - t1
            t2 = time.perf_counter()
            chunk = deserialize_chunk(data)
            deser_s += time.perf_counter() - t2
            chunk_count += 1
            for group in chunk.groups.values():
                vertices += len(group.verts) // 3
                triangles += len(group.indices) // 3
        return {
            "stage": "geometry",
            "mode": "warm",
            "source": str(source),
            "total_s": time.perf_counter() - t0,
            "chunk_read_s": read_s,
            "chunk_deserialize_s": deser_s,
            "chunk_count": chunk_count,
            "vertices": vertices,
            "triangles": triangles,
            **_memory_mb(),
        }

    for existing in chunk_dir.glob("chunk_*.bin"):
        existing.unlink(missing_ok=True)

    timeline: list[dict] = []
    chunk_records: list[dict] = []
    serialize_s = 0.0
    vertices = triangles = 0
    first_chunk_s: float | None = None
    chunk_index = 0

    def on_chunk(chunk) -> None:
        nonlocal serialize_s, vertices, triangles, first_chunk_s, chunk_index
        if first_chunk_s is None:
            first_chunk_s = time.perf_counter() - t0
        t1 = time.perf_counter()
        payload = serialize_chunk(chunk)
        (chunk_dir / f"chunk_{chunk_index:05d}.bin").write_bytes(payload)
        serialize_s += time.perf_counter() - t1
        for group in chunk.groups.values():
            vertices += len(group.verts) // 3
            triangles += len(group.indices) // 3
        chunk_records.append(
            {
                "file": f"chunk_{chunk_index:05d}.bin",
                "groupTypes": list(chunk.groups.keys()),
                "elementsInChunk": chunk.elements_in_chunk,
                "elementsProcessedTotal": chunk.elements_processed_total,
                "isFinal": chunk.is_final,
                "chunkIndex": chunk_index,
            }
        )
        timeline.append(
            {
                "chunk": chunk_index,
                "t_s": time.perf_counter() - t0,
                "elements_total": chunk.elements_processed_total,
                "bytes": len(payload),
            }
        )
        chunk_index += 1

    total_elements = stream_geometry(source, on_chunk=on_chunk)
    stream_s = time.perf_counter() - t0
    if chunk_records:
        _write_geometry_cache_manifest(source, chunk_dir, chunk_records)
    cache_bytes = sum(f.stat().st_size for f in chunk_dir.glob("chunk_*.bin"))
    return {
        "stage": "geometry",
        "mode": "cold",
        "source": str(source),
        "total_s": time.perf_counter() - t0,
        "stream_s": stream_s,
        "first_chunk_s": first_chunk_s,
        "serialize_s": serialize_s,
        "elements": total_elements,
        "chunk_count": chunk_index,
        "vertices": vertices,
        "triangles": triangles,
        "cache_bytes": cache_bytes,
        "timeline": timeline,
        **_memory_mb(),
    }


def _run_stage(stage: str, source: Path, timeout_s: int = 1800) -> dict:
    """Run one stage in a fresh interpreter and return its parsed JSON."""
    proc = subprocess.run(
        [sys.executable, str(Path(__file__).resolve()), stage, str(source)],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=timeout_s,
        cwd=str(ROOT),
        env={**os.environ, "PYTHONIOENCODING": "utf-8"},
    )
    if proc.returncode != 0:
        return {"stage": stage, "error": (proc.stderr or proc.stdout)[-2000:]}
    try:
        return json.loads(proc.stdout)
    except json.JSONDecodeError:
        return {"stage": stage, "error": f"non-JSON output: {proc.stdout[-500:]}"}


def _bench_copy_cache_paths(copy: Path) -> list[Path]:
    from ifc_backend import snapshot_cache_path

    return [
        snapshot_cache_path(copy, ROOT / ".cache" / "ifc"),
        _geometry_chunk_dir(copy),
    ]


def cmd_all(sources: list[Path], out_dir: Path, keep: bool, label: str) -> dict:
    out_dir.mkdir(parents=True, exist_ok=True)
    bench_dir = ROOT / ".tmp" / "bench"
    bench_dir.mkdir(parents=True, exist_ok=True)

    git_rev = ""
    try:
        git_rev = subprocess.run(
            ["git", "rev-parse", "--short", "HEAD"], capture_output=True, text=True, cwd=str(ROOT)
        ).stdout.strip()
    except Exception:
        pass

    report: dict = {
        "label": label,
        "timestamp": datetime.now(UTC).isoformat(),
        "git_rev": git_rev,
        "python": sys.version.split()[0],
        "platform": platform.platform(),
        "machine": platform.machine(),
        "cpu_count": __import__("os").cpu_count(),
        "models": [],
    }
    try:
        import ifcopenshell

        report["ifcopenshell"] = ifcopenshell.version
    except Exception:
        report["ifcopenshell"] = "unavailable"

    for source in sources:
        copy = bench_dir / source.name
        print(f"[bench] copying {source.name} ...", flush=True)
        shutil.copy2(source, copy)
        # copy2 preserves mtime; ensure a distinct cache identity via path alone
        model: dict = {"source": str(source), "bench_copy": str(copy)}
        for stage_name, stage in (
            ("probe", "probe"),
            ("structure_cold", "structure"),
            ("structure_warm", "structure"),
            ("geometry_cold", "geometry"),
            ("geometry_warm", "geometry"),
        ):
            print(f"[bench] {source.name}: {stage_name} ...", flush=True)
            started = time.perf_counter()
            model[stage_name] = _run_stage(stage, copy)
            model[stage_name]["wall_s_incl_startup"] = time.perf_counter() - started
        report["models"].append(model)
        if not keep:
            for path in _bench_copy_cache_paths(copy):
                if path.is_dir():
                    shutil.rmtree(path, ignore_errors=True)
                else:
                    path.unlink(missing_ok=True)
            copy.unlink(missing_ok=True)

    stamp = datetime.now(UTC).strftime("%Y%m%d_%H%M%S")
    json_path = out_dir / f"baseline_{label}_{stamp}.json"
    json_path.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    md_path = out_dir / f"baseline_{label}_{stamp}.md"
    md_path.write_text(_markdown_summary(report), encoding="utf-8")
    print(f"[bench] report: {json_path}")
    print(f"[bench] report: {md_path}")
    return report


def _fmt(value, digits: int = 1) -> str:
    if value is None:
        return "-"
    return f"{value:.{digits}f}"


def _markdown_summary(report: dict) -> str:
    lines = [
        f"# Baseline benchmark — {report['label']}",
        "",
        f"Дата: {report['timestamp']} | git: {report['git_rev']} | Python {report['python']} | "
        f"ifcopenshell {report['ifcopenshell']} | {report['platform']} | CPU x{report['cpu_count']}",
        "",
        "| Модель | Размер, МБ | Схема | STEP entities | Структура cold, с | Структура warm, с | "
        "Геометрия cold, с | Первый chunk, с | Геометрия warm, с | Вершины | Треугольники | "
        "Кэш геом., МБ | Peak RSS geom, МБ |",
        "| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |",
    ]
    for model in report["models"]:
        probe = model.get("probe", {})
        s_cold = model.get("structure_cold", {})
        s_warm = model.get("structure_warm", {})
        g_cold = model.get("geometry_cold", {})
        g_warm = model.get("geometry_warm", {})
        lines.append(
            "| {name} | {size} | {schema} | {entities} | {sc} | {sw} | {gc} | {fc} | {gw} | "
            "{verts} | {tris} | {cache} | {rss} |".format(
                name=Path(model["source"]).name,
                size=_fmt(probe.get("file_size_mb")),
                schema=probe.get("ifc_schema", "-"),
                entities=probe.get("step_entity_count", "-"),
                sc=_fmt(s_cold.get("total_s"), 1),
                sw=_fmt(s_warm.get("total_s"), 2),
                gc=_fmt(g_cold.get("total_s"), 1),
                fc=_fmt(g_cold.get("first_chunk_s"), 1),
                gw=_fmt(g_warm.get("total_s"), 2),
                verts=g_cold.get("vertices", "-"),
                tris=g_cold.get("triangles", "-"),
                cache=_fmt((g_cold.get("cache_bytes") or 0) / 1_048_576.0),
                rss=_fmt(g_cold.get("peak_rss_mb")),
            )
        )
    lines += [
        "",
        "Примечания: каждая стадия — свежий процесс (DECISIONS #16); cold гарантирован бенч-копией "
        "исходника (новый путь -> новая cache identity); warm — повторный прогон по manifest-кэшу. "
        "GUI-метрики (T1/T4, FPS, draw calls) измеряются отдельно в живом viewer.",
    ]
    return "\n".join(lines)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="cmd", required=True)
    for name in ("probe", "structure", "geometry"):
        stage = sub.add_parser(name)
        stage.add_argument("source", type=Path)
    all_cmd = sub.add_parser("all")
    all_cmd.add_argument("sources", type=Path, nargs="+")
    all_cmd.add_argument("--out-dir", type=Path, default=ROOT / "reports" / "benchmarks")
    all_cmd.add_argument("--keep", action="store_true")
    all_cmd.add_argument("--label", default="local")
    args = parser.parse_args()

    if args.cmd == "probe":
        print(json.dumps(cmd_probe(args.source.resolve()), ensure_ascii=False))
    elif args.cmd == "structure":
        print(json.dumps(cmd_structure(args.source.resolve()), ensure_ascii=False))
    elif args.cmd == "geometry":
        print(json.dumps(cmd_geometry(args.source.resolve()), ensure_ascii=False))
    elif args.cmd == "all":
        cmd_all([s.resolve() for s in args.sources], args.out_dir.resolve(), args.keep, args.label)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
