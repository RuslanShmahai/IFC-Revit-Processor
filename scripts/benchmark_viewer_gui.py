"""GUI benchmark driver for the native viewer: launches native_viewer_app.py
with IFC_VIEWER_BENCH_LOG set, waits for the in-app probes to finish (the
viewer auto-quits after emitting probes_complete), and turns the JSONL event
log into T1..T8 milestones, FPS and draw-call numbers.

Cold runs are guaranteed the same way benchmark_baseline.py does it: the
model is copied first (new path -> new cache identity), so the user's real
caches are never touched. The second run on the same copy is the warm run.

Usage:
    python scripts/benchmark_viewer_gui.py SOURCE.ifc [SOURCE2.ifc ...] \
        [--out-dir reports/benchmarks] [--label NAME] [--keep]
"""

from __future__ import annotations

import argparse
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

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

for _stream in (sys.stdout, sys.stderr):
    if _stream.encoding and _stream.encoding.lower() not in ("utf-8", "utf8"):
        _stream.reconfigure(encoding="utf-8", errors="replace")


def _geometry_chunk_dir(source: Path) -> Path:
    digest = hashlib.sha1(str(source.resolve()).encode("utf-8")).hexdigest()[:16]
    return ROOT / ".cache" / "native_viewer_geometry" / digest


def _run_viewer(source: Path, log_path: Path, timeout_s: int) -> dict:
    log_path.unlink(missing_ok=True)
    started = time.perf_counter()
    try:
        proc = subprocess.run(
            [sys.executable, str(ROOT / "native_viewer_app.py"), "--path", str(source)],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=timeout_s,
            cwd=str(ROOT),
            env={**os.environ, "IFC_VIEWER_BENCH_LOG": str(log_path), "PYTHONIOENCODING": "utf-8"},
        )
        exit_info = {"exit_code": proc.returncode, "timed_out": False}
    except subprocess.TimeoutExpired:
        exit_info = {"exit_code": None, "timed_out": True}
    wall_s = time.perf_counter() - started

    events: list[dict] = []
    if log_path.is_file():
        for line in log_path.read_text(encoding="utf-8").splitlines():
            try:
                events.append(json.loads(line))
            except json.JSONDecodeError:
                continue
    return {"wall_s": wall_s, **exit_info, "events": events}


def _summarize(run: dict) -> dict:
    events = run["events"]

    def first(name: str) -> dict | None:
        return next((e for e in events if e.get("event") == name), None)

    def t(name: str) -> float | None:
        e = first(name)
        return round(e["t_s"], 2) if e else None

    chunk_events = [e for e in events if e.get("event") == "js_chunk_rendered"]
    rss = [e.get("rss_mb") for e in events if e.get("event") == "rss_sample" and e.get("rss_mb")]
    orbit = first("js_orbit_fps")
    zoom = first("js_zoom_fps")
    info = first("js_renderer_info")
    final = first("js_final_rendered")
    structure = first("structure_ready")
    geom_final = first("final_chunk_emitted")
    return {
        "wall_s": round(run["wall_s"], 1),
        "exit_code": run["exit_code"],
        "timed_out": run["timed_out"],
        "T1_window_shown_s": t("window_shown"),
        "T2_structure_ready_s": t("structure_ready"),
        "structure_cache_hit": structure.get("cache_hit") if structure else None,
        "T7_tree_ready_s": t("tree_ready"),
        "T3_first_chunk_rendered_s": t("js_first_chunk_rendered"),
        "T6_final_rendered_s": t("js_final_rendered"),
        "geometry_cache_hit": geom_final.get("cache_hit") if geom_final else None,
        "elements": geom_final.get("elements") if geom_final else None,
        "chunk_count": len(chunk_events),
        "js_fetch_ms_total": round(sum(e.get("fetchMs", 0) for e in chunk_events), 1),
        "js_parse_ms_total": round(sum(e.get("parseMs", 0) for e in chunk_events), 1),
        "js_merge_render_ms_total": round(sum(e.get("mergeRenderMs", 0) for e in chunk_events), 1),
        "draw_calls": (info or final or {}).get("drawCalls"),
        "triangles_rendered": (info or final or {}).get("triangles"),
        "pixel_ratio": (info or {}).get("pixelRatio"),
        "orbit_fps": round(orbit["fps"], 1) if orbit and orbit.get("fps") else None,
        "zoom_fps": round(zoom["fps"], 1) if zoom and zoom.get("fps") else None,
        "peak_rss_mb": round(max(rss), 1) if rss else None,
        "final_rss_mb": round(rss[-1], 1) if rss else None,
    }


def _markdown(report: dict) -> str:
    lines = [
        f"# Native viewer GUI benchmark — {report['label']}",
        "",
        f"Дата: {report['timestamp']} | git: {report['git_rev']} | {report['platform']} | "
        f"CPU x{report['cpu_count']}",
        "",
        "| Модель | Режим | T1 окно, с | T2 структура, с | T7 дерево, с | T3 первый chunk, с | "
        "T6 модель целиком, с | Orbit FPS | Zoom FPS | Draw calls | Треуг. в кадре | Peak RSS, МБ |",
        "| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |",
    ]
    for model in report["models"]:
        for mode in ("cold", "warm"):
            s = model.get(mode)
            if not s:
                continue
            lines.append(
                "| {name} | {mode} | {t1} | {t2} | {t7} | {t3} | {t6} | {ofps} | {zfps} | {dc} | {tri} | {rss} |".format(
                    name=Path(model["source"]).name,
                    mode=mode,
                    t1=s["T1_window_shown_s"],
                    t2=s["T2_structure_ready_s"],
                    t7=s["T7_tree_ready_s"],
                    t3=s["T3_first_chunk_rendered_s"],
                    t6=s["T6_final_rendered_s"],
                    ofps=s["orbit_fps"],
                    zfps=s["zoom_fps"],
                    dc=s["draw_calls"],
                    tri=s["triangles_rendered"],
                    rss=s["peak_rss_mb"],
                )
            )
    lines += [
        "",
        "T-метки — секунды от старта viewer-процесса. Orbit/Zoom FPS — синтетические пробы с "
        "полным render() на каждый кадр (idle-рендер по дизайну on-demand и в покое равен нулю). "
        "Cold — бенч-копия исходника (кэши пользователя не тронуты), warm — второй запуск той же копии.",
    ]
    return "\n".join(lines)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("sources", type=Path, nargs="+")
    parser.add_argument("--out-dir", type=Path, default=ROOT / "reports" / "benchmarks")
    parser.add_argument("--label", default="gui")
    parser.add_argument("--keep", action="store_true")
    parser.add_argument("--cold-timeout", type=int, default=600)
    parser.add_argument("--warm-timeout", type=int, default=240)
    args = parser.parse_args()

    from ifc_backend import snapshot_cache_path

    bench_dir = ROOT / ".tmp" / "bench"
    bench_dir.mkdir(parents=True, exist_ok=True)
    args.out_dir.mkdir(parents=True, exist_ok=True)

    git_rev = ""
    try:
        git_rev = subprocess.run(
            ["git", "rev-parse", "--short", "HEAD"], capture_output=True, text=True, cwd=str(ROOT)
        ).stdout.strip()
    except Exception:
        pass

    report: dict = {
        "label": args.label,
        "timestamp": datetime.now(UTC).isoformat(),
        "git_rev": git_rev,
        "platform": platform.platform(),
        "cpu_count": os.cpu_count(),
        "models": [],
    }

    for source in args.sources:
        source = source.resolve()
        copy = bench_dir / source.name
        print(f"[gui-bench] copying {source.name} ...", flush=True)
        shutil.copy2(source, copy)
        model: dict = {"source": str(source)}
        for mode, timeout_s in (("cold", args.cold_timeout), ("warm", args.warm_timeout)):
            print(f"[gui-bench] {source.name}: {mode} run ...", flush=True)
            log_path = bench_dir / f"{copy.stem}_{mode}.bench.jsonl"
            run = _run_viewer(copy, log_path, timeout_s)
            model[mode] = _summarize(run)
            model[mode]["log"] = str(log_path)
            print(f"[gui-bench]   -> {json.dumps(model[mode], ensure_ascii=False)}", flush=True)
        report["models"].append(model)
        if not args.keep:
            snapshot_cache_path(copy, ROOT / ".cache" / "ifc").unlink(missing_ok=True)
            shutil.rmtree(_geometry_chunk_dir(copy), ignore_errors=True)
            copy.unlink(missing_ok=True)

    stamp = datetime.now(UTC).strftime("%Y%m%d_%H%M%S")
    json_path = args.out_dir / f"gui_{args.label}_{stamp}.json"
    json_path.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    md_path = args.out_dir / f"gui_{args.label}_{stamp}.md"
    md_path.write_text(_markdown(report), encoding="utf-8")
    print(f"[gui-bench] report: {json_path}")
    print(f"[gui-bench] report: {md_path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
