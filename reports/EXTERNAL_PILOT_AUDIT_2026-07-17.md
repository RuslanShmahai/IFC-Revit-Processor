# External Pilot Audit — Итерация 1, этап «Аудит и baseline» (2026-07-17)

Статус: аудит документации и фактического состояния завершён. Baseline-бенчмарк T1–T8 — следующий шаг.
Метод: 12 параллельных аудит-агентов (документация + проверки) + ручная верификация кода по рабочей копии.
Рабочая копия: HEAD `efd9492` + большой незакоммиченный change set (~4 700 вставок, 37 файлов; 7 legacy-скриптов удалены из индекса — шаги инлайнены в `process_ifc.py`).

---

## 1. Фактическое состояние (проверено, не по документации)

| Проверка | Результат |
| --- | --- |
| pytest (полный) | **95 passed / 0 failed / 0 skipped**, 1.76 с |
| tests/test_imports.py + smoke import 12 модулей | pass |
| Ruff (`ruff check .`) | **10 ошибок**, все автофиксируемые (6×I001, 2×W291, UP017, UP037) — нарушает DECISIONS #19 «ruff = 0, блокирует CI» |
| mypy (по pyproject) | **267 ошибок в 26 файлах** — расходится с задокументированным baseline 169 (DECISIONS #19); mypy информационный, но дельту +98 надо объяснить (вероятно, незакоммиченная работа) |
| Portable-сборка | **FAIL** — см. §2 |
| Зависимости | Python 3.12.13, ifcopenshell 0.8.5, PySide6 6.11.1, openpyxl 3.1.5. NumPy используется в geometry path, но НЕ объявлен в project.dependencies (риск packaging, задача E0-02 assessment'а) |
| graphify CLI | недоступен; использован GRAPH_REPORT.md (актуален на HEAD, но semantic_hash пуст у ~15 изменённых файлов — граф частично устарел) |

## 2. P0 release-blockers (подтверждены)

1. **Клиентские данные в portable-сборке — намеренно копируются скриптом.**
   `build_portable.ps1:46` — `foreach ($item in @('assets','scripts','source','output'))` копирует `source/` и `output/` целиком.
   Содержимое: исходные IFC «Кіпр» (370.3 + 169.4 МБ), обработанные IFC (~1.77 ГБ), XLSX с параметрами (~27 МБ), отчёты пайплайна.
   Плюс: `.cache/` (689 МБ производных клиентских данных — снапшот структуры 63.9 МБ + geometry chunks 625 МБ) создан запуском приложения ИЗ дистрибутивной папки после сборки; `NVIDIA Corporation/umdlogs/` — артефакт того же запуска.
   Итого 3.0 ГБ из 3.56 ГБ сборки (~84 %) — клиентские данные.
2. **У EXE нет версии** — VersionInfo пустой (0.0.0.0), `--version-file` не передаётся.
3. **CLAUDE.md и вся docs/ (DECISIONS, TASKS, audit/) копируются в пользовательский дистрибутив** — внутренняя инженерная информация уходит клиенту.
4. **Destructive cleanup непрозрачен** (P0 №1 из MVP Status): `hide_trimble_extra_groups()` (process_ifc.py) безусловно удаляет ВСЕ IFCRELDEFINESBYTYPE / IFCRELASSOCIATESMATERIAL / IFCPRESENTATIONLAYERASSIGNMENT; пользователь не видит, что удалено, и не может пропустить только этот шаг. ВАЖНО: проверить актуальность по незакоммиченному коду — process_ifc.py сильно изменён (+544).
5. **Real-model чек-лист не завершён**: TESTING_CHECKLIST.md — отмечен 1 пункт из ~130; IFC4 viewer+Excel не подтверждены на одном большом файле одним документированным прогоном; реального IFC2x3-файла нет вообще.
6. **Classifications (Uniclass/Omniclass) не реализованы** — входят во frozen MVP (условие пилота №12).
7. **Excel-импорт: типизированные значения** — аудиты фиксировали запись IFCTEXT поверх typed wrappers; EXCEL_CONTRACT (статус 2026-07-12) утверждает, что typed boolean/numeric УЖЕ сохраняются и тесты есть (95 тестов включают typed round-trip). Требуется верификация на реальном файле (критерий релиза №4).
8. **Нет demo IFC, Quick Start, Known Limitations, Release Notes, формы обратной связи** (условие пилота №10). Сборка ни разу не запускалась на чистой Windows.

## 3. Расхождения «документация vs код» (doc drift)

- `IFC_VIEWER_TRIMBLE_CONNECT_ASSESSMENT.md` (13.07): «geometry chunks регенерируются при каждом открытии» — **устарело**. В рабочей копии есть persistent geometry cache: манифест v1 (source path/size/mtime_ns + schema + geometry_library + chunk_format_version), повреждённый/несовместимый манифест отбрасывается, запись атомарная (tmp→replace), отмена поддержана, warm reopen эмитит cached chunks без экстракции (`native_viewer_app.py:349-505`, тесты test_native_geometry_cache.py).
- Число тестов: MVP Status «63», assessment «71», фактически **95** — незакоммиченная работа добавила ~24 теста (roundtrip, cache, golden pipeline, loading UI).
- mypy baseline 169 (DECISIONS #19) vs фактические 267.
- DOC_DRIFT_AUDIT сам предупреждает: аудиты фиксируют расследования, НЕ статус исправлений; часть находок уже закрыта follow-up'ом 2026-07-12.

## 4. Что уже есть для бенчмарка (инструментация в коде)

- Snapshot структуры: `elapsed_ms` + `cache_hit` (native_viewer_app.py:239-252).
- Геометрия: `_geometry_load_started_at`, first-chunk ms, total ms (:724, :855-864).
- IPC: `[trace] {command}#{id} {status} in {ms}` per-request (viewer_ipc.py:138-204, тест latency-trace есть).
- JS: selection overlay rebuild/clear timing (`selectionTraceEnabled`), on-demand render (`needsRender` + gesture-settle circuit breaker 2000 мс), фикс. pixelRatio.
- Память: `_current_process_memory_mb()`, размер кэша `_path_total_size_bytes()`.
- Батчинг UI-эвентов дерева: 6 шт/8 мс (:1522-1530).

**Отсутствует**: единый machine-readable отчёт T0–T8; RAM-трекинг во времени (оба процесса); FPS-метрика; draw calls (`renderer.info`); тайминги chunk fetch/parse/GPU-upload на JS-стороне; время повторного открытия из кэша как метрика.

## 5. Baseline производительности (задокументированный, требует перепроверки)

Валидационная модель: `source/Кіпр_1_Р_АР_High.ifc` — 370.3 МБ, IFC4, 3 569 695 STEP-сущностей, 27 927 IfcProduct, 24 292 элемента с геометрией, ~24 550 узлов дерева.

- `ifcopenshell.open()`: ~27.3 с.
- Экстракция, kernel hybrid-cgal-simple-opencascade, 16 потоков: ~25.4 с (~956 эл/с), 3.95 M вершин / 7.74 M треугольников. Дефолтный opencascade: 600.5 с (23.6× медленнее).
- `cache-shapes=True` + `num_threads>1` — подтверждённый segfault (не сочетать).
- Back-to-back прогоны нерепрезентативны (thermal throttling: 24.5→87.6→131.5 с) — бенчмарк только со свежего процесса.
- 49 чанков (эмит каждые 4 000 элементов), бинарный transfer по localhost HTTP.
- Legacy That Open viewer модель НЕ открывает (WASM abort) — нативный viewer единственный путь для больших моделей.
- Trimble Connect открывает ту же модель ~3 мин (ориентир).
- Второй production-файл: IFC4 177 МБ — прошёл 14-шаговый пайплайн без ошибок.

## 6. Кандидаты в bottleneck (из аудитов; подтверждать замерами)

Порядок по ожидаемому влиянию на воспринимаемую скорость:

1. **Два полных чтения IFC**: IfcProcessor (структура) + ifcopenshell (геометрия) — холодное открытие платит дважды.
2. **Монолитный eager property snapshot** (ifc_backend.py): все Psets в один JSON (63.9 МБ на реальной модели); полный текст + декодированные объекты в памяти одновременно.
3. **JS chunk append**: копирование typed arrays O(n×chunks), пик памяти ×2-3; финальный `computeVertexNormals()` по всей модели — пауза у 100 %.
4. **Полное невиртуализированное QTreeWidget** (~24.5 K узлов создаются сразу); checkbox-каскад O(дерева) на каждый toggle (processEvents лечит watchdog, не объём работы).
5. **Raycast без BVH** — перебор треугольников всех type-мешей на каждый клик.
6. **Нет приоритизации визуально значимых классов** — порядок стриминга по типам, slabs/walls не первые.
7. **Selection/visibility payload** — полные списки ID в JSON через IPC.
8. **float32 world coords без origin rebasing** — jitter на georeferenced моделях.
9. **Кэши без eviction** (.cache/ifc и .cache/native_viewer_geometry — уже 1.28 ГБ локально).
10. Возможная фрагментация draw calls при массовом несмежном выделении/скрытии (открытый риск DECISIONS #18).

## 7. Следующий шаг (Итерация 1, этап 2)

1. Бенчмарк-харнесс: `scripts/benchmark_viewer.py` — метки T0–T8, RSS обоих процессов (OS-level, всё дерево), FPS/draw calls через `renderer.info` + JS-хук, cold/warm прогоны, вывод JSON + Markdown в `reports/benchmarks/`.
2. Прогоны: Кіпр_1_Р_АР_High.ifc (370 МБ) и Кіпр 1_КР_Р_150726.ifc (180 МБ), cold + warm, свежий процесс на прогон.
3. Bottleneck report по фактическим цифрам → приоритизация Итераций 3–6.

Правила бенчмарка: свежий процесс, без back-to-back (DECISIONS #16); RSS, не tracemalloc; фиксировать hardware/versions; cold/warm раздельно.
