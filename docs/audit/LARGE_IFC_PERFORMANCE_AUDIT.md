# Large IFC Performance Audit

## Status

This is a static performance audit, not a benchmark result. Code shape identifies measurement targets, but no duration or memory claim is considered confirmed until measured on representative 100k, 500k and 1M-element models.

## Benchmark plan

Record model size, STEP entity count, product count, properties per product and geometry triangles. Measure wall time and peak RSS independently for parsing, snapshot, tree build, Excel export/import, first geometry, complete geometry, selection and visibility.

## Proposed budgets

| Operation | 100k | 500k | 1M |
|---|---:|---:|---:|
| First UI feedback | <1 s | <1 s | <1 s |
| Metadata parse | <10 s | <45 s | <90 s |
| First geometry visible | <5 s | <10 s | <15 s |
| Selection update | <100 ms | <150 ms | <250 ms |
| Visibility action | <250 ms | <500 ms | <1 s |
| Cancellation response | <500 ms | <500 ms | <1 s |

Geometry memory must be budgeted by triangle/vertex count, not element count.

## Confirmed work amplification

| Area | Evidence | Complexity/risk |
|---|---|---|
| Duplicate metadata representations | `IfcProcessor`, snapshot JSON, `IfcStructureIndex`, independent exporter parser | Mostly O(n), but high repeated I/O and peak memory |
| Checkbox collection | `native_viewer_app.py:763-780` scans the full tree after a toggle | O(tree nodes) per change |
| Large selection/visibility payloads | `native_viewer_app.py:299-308` serializes complete ID lists to JSON | O(selected IDs) copies and parsing |
| Geometry chunk serialization | `native_geometry_stream.py:205-218`, `:313-335` | Conversion and byte-join create temporary buffers |
| Snapshot JSON load | `native_viewer_app.py:917-925` | Full JSON text plus decoded Python objects coexist temporarily |

`QApplication.processEvents()` reduces UI watchdog failures during tree scans but does not reduce total work.

## Suspected bottlenecks requiring measurement

- Eager `QTreeWidget` population at 500k-1M nodes.
- Export workbook XML held as large Python strings.
- Repeated property scans and global sorting.
- JavaScript material-group updates for very large state sets.
- Snapshot and geometry cache growth.
- Workspace HTTP throughput for geometry chunks.

There is no React layer in this repository; UI performance risks are Qt tree/model and WebEngine/Three.js concerns.

## Optimization order

1. Establish reproducible wall-time and peak-memory benchmarks.
2. Maintain an incremental checked-ID set instead of rescanning the full tree.
3. Replace eager million-node widgets with a lazy/virtualized Qt model.
4. Remove the independent Excel parser and avoid simultaneous duplicate representations.
5. Measure and tune geometry chunk size.
6. Use compact/binary transport for very large ID sets if measurements justify it.
7. Replace JSON snapshots only if they exceed the agreed budget.
8. Add cancellation and bounded cache retention.

## Regression measurements

After every optimization, record output equivalence, wall time, peak RSS, first-visible latency, cancellation latency and selection/visibility latency on all three model sizes.

