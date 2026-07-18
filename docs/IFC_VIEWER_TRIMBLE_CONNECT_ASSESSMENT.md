# IFC Viewer vs Trimble Connect: Technical Assessment

Дата аудита: 13 июля 2026 г.  
Объект аудита: текущая рабочая копия `D:\CODEX-IFC`.  
Метод: статический анализ исходников и конфигурации, проверка публичной документации Trimble, запуск автоматических тестов. Полный suite завершился результатом `71 passed`. Исходный код и зависимости не изменялись.

В этом документе **активный Viewer** означает native viewer-process. Текущий UI жестко возвращает режим `native-viewer` ([process_ifc_qt_app.py:834](../process_ifc_qt_app.py#L834)). Legacy That Open/Fragments runtime остается в репозитории, но не доступен как выбираемый режим и потому не засчитывается как текущая пользовательская функция.

Для Trimble Connect соблюдается следующая граница:

- **Факт**: подтверждено публичной документацией Trimble.
- **Вывод**: следует из наблюдаемого поведения или публичного API.
- **Предположение**: возможный внутренний подход; не утверждение о закрытом коде Trimble.

## 1. Executive Summary

Текущий Viewer находится на уровне **локального BIM validation viewer / технического MVP**. Он уже умеет открыть реальный большой IFC, построить пространственное дерево, прогрессивно показать геометрию, выбрать элементы из 3D и дерева, показать основные свойства, выполнить Hide/Isolate/Show All/Transparent и синхронизировать выбор между host UI и отдельным viewer-process.

Сильная часть реализации - не интерфейс, а уже выполненная инженерная работа: IfcOpenShell тесселирует геометрию в отдельном процессе и фоне, данные передаются бинарными чанками, элементы объединяются в один Three.js mesh на IFC-класс, а selection/visibility не пересоздают vertex/index buffers. Это заметно лучше наивной схемы «один mesh на элемент».

Критические ограничения находятся в данных и масштабировании:

- исходный IFC остается runtime-форматом и повторно читается для структуры и геометрии;
- структура и все найденные Pset-значения материализуются в один JSON и затем в объекты Qt;
- геометрический кеш не переиспользуется: бинарные чанки создаются заново при каждом открытии;
- browser main thread последовательно копирует и сливает растущие typed arrays и в конце считает normals для всей модели;
- нет BVH/spatial index, LOD, demand loading, property database, model-wide data table, поиска, clipping и измерений;
- нет federated models, версий, viewpoints, BCF/issues и совместной работы.

Для больших IFC стек **подходит частично**. В проекте записан успешный реальный прогон модели около 388 MB / 24 292 геометрических элементов и около 25 секунд на свежую тесселяцию, но это не полный воспроизводимый benchmark: отсутствуют замеры end-to-end времени, OS RSS, GPU memory, triangle count и p95 операций. Поэтому текущая архитектура доказана на одном важном кейсе, но не доказана для 500 MB-1 GB и более 1 GB.

Приблизиться к Trimble Connect без полной переработки приложения можно, но не без существенной замены viewer data plane. Следует сохранить Qt shell, IPC/process isolation, IfcOpenShell extraction, Excel roundtrip, selection contracts и часть Three.js сцены. Нужно заменить «IFC как runtime + монолитный JSON + временные чанки» на версионированный кешируемый runtime-пакет геометрии, индекс свойств и spatial/BVH-индексы.

Рекомендуемый вывод: **C. Требуется существенный рефакторинг**, но не полное переписывание продукта.

Следующие три задачи:

1. Создать воспроизводимый performance harness и снять end-to-end/RSS/GPU/triangle/draw-call baselines на матрице реальных IFC.
2. Спроектировать и реализовать persistent runtime package: манифест, spatial chunks, geometry buffers, entity ranges и индекс свойств с content fingerprint.
3. Добавить spatial index/BVH, demand loading и виртуализированную Data Table с двусторонней синхронизацией с 3D.

## 2. Current Viewer Technology Stack

### 2.1 Фактически используемый стек

| Компонент | Используемая технология | Назначение | Версия | Где используется |
| --- | --- | --- | --- | --- |
| Desktop UI | Python + PySide6 / Qt Widgets | Host UI, native viewer window, tree, details, background workers | `>=6.7`; установлена `6.11.1` | [pyproject.toml](../pyproject.toml), [process_ifc_qt_app.py](../process_ifc_qt_app.py), [native_viewer_app.py](../native_viewer_app.py) |
| Process isolation | `QProcess` + JSON Lines over stdin/stdout | Изоляция viewer-process и IPC-команды | PySide6 | [viewer_ipc.py:28](../viewer_ipc.py#L28), [native_viewer_app.py:1399](../native_viewer_app.py#L1399) |
| IFC structure/properties | Ручной STEP parser `IfcProcessor` | Полное чтение текста, entity/ref/type indexes, Psets | собственный код | [process_ifc.py:248](../process_ifc.py#L248), [ifc_backend.py:61](../ifc_backend.py#L61) |
| IFC geometry | IfcOpenShell `ifcopenshell.geom.iterator` | Многопоточная тесселяция всей модели | `>=0.8.5`; установлена `0.8.5` | [native_geometry_stream.py:152](../native_geometry_stream.py#L152) |
| Geometry accumulation | NumPy | Zero-copy чтение native buffers, float64 -> float32, chunk batching | установлена `2.3.5`; прямо не объявлена в `dependencies` | [native_geometry_stream.py:41](../native_geometry_stream.py#L41) |
| 3D engine | Three.js + OrbitControls | WebGL rendering, camera, raycasting, materials | vendored r182 | [three.core.js:6](../assets/viewer/vendor/three/three.core.js#L6), [native_viewer_template.html:35](../assets/viewer/native_viewer_template.html#L35) |
| Embedded browser | Qt WebEngine + QWebChannel | Запуск Three.js и JS <-> Python click bridge | состав PySide6 | [native_viewer_app.py:379](../native_viewer_app.py#L379), [viewer_web.py](../viewer_web.py) |
| Graphics API | WebGL через `THREE.WebGLRenderer` | GPU rendering | WebGL, конкретная версия контекста не зафиксирована | [native_viewer_template.html:49](../assets/viewer/native_viewer_template.html#L49) |
| Geometry transport | Собственный бинарный `IFCG` chunk format + localhost HTTP | Передача float32/uint32 buffers без JSON | schema v1 | [native_geometry_stream.py:287](../native_geometry_stream.py#L287), [workspace_server.py](../workspace_server.py) |
| Structure cache | Локальный JSON с fingerprint path/size/mtime/schema | Повторное использование дерева и Psets | snapshot v3 | [ifc_backend.py:17](../ifc_backend.py#L17) |
| Geometry scratch | Локальные `.bin` chunks | Временный transport в рамках загрузки | не является reusable cache | [native_viewer_app.py:217](../native_viewer_app.py#L217) |
| Excel export/import | Python stdlib ZIP/XML writer/parser | XLSX contract, STEP ID roundtrip, отчеты | contract version в workbook | [export_ifc_elements_to_xlsx.py](../scripts/export_ifc_elements_to_xlsx.py), [import_ifc_elements_from_xlsx.py](../scripts/import_ifc_elements_from_xlsx.py) |

NumPy является фактической прямой зависимостью native geometry path, но отсутствует в основном списке `project.dependencies`. Сейчас она доступна транзитивно/в окружении, что создает packaging risk.

### 2.2 Проверка запрошенных технологий

| Технология | Статус | Подтверждение |
| --- | --- | --- |
| React | Не используется | Нет package manifest и React-кода; UI на Qt Widgets. |
| TypeScript | Не используется | Viewer JS находится в статических HTML templates. |
| Three.js | Используется активно | Vendored r182, native runtime. |
| IFC.js | Не используется | Нет зависимости/импорта. |
| web-ifc | Не используется активным Viewer | Может входить в retained legacy Fragments stack, но active native path парсит IFC в Python. |
| That Open Components | Retained legacy, не активный Viewer | CDN constant `@thatopen/components@3.4.0`; режим недоступен пользователю. |
| Fragments | Retained legacy, не активный Viewer | CDN constant `@thatopen/fragments@3.4.5`; в проектных записях зафиксирован WASM abort на большой модели. |
| xeokit | Не используется | Нет зависимости/импорта. |
| glTF | Не используется | Нет loader/export/runtime pipeline. |
| WebGL | Используется | `THREE.WebGLRenderer`. |
| WebGPU | Не используется | Нет `WebGPURenderer` или WebGPU pipeline. |
| WebAssembly | Не используется активным Viewer | Active path: native IfcOpenShell + JS typed arrays. Legacy Fragments worker/WASM не засчитывается. |
| Web Workers | Не используются активным Viewer | Есть Python `QThread` и C++ multithread iterator; browser-side Worker есть только в legacy template. |
| Backend-конвертация IFC | Только локальная desktop-конвертация | Нет server/backend service; IfcOpenShell работает на машине пользователя. |
| IfcOpenShell | Используется активно | Geometry extraction; core cleanup отдельно остается manual STEP parser. |
| PostgreSQL | Не используется | Нет server/data layer. |
| IndexedDB | Не используется | Нет browser persistent storage. |
| Локальное хранение | Используется | Source/output IFC, snapshot JSON, geometry chunks, XLSX и reports. |
| Серверное хранение | Не используется | Нет S3/MinIO/API/backend. |

## 3. Current IFC Processing Pipeline

### 3.1 Фактическая цепочка active Viewer

```text
Source/Output IFC selected in Qt host
  -> QProcess starts/contacts native viewer-process
  -> SnapshotWorker checks local JSON snapshot cache
  -> on cache miss: IfcProcessor reads the complete IFC STEP text
  -> hierarchy + node metadata + all supported Psets serialized into one JSON
  -> complete QTreeWidget hierarchy and Details data created in native process
  -> QWebEngine loads local Three.js r182 scene
  -> StreamingGeometryWorker opens the IFC again with IfcOpenShell
  -> multithreaded full-model tessellation
  -> geometry grouped by IFC type and emitted every 4,000 elements
  -> each chunk serialized to local binary file and served over localhost HTTP
  -> browser fetches chunks sequentially
  -> browser copies/merges typed arrays and rebuilds one BufferGeometry per IFC type
  -> final full-buffer normal calculation and fit
  -> raycast faceIndex -> entityRanges -> Express ID
  -> Python syncs tree, details and host UI; JS applies selection/visibility groups
```

### 3.2 Pipeline table

| Этап | Где выполняется | Технология | Результат | Потенциальное ограничение |
| --- | --- | --- | --- | --- |
| Выбор файла | Host UI main thread | Qt Widgets | Абсолютный path | Один IFC за раз. |
| Viewer launch | Host process | QProcess/JSONL | Изолированный subprocess | IPC локальный и session-only. |
| Snapshot lookup | Snapshot QThread | Local JSON fingerprint | Reused structure snapshot | Fingerprint path/size/mtime, не content hash; JSON монолитный. |
| IFC structure parse | Snapshot QThread | Full-text `IfcProcessor` | Entity/type/ref indexes | Весь файл и множество Python строк/словарей в RAM. |
| Properties extraction | Snapshot QThread | Manual STEP traversal | Все поддержанные Psets в snapshot | Eager, не schema-aware, без lazy property query. |
| Tree construction | Qt GUI thread viewer-process | `QTreeWidget` | Полное дерево | Тысячи native widgets/items; нет model/view virtualization. |
| IFC geometry parse | Geometry QThread + native C++ threads | IfcOpenShell iterator | Tessellated buffers | IFC открывается второй раз; вся геометрия в итоге генерируется. |
| Chunk serialization | Geometry QThread | NumPy + custom `IFCG` | `.bin` chunks | Scratch переиспользованию не подлежит; disk I/O. |
| Chunk decode/merge | Browser main thread | fetch/DataView/TypedArray | Per-type growing buffers | Каждый append копирует старый и новый массив; peak memory и O(n x chunks). |
| GPU scene creation | Browser main thread/GPU | Three.js BufferGeometry | Mesh per IFC type | Нет LOD/BVH/spatial partition; final normals - большой монолитный CPU step. |
| Selection | Browser main thread | Three.Raycaster + binary search ranges | Express ID | Raycaster без BVH проверяет геометрию type meshes. |
| Visibility | Browser main thread | BufferGeometry groups/material variants | Hide/Isolate/Transparent | Fragmented states увеличивают group/draw-call count; hidden triangles остаются в buffers/raycast. |
| Details | Native Qt process | Snapshot-backed tables | General/Psets/location/relations | Все свойства уже загружены; QTO/material/type/classification support неполный. |

### 3.3 Прямые ответы

| Вопрос | Ответ |
| --- | --- |
| IFC загружается полностью или частями? | Source IFC читается локально целиком. Геометрический результат доставляется чанками, но цель - загрузить всю модель. |
| IFC читается в browser main thread? | Нет. IFC читают Python/manual parser и IfcOpenShell в background `QThread`; browser main thread декодирует/сливает geometry chunks. |
| Используется Web Worker? | В active Viewer нет. Python/C++ threads не являются Web Workers. |
| Используется WASM? | В active Viewer нет. Retained legacy Fragments path использует worker/WASM, но не активен. |
| Весь файл загружается в RAM? | `IfcProcessor` делает `read_text(...).splitlines(keepends=True)` и строит полные indexes; IfcOpenShell дополнительно держит свое native представление. Да, высокий memory amplification вероятен. |
| Вся геометрия генерируется сразу? | Прогрессивно чанками, но для всей модели, без view-dependent/demand extraction. |
| Где хранятся IFC properties? | В Python `IfcProcessor`, затем в одном локальном snapshot JSON и `IfcStructureIndex`/Qt tables. |
| Все свойства загружаются сразу? | Все поддержанные Psets для всех связанных объектов eagerly входят в snapshot. |
| Есть отдельный runtime-формат геометрии? | Есть transport format `IFCG` v1, но не долговечный reusable model format. |
| Исходный IFC - рабочий формат Viewer? | Да. Он повторно нужен для snapshot miss и каждой geometry load. |
| Есть серверная предварительная обработка? | Нет. |
| Есть кеш обработанной модели? | Только structure/property snapshot. Geometry chunks регенерируются на каждом открытии. |
| Нужно повторно парсить IFC при повторном открытии? | Structure parse можно пропустить при cache hit; IfcOpenShell tessellation выполняется снова. |

## 4. Existing Functionality

### Реализовано хорошо

- отдельный viewer-process защищает host UI от geometry crash/hang;
- Orbit/Pan/Zoom, Fit model и Fit selected;
- progressive binary geometry delivery;
- batching по IFC-классу вместо mesh-per-element;
- single/multi-selection из 3D и дерева, assembly-aware expansion;
- стабильная синхронизация активной строки, checkbox basket и 3D highlight;
- Hide, Isolate, Show All, Transparent;
- Project/Site/Building/Storey tree, assembly and class grouping;
- GlobalId, Express ID, IFC Class, Name, Description, ObjectType, PredefinedType, Psets и spatial path частично;
- cleanup/reload disposal для geometry/material;
- local structure snapshot cache;
- Excel export/import с STEP ID identity, fingerprint, blank=no-change, `<CLEAR>`, formula rejection и JSON/Markdown reports.

### Реализовано частично

- geometry streaming прогрессивно показывает чанки, но не является lazy/view-dependent streaming;
- colorization фиксирована по IFC class, без пользовательского color-by-property;
- свойства ограничены manual parser и `IfcPropertySingleValue`; quantities/materials/classifications/type properties неполны;
- structure поддерживает spatial/assembly/class groups, но не полноценные System/Zone/Group/Type hierarchies;
- кешируется snapshot, но не geometry/runtime package;
- обработка ошибок изолирует процесс и показывает status, но нет per-element geometry error report/retry policy;
- Excel редактирует IFC, но это отдельный workflow, не in-viewer data table/editor.

### Отсутствует

Model-wide search/filter/data table, clipping, measurements, viewpoints, BCF/issues/comments, version compare, federated models, server collaboration, property database, spatial/BVH indexes, LOD, instancing, persistent geometry cache и demand loading.

## 5. Functional Comparison with Trimble Connect

Статусы: ✅ реализовано; 🟡 частично; 🔴 не реализовано; ⚪ публично не удалось подтвердить.

| № | Функция | Текущий Viewer | Trimble Connect | Разрыв | Приоритет |
| -: | --- | --- | --- | --- | --- |
| 1 | Orbit | ✅ OrbitControls | ✅ | Нет базового разрыва | P1 |
| 2 | Pan | ✅ | ✅ | Нет базового разрыва | P1 |
| 3 | Zoom | ✅ | ✅ | Нет базового разрыва | P1 |
| 4 | Fit model | ✅ | ✅ | Нет | P1 |
| 5 | Fit selected | ✅, но bounds scan без spatial index | ✅ | Производительность | P1 |
| 6 | Стандартные виды | 🔴 active native; есть только в inactive legacy | ✅ model views | Функция недоступна | P1 |
| 7 | Перспективная камера | ✅ | ✅ | Нет | P1 |
| 8 | Ортографическая камера | 🔴 | ✅ | Нет переключения projection | P1 |
| 9 | Сохраненные viewpoints | 🔴 | ✅ Views | Нет persistence/share | P2 |
| 10 | Выбор объекта в 3D | ✅ | ✅ | Нет базового разрыва | P1 |
| 11 | Множественный выбор | ✅ tree/checkbox; 3D click не additive | ✅ single/continuous/area/multi | Нет area/additive 3D modes | P1 |
| 12 | Подсветка / снятие выбора | ✅ | ✅ | Нет базового разрыва | P1 |
| 13 | Выбор из дерева | ✅ | ✅ | Нет базового разрыва | P1 |
| 14 | Выбор из таблицы | 🔴 model-wide table отсутствует | ✅ Data Table -> Select in 3D | Полный | P1 |
| 15 | 3D -> таблица | 🔴, только Details одной сущности | ✅ selected/all object modes | Полный | P1 |
| 16 | Таблица -> 3D | 🔴 | ✅ | Полный | P1 |
| 17 | Дерево -> 3D | ✅ | ✅ | Нет базового разрыва | P1 |
| 18 | Hide selected | ✅ | ✅ | Нет базового разрыва | P1 |
| 19 | Show selected | 🟡 Show All, но нет selective Show | ✅ visibility controls | Selective Show отсутствует | P2 |
| 20 | Isolate / Hide unselected | ✅ Isolate | ✅ Show Only | Нет базового разрыва | P1 |
| 21 | Show all | ✅ | ✅ | Нет | P1 |
| 22 | Прозрачность | 🟡 toggle fixed 0.4 | ✅ slider/object settings | Нет уровня/ghost semantics | P2 |
| 23 | Изменение цвета объекта | 🔴 | ✅ | Полный | P2 |
| 24 | Цвет по свойству | 🔴 | ✅ Data Table/Organizer colorization | Полный | P2 |
| 25 | Цвет по IFC Class | 🟡 фиксированная palette, не инструмент | ✅ возможно grouping/colorize | Нет управления/легенды | P2 |
| 26 | Цвет по этажу | 🔴 | ✅ через property grouping/rules | Полный | P2 |
| 27 | Цвет по системе | 🔴 | ✅ через hierarchy/rules | Полный | P2 |
| 28 | Project / Site / Building / Storey | ✅ | ✅ spatial hierarchy | Небольшой | P1 |
| 29 | IFC Class | ✅ как storey group/type mesh | ✅ | Небольшой | P1 |
| 30 | Type | 🔴 отдельная type hierarchy | ✅ multiple hierarchy types/API | Полный | P2 |
| 31 | System | 🔴 | ✅ system hierarchy/API | Полный | P2 |
| 32 | Zone | 🔴 | 🟡 зависит от model data/hierarchy | Полный | P2 |
| 33 | Group | 🟡 class/assembly visual groups | ✅ Organizer/manual/rule groups | Нет persistent groups | P2 |
| 34 | GlobalId | ✅ | ✅ | Нет | P1 |
| 35 | Express ID | ✅ | 🟡 внутренний model entity ID | Нет для local IFC workflow | P1 |
| 36 | IFC Class / Name / Description | ✅ | ✅ | Небольшой | P1 |
| 37 | ObjectType | 🟡 positional manual extraction | ✅ properties | Schema safety | P1 |
| 38 | PredefinedType | 🟡 positional manual extraction | ✅ properties | Schema safety | P1 |
| 39 | Psets | ✅ `IfcPropertySingleValue` | ✅ queryable property sets | Неполные типы значений/units | P1 |
| 40 | Quantities | 🔴 фактически не извлекаются корректно | ✅ property data | Полный | P1 |
| 41 | Materials | 🔴; внешний вид только по class | ✅ доступные model details | Полный | P2 |
| 42 | Classifications | 🔴 вкладка показывает identity, не IFC associations | ✅ model data/property workflows | Полный | P2 |
| 43 | Type properties | 🔴 | ✅ model properties/hierarchies | Полный | P2 |
| 44 | Пространственное расположение | ✅ hierarchy names; без coordinates | ✅ hierarchy + model alignment | Нет placement/coordinates | P1 |
| 45 | Поиск по Name | 🔴 | ✅ Data Table/search workflows | Полный | P1 |
| 46 | Поиск по GlobalId | 🔴 | ✅ queryable model data | Полный | P1 |
| 47 | Поиск по IFC Class | 🔴 | ✅ grouping/filtering | Полный | P1 |
| 48 | Поиск по свойствам | 🔴 | ✅ Data Table/Organizer rules | Полный | P1 |
| 49 | Один/несколько фильтров | 🔴 | ✅ rule-based groups support multi-level rules | Полный | P1 |
| 50 | Сохраненные фильтры/выборки/группы | 🔴 | ✅ Organizer groups | Полный | P2 |
| 51 | Измерение расстояния | 🔴 | ✅ point/perpendicular/distance | Полный | P1 |
| 52 | Измерение площади | 🔴 | ⚪ публично не подтверждено для Browser 3D | Не оценен относительно Connect | P2 |
| 53 | Измерение углов | 🔴 | ✅ 3D Views/API указывают angular measurements | Полный | P2 |
| 54 | Clipping plane | 🔴 | ✅ до 8 planes | Полный | P1 |
| 55 | Несколько clipping planes | 🔴 | ✅ до 8 | Полный | P2 |
| 56 | Section box | 🔴 | 🟡 можно составить planes; отдельный tool не подтвержден | Значительный | P2 |
| 57 | Explode model | 🔴 | ⚪ публично не подтверждено | Не определен | P3 |
| 58 | Explode by storey | 🔴 | ⚪ публично не подтверждено | Не определен | P3 |
| 59 | Координаты точки | 🔴 | ✅ single point X/Y/Z | Полный | P2 |
| 60 | Просмотр по этажам | 🟡 tree + isolate вручную | ✅ hierarchy/visibility workflow | Нет специализированного режима | P2 |
| 61 | Комментарии | 🔴 | ✅ Views/Topics comments | Полный | P2 |
| 62 | Issues / привязка к элементу | 🔴 | ✅ BCF Topics/object links | Полный | P2 |
| 63 | Viewpoints / screenshots | 🔴 | ✅ Views/embedded topic views | Полный | P2 |
| 64 | BCF | 🔴 | ✅ BCF 3.0 Topics | Полный | P2 |
| 65 | Ответственный / статусы | 🔴 | ✅ assignee, priority, status, due date | Полный | P2 |
| 66 | История изменений | 🔴 | ✅ activity/version workflows | Полный | P3 |
| 67 | Объединенная/federated model | 🔴 | ✅ multiple models | Полный | P1 для coordination |
| 68 | Одновременная загрузка нескольких IFC | 🔴 | ✅ | Полный | P1 для coordination |
| 69 | Включение дисциплин/models | 🔴 | ✅ per-model visibility | Полный | P1 |
| 70 | Координатное совмещение | 🔴 | ✅ model relocation persisted server-side | Полный | P1 |
| 71 | Модели разных версий | 🔴 | ✅ previous versions | Полный | P2 |
| 72 | Excel export | ✅ отдельная вкладка, не Viewer table | 🟡 CSV Data Table export | Разные workflow | P1 текущего продукта |
| 73 | Редактирование свойств | 🟡 Excel roundtrip | 🔴/вне базового viewer scope | Нет in-viewer editor | P2 |
| 74 | Сохранение IFC-изменений | ✅ через import pipeline | Не ключевая функция Connect Viewer | Локальный уникальный плюс | P2 |
| 75 | Сравнение версий IFC | 🔴 | ✅ change/version workflows публично заявлены | Полный | P2 |

Публичные факты Trimble для этой матрицы: [selection modes](https://help.trimble.com/doc/trimble-connect/trimble-connect/connect-for-browsers-3d-viewer/work-in-3d/make-selections), [selection controls](https://help.trimble.com/doc/trimble-connect/trimble-connect/connect-for-browsers-3d-viewer/work-in-3d/selection-controls), [visibility](https://help.trimble.com/doc/trimble-connect/trimble-connect/connect-for-browsers-3d-viewer/work-in-3d/visibility-tools), [Data Table grouping/colorization](https://help.trimble.com/doc/trimble-connect/trimble-connect/connect-for-browsers-3d-viewer/data-table/work-with-object-groups), [measurements](https://help.trimble.com/en/trimble-connect/trimble-connect/connect-for-browsers-3d-viewer/measuring/create-measurements), [clipping](https://help.trimble.com/doc/trimble-connect/trimble-connect/connect-for-browsers-3d-viewer/clipping-planes/clipping-plane-tools), [model versions](https://help.trimble.com/doc/trimble-connect/trimble-connect/connect-for-browsers-3d-viewer/models/model-versions), [BCF Topics](https://help.trimble.com/doc/trimble-connect/trimble-connect/connect-for-browser/bcf-topics/topics-listing).

## 6. Large Model Performance Assessment

### 6.1 Что реально измерено

В проектных decision/QA-записях указан реальный кейс около 388 MB, около 3.6 млн STEP entities и 24 292 tessellated elements. Свежий `ifcopenshell.geom.iterator` extraction с выбранным kernel занимал около 25 секунд; full-model load был вручную подтвержден. Этот аудит не имел исходного файла и не повторял замер. OS RSS, GPU memory, triangle count, full time-to-first-pixel/time-to-interactive и p95 операций не записаны как воспроизводимый benchmark.

Следующая таблица - **архитектурная оценка**, не выдуманные результаты теста. Размер IFC является слабым proxy: реальную стоимость определяют entity count, triangle count, boolean complexity, coordinate extent, property cardinality и повторяемость геометрии.

| Размер IFC | Время загрузки | RAM / CPU / GPU | Риск зависания | Навигация и операции | Оценка |
| ---: | --- | --- | --- | --- | --- |
| До 50 MB | Не измерено; вероятно приемлемо на типовом workstation | RAM amplification уже есть, но абсолютный объем обычно умеренный; CPU burst на tessellation | Низкий-средний | Обычно интерактивно; raycast/Hide зависят от triangles/groups | **Условно готов** |
| 50-200 MB | Не измерено; линейность не гарантируется из-за booleans | Средняя-высокая RAM; заметная CPU tessellation и final normals | Средний | Возможны паузы при final merge/normals, fit selected и больших selection sets | **Работоспособно с оговорками** |
| 200-500 MB | Один 388 MB кейс: extraction около 25 s, полный load подтвержден; E2E не измерен | Высокая native + Python + JS + GPU memory; несколько копий buffers при merge | Средний-высокий | Модель открывается, но stutter при активной камере и неизвестный p95 операций | **Частично доказано одним кейсом** |
| 500 MB-1 GB | Нет benchmark | Очень высокая RAM/CPU/GPU; монолитный snapshot и full geometry становятся критичными | Высокий | Без LOD/spatial chunks/BVH комфорт не доказан | **Не готово без теста и рефакторинга** |
| Более 1 GB | Нет benchmark | Вероятно выходит за практический budget одного desktop/web process на части машин | Очень высокий | Full-load стратегия не масштабируется надежно | **Не готово** |

### 6.2 Ожидаемое поведение операций

| Операция | Текущая сложность/поведение | Риск на большой модели |
| --- | --- | --- |
| Initial structure | O(весь STEP + все refs + все Psets) | Peak RAM и long cache-miss. |
| Initial geometry | Full-model tessellation | Нет early stop по viewport/storey. |
| Browser chunk append | Копирование накопленных typed arrays на каждый chunk | Временный double/triple memory и copy stalls. |
| Finalization | Rebuild types + `computeVertexNormals()` | Длинная main-thread пауза. |
| Click selection | Raycast всех type meshes без BVH | Triangle-bound, может деградировать. |
| Fit selected | Scan entity ranges и всех indices выбранных entities | Плохо для крупных assemblies/selection. |
| Hide/Isolate | Пересчет ranges всех type meshes | Быстро для sparse state, но group fragmentation может увеличить draw calls. |
| Properties | Уже в RAM | Быстрый click, но дорогой eager load и snapshot size. |
| Checkbox cascade | Full/subtree Qt iteration с `processEvents()` | UI не watchdog-hang, но total wall time остается O(tree). |

### 6.3 Методика реального нагрузочного тестирования

1. Собрать неизменяемый corpus IFC2x3/IFC4: 25-50, 100-200, 300-500, 750 MB и >1 GB; для каждого записать STEP entities, products, tessellated elements, vertices, triangles, Psets и coordinate extent.
2. Зафиксировать hardware/software: CPU, RAM, GPU/VRAM, driver, Windows, Python, IfcOpenShell, PySide6, Three revision.
3. Выполнять cold и warm runs отдельно, с reboot/cooldown для известной деградации повторных iterator runs.
4. Измерять process tree OS RSS/private bytes, а не `tracemalloc`; отдельно host, native viewer и QtWebEngine renderer/GPU process.
5. Снимать time-to-snapshot, time-to-first-chunk, time-to-first-pixel, time-to-50%, time-to-interactive и completion.
6. Через `renderer.info` фиксировать triangles, geometries, textures, programs и draw calls в normal/selected/isolated states.
7. Измерять p50/p95 click selection, Fit selected, Hide 1/100/10k, Isolate storey и Show All.
8. Записывать long tasks browser main thread, JS heap, GPU process memory, context loss и UI heartbeat latency.
9. Выполнять 20 циклов open/close/reload и 30 минут navigation/selection для leak regression.
10. Ввести pass/fail budgets до оптимизации; пример: first pixel <10 s, TTI <45 s для target model, p95 click <150 ms, p95 Hide/Isolate <300 ms, UI heartbeat <200 ms, no monotonic RSS growth after reload.

## 7. Performance Bottlenecks

| Приоритет | Bottleneck | Подтверждение | Влияние |
| --- | --- | --- | --- |
| 1 | Два независимых полного чтения IFC | `IfcProcessor` snapshot + IfcOpenShell geometry | Повторный I/O, parse и peak memory. |
| 2 | Монолитный eager property snapshot | [ifc_backend.py:96](../ifc_backend.py#L96) и JSON serialization | RAM/disk/startup растут с числом параметров. |
| 3 | Geometry не кешируется между sessions | [native_viewer_app.py:217](../native_viewer_app.py#L217) | Повторная дорогая tessellation. |
| 4 | Typed-array merge копирует accumulated buffers | [native_viewer_template.html:600](../assets/viewer/native_viewer_template.html#L600) | Main-thread stalls и transient peak memory. |
| 5 | Final full normal computation | [native_viewer_template.html:558](../assets/viewer/native_viewer_template.html#L558) | Пауза ближе к 100% загрузки. |
| 6 | Нет spatial partition/BVH | Raycaster по type meshes; `boundsForIds` full scans | Selection/focus и culling не масштабируются по сцене. |
| 7 | Full Qt item tree | [native_viewer_app.py:1254](../native_viewer_app.py#L1254) | Startup, memory и checkbox scans. |
| 8 | Visibility через geometry groups | [native_viewer_template.html:293](../assets/viewer/native_viewer_template.html#L293) | Несмежные states могут резко увеличить draw calls. |
| 9 | World coordinates сразу в float32 | `use-world-coords=True`, float64 -> float32 | Precision/jitter для georeferenced coordinates без origin rebasing. |
| 10 | QWebEngine embedding | Chromium renderer + Qt composition | Дополнительный process/memory/compositing overhead; требует profiling на целевом GPU. |

## 8. Architecture Risks

| Проблема | Подтверждение в коде | Последствия | Критичность | Рекомендация |
| --- | --- | --- | --- | --- |
| Полная загрузка IFC в RAM | `read_text().splitlines()` и полные dict indexes | Значительный memory amplification | High | Streaming/schema-aware index build или preprocessed runtime DB. |
| Повторное чтение IFC | Snapshot parser и IfcOpenShell работают отдельно | Удвоенная работа/память | High | Единый conversion job с manifest и reusable outputs. |
| Все properties в одном JSON | `psets_by_entity` целиком сериализуется | Большой cache, eager RAM, нет selective query | High | Property store с entity/property indexes и paged queries. |
| Source IFC как runtime | Geometry regenerates every open | Долгий reopen, нестабильный cost | Critical для target scale | Content-addressed processed model package. |
| Нет reusable geometry cache | Chunks очищаются и создаются заново | Повторная tessellation | Critical для UX больших моделей | Versioned persistent geometry cache. |
| Browser main-thread merge | `Float32Array`/`Uint32Array` reallocation на chunk | Copy stalls/peak memory | High | Pre-sized buffers, transferable Worker decode, immutable chunk meshes или GPU upload plan. |
| Финальный full normals pass | `computeVertexNormals()` на full buffers | Freeze около завершения | High | Normals на backend/при conversion, либо chunk-local precomputed normals. |
| Нет BVH | Обычный `THREE.Raycaster` | Медленный picking на dense geometry | High | `three-mesh-bvh` или собственный chunk BVH. |
| Нет spatial index | Grouping только по IFC type | Нельзя demand-load/cull/query regions | Critical для >500 MB | Spatial tiles + R-tree/octree/loose grid. |
| Нет LOD | В сцене full-resolution geometry | GPU/VRAM/frame-time pressure | High | Multi-resolution geometry или selective simplification. |
| Нет instancing | Повторяемая geometry не выявляется | Лишняя VRAM и vertices | Medium | Detect representation reuse; instance only when semantics/raycast mapping retained. |
| Batching слишком грубый | Один растущий mesh на IFC type | Chunk append copies; нет spatial unload | High | Batch по spatial tile + material + type. |
| Visibility group fragmentation | Per-entity ranges становятся draw groups | Draw calls могут приблизиться к числу runs | High | Visibility bitsets + chunk rebuild strategy/indirect draw where available; benchmark first. |
| Hidden geometry raycastable | Hidden material, triangles остаются | Picking продолжает обход hidden data | Medium | BVH layers/visibility masks or remove hidden chunks from raycast set. |
| Full non-virtual Qt tree | Полное `QTreeWidget` upfront | RAM/startup/long scans | High | `QAbstractItemModel` с lazy children, filtering и incremental rows. |
| Нет lazy properties | Details быстрый только после eager snapshot | Startup платит за неоткрытые свойства | High | Load summary first, properties on entity selection/page query. |
| Нет viewer search/filter | Отсутствует API/UI | Невозможно работать с model data at scale | High | Indexed query service + virtualized table. |
| Не schema-aware property extraction | Positional decoded strings; only single values | Пропуски/ошибки QTO, type, material, classification | High | IfcOpenShell schema APIs during preprocessing. |
| Потеря IFC appearance/material semantics | Цвет по type, окна прозрачны по class | Неверная визуальная семантика | Medium | Extract surface styles/material assignments into runtime material table. |
| Float32 world coordinates без rebasing | world coords -> float32 | Jitter/precision на больших координатах | High | Local origin per model/tile, preserve double transform metadata. |
| Geometry error visibility | Per-element iterator exception проглатывается | Неполная модель без списка failures | Medium | Collect failed Express IDs/types/errors in conversion report. |
| Scratch disk lifecycle | Chunks остаются до следующей загрузки того же path | Рост локального диска | Medium | Cache policy, size budget, LRU and explicit cleanup. |
| Renderer cleanup неполный на teardown | geometry/material dispose есть; explicit `renderer.dispose()/forceContextLoss()` нет | Возможный GPU resource retention между page lifecycles | Medium | Добавить lifecycle test и explicit renderer shutdown, если profiling подтвердит. |
| NumPy не объявлен напрямую | импортируется, но отсутствует в dependencies | Portable build может сломаться | Medium | Зафиксировать direct dependency при следующем разрешенном change cycle. |
| WASM memory не освобождается | Не применимо active path | Риска active Viewer нет | Low | Не возвращать large-model path к legacy WASM без benchmark. |
| React state / millions in React | React отсутствует | Не применимо | Low | Не вводить монолитный frontend state в будущей web-версии. |

Положительные исключения: отдельный mesh на каждый элемент **не создается**; geometry batching **есть**; selection/color state **не пересоздает vertex/index buffers**; geometry/material `dispose()` при clear **есть** ([native_viewer_template.html:191](../assets/viewer/native_viewer_template.html#L191)).

## 9. Architecture Comparison

| Архитектурная область | Текущий Viewer | Подход Viewer уровня Trimble Connect | Разрыв |
| --- | --- | --- | --- |
| Загрузка модели | Local path, один IFC | **Факт:** cloud project, multiple supported formats/models | Полный project/model layer отсутствует. |
| Предварительная обработка | Local parse при открытии | **Факт:** исходник конвертируется в TrimBIM; Model API дает queryable data | Нет server conversion pipeline. |
| Runtime-format | Temporary custom geometry chunks; source IFC обязателен | **Факт:** у каждой model есть `.trb` representation | Нет persistent runtime artifact. |
| Кеширование | JSON snapshot; geometry transient | **Вывод:** повторное открытие processed model не должно требовать local IFC tessellation | Geometry cache отсутствует. |
| Потоковая загрузка | Progressive transport, но full-load target | **Предположение/требование:** chunked/progressive delivery нужна для аналогичной UX | Нет view-dependent loading/unloading. |
| Geometry | Per-type merged buffers | **Требование:** spatially partitioned, GPU-budgeted geometry | Batching есть, partition/LOD нет. |
| Properties | Один eager JSON | **Факт:** Model API query entities, hierarchies, properties | Нет query/lazy property service. |
| Большие модели | Один 388 MB case | **Факт:** product имеет graphics/performance и memory controls | Нет budget/control/benchmark matrix. |
| Federated models | Нет | **Факт:** multiple models load/unload и model relocation | Полный разрыв. |
| Spatial index | Нет | **Вывод:** нужен для scalable region queries/culling | Полный разрыв. |
| GPU optimization | Type batching, on-demand render, log depth | **Требование:** bounded draw calls/VRAM, culling/LOD | Частичный фундамент. |
| Selection | 3D/tree/multi, raycast | **Факт:** single/area/assembly/multi modes | Нет area selection и accelerated picking. |
| Visibility | Hide/Isolate/ShowAll/fixed transparency | **Факт:** selection visibility, ghost, model transparency | Нет fine controls/persistence. |
| Properties UI | Details selected entity | **Факт:** Properties panel + queryable model data | Неполная семантика/нет multi-object aggregation. |
| Таблицы | Нет model-wide table | **Факт:** Data Table group/sort/colorize/export/select | Полный разрыв. |
| Поиск | Нет | **Факт:** data/filter and project search workflows | Полный разрыв. |
| Viewpoints | Нет | **Факт:** 3D Views сохраняют camera/visibility/measurements/colors | Полный разрыв. |
| Issues/BCF | Нет | **Факт:** BCF 3.0 Topics, assignee/status/comments/views | Полный разрыв. |
| Версии | Нет | **Факт:** version history и load previous version | Полный разрыв. |
| Совместная работа | Local desktop only | **Факт:** cloud CDE, sharing, permissions, project activity | Полный разрыв. |

Ключевое публичное архитектурное подтверждение: [Trimble Model API](https://developer.trimble.com/docs/connect/tools/api/model) описывает server-side queryable metadata, hierarchies, entities, properties и `.trb` representation. [Loading & Unloading Models](https://help.trimble.com/doc/trimble-connect/trimble-connect/connect-for-windows/models/loading--unloading-models) прямо указывает conversion исходных моделей в TrimBIM. Это не раскрывает закрытую реализацию рендера, spatial index или streaming.

## 10. Scalability Assessment

| Измерение | Текущее состояние | Масштабируемость |
| --- | --- | --- |
| Размер файла | Full text + native IFC parse | Ограничена RAM и parse time. |
| Число entities | Python dicts + JSON + Qt items | Почти линейный рост с большим constant factor. |
| Число properties | Eager monolithic snapshot | Плохая; нет pagination/lazy query. |
| Число triangles | Full GPU scene, no LOD/BVH | Плохая после исчерпания RAM/VRAM/frame budget. |
| Число models | Архитектура хранит один active path | Не масштабируется к federation. |
| Повторное открытие | Snapshot warm, geometry cold | Неприемлемо для repeated large-model workflow. |
| Concurrent users | Local process/no backend | Не применимо; collaboration невозможна. |
| Versions | Path/mtime snapshot only | Нет model version domain. |
| Horizontal scaling | Нет server workers/storage | Отсутствует. |

Текущая process isolation улучшает надежность, но не превращает full-load architecture в масштабируемую: crash остается локализованным, однако RAM/CPU/GPU budgets viewer-process не уменьшаются.

## 11. Gap Analysis

| № | Область | Текущее состояние | Целевое состояние | Разрыв | Сложность | Приоритет |
| -: | --- | --- | --- | --- | --- | --- |
| 1 | Performance baseline | Один частичный real-model record | Reproducible corpus + budgets + CI trend | Нет измеримости | M | P0 |
| 2 | Runtime model | IFC + transient chunks | Versioned persistent processed package | Критический | XL | P0 |
| 3 | Geometry cache | Regenerate every open | Content-addressed reuse/LRU | Критический | L | P0 |
| 4 | Property data | Monolithic JSON | Indexed paged/lazy store | Критический | L | P0 |
| 5 | Spatial partition | Нет | Tiles + bounds + hierarchy | Критический | XL | P0 |
| 6 | Picking | Raw raycast | BVH/spatial accelerated | Большой | M | P1 |
| 7 | Scene loading | Progressive full load | Demand/progressive + unload | Большой | L | P1 |
| 8 | Tree | Full QTreeWidget | Lazy model/view tree | Большой | M | P1 |
| 9 | Data Table | Нет | Virtualized indexed table | Полный | L | P1 |
| 10 | Search/filter | Нет | Composable indexed predicates | Полный | L | P1 |
| 11 | Clipping | Нет | 1..N planes + persisted state | Полный | M | P1 |
| 12 | Measurements | Нет | Distance/point first | Полный | M | P1 |
| 13 | Camera presets | Perspective only | Standard + ortho/perspective | Средний | S | P1 |
| 14 | IFC semantics | Partial Psets | QTO/material/type/classification | Большой | L | P1 |
| 15 | Appearance | Type palette | IFC styles/materials | Большой | L | P2 |
| 16 | Federated models | Нет | Multi-model transforms/visibility | Полный | XL | P1 |
| 17 | Viewpoints | Нет | Persistent views/screenshots | Полный | L | P2 |
| 18 | Issues/BCF | Нет | BCF 3.0 issue workflow | Полный | XL | P2 |
| 19 | Model versions | Нет | Immutable versions + compare | Полный | XL | P2 |
| 20 | Collaboration | Нет | Auth/permissions/activity | Полный | XL | P3 |
| 21 | In-view editing | Excel only | Transactional edit session + validation | Большой | XL | P2 |

## 12. Recommended Architecture

### 12.1 Вариант 1: минимальное изменение текущего стека

**Оставить:** PySide6 host/native window, QProcess JSONL isolation, IfcOpenShell geometry extraction, Three.js scene, binary transport concept, entity range selection contract, Excel roundtrip и processing pipeline.

**Оптимизировать:** pre-sized/immutable chunk buffers, precomputed normals, tree model/view, selection BVH, model-origin rebasing, geometry failure reports и resource lifecycle.

**Заменить:** monolithic snapshot на indexed property store; path-based transient chunk directory на content-addressed versioned runtime cache; per-type-only batching на spatial-tile + material/type batches.

**Добавить:** benchmark harness, manifest, bounds/spatial index, lazy properties, Data Table/search, clipping/measurements, ortho/presets и multi-model scene registry.

Минимальный целевой flow:

```text
IFC fingerprint
  -> local conversion job once
  -> manifest + property DB + spatial hierarchy + precomputed geometry tiles/BVH
  -> reopen from cache
  -> load tree summaries
  -> stream visible/coarse tiles
  -> load details on selection
  -> evict tiles by RAM/VRAM budget
```

Это сохраняет максимум текущего кода и устраняет главные bottlenecks до перехода к cloud architecture.

### 12.2 Вариант 2: архитектура уровня Trimble Connect

```text
Upload/API
  -> immutable source object storage
  -> conversion queue
  -> IfcOpenShell workers
  -> versioned model manifest
       -> spatial/LOD geometry chunks in S3/MinIO
       -> PostgreSQL model/version/entity metadata
       -> Parquet property partitions
       -> optional search index
  -> API/auth/permissions
  -> browser client loads manifest, coarse visible geometry and lazy properties
  -> viewpoints/issues/BCF/version services
```

| Технология/подход | Задача | Почему нужна | Обязательность |
| --- | --- | --- | --- |
| React | Web UI composition | Полезен для panels/tables/collaboration, но не решает rendering | Желательна; конкретно React не обязательна |
| TypeScript | Contracts для model/viewer/API | Снижает риск в сложном web state/IPC | Обязательна для нового web frontend |
| Three.js | Rendering core | Текущий код и опыт переиспользуются | Обязательна в рекомендуемом evolutionary path |
| That Open Components | Готовые BIM UI/components | Использовать только для подтвержденных components | На будущее/точечно |
| Fragments | Client BIM runtime | На текущем real model legacy path упирался в WASM ceiling | Не нужна как primary runtime без нового benchmark |
| xeokit | Альтернативное BIM rendering core | Сильный кандидат, но замена Three.js потеряет текущую реализацию | Не нужна одновременно; оценить отдельным spike |
| web-ifc | Local browser IFC parse | Полезен для small/offline files, но не target large-model path | На будущее |
| IfcOpenShell | Server conversion и IFC semantics | Проверен проектом, schema-aware geometry/data APIs | Обязательна |
| Server conversion | Отделить authoring format от runtime | Убирает повторный parse на каждом клиенте | Обязательна |
| FastAPI | Model/property/view/issue API | Хорошо сочетается с Python/IfcOpenShell | Обязательна, если выбран Python backend |
| Node.js | Отдельный JS backend | Дублирует FastAPI без конкретной нужды | Не нужна в первой версии |
| Worker queue | Долгие conversion jobs/retries | Конвертация не должна жить в HTTP request | Обязательна |
| Redis | Queue broker, locks, short-lived progress | Нужен при нескольких workers | Желательна |
| PostgreSQL | Projects, users, models, versions, issues, permissions | Транзакционные связи и audit | Обязательна |
| Parquet | Columnar property partitions | Дешевое хранение и scans больших таблиц | Желательна |
| DuckDB | Conversion QA/analytics над Parquet | Embedded query без отдельного cluster | Желательна |
| Elasticsearch/OpenSearch | Full-text/faceted search at enterprise scale | Добавлять только после измерения PostgreSQL limits | На будущее |
| S3 или MinIO | Immutable source/runtime chunks/screenshots | Range/object delivery и versioning | Обязательна; выбрать один API-compatible storage |
| Web Workers | Decode/decompress/BVH tasks вне UI thread | Защищает browser responsiveness | Обязательна |
| WASM | Быстрый codec/math, не обязательный IFC parser | Только для измеренного hot path | Желательна/по benchmark |
| Geometry batching | Ограничить draw calls | Уже доказано текущим Viewer | Обязательна |
| Instancing | Повторяющиеся representation geometry | Снижает VRAM, если identity mapping сохранен | Желательна |
| BVH | Picking, clipping, bounds queries | Raw triangle raycast не масштабируется | Обязательна |
| Spatial index | Tile selection/culling/query | Основа demand loading и federation | Обязательна |
| LOD | Frame/VRAM budgets для огромных сцен | Не все triangles нужны на расстоянии | Желательна, обязательна для >1 GB target |
| Lazy properties | Не загружать миллионы values upfront | Убирает monolithic JSON | Обязательна |
| Progressive geometry | First pixel/interactive before full data | Критично для UX | Обязательна |
| Model cache | Повторное открытие без conversion | Критично для стоимости/UX | Обязательна |

## 13. Migration Options

### Выбранный вариант: C. Существенный рефакторинг

Viewer UI и пользовательские контракты можно сохранить, но data plane требует существенного рефакторинга. Вариант B был бы достаточен для локального MVP до 200-500 MB, однако цель «уровень Trimble Connect», federation и >500 MB требует persistent runtime, indexes и backend conversion, то есть затрагивает основное ядро загрузки данных.

### Стоимость и риск

Оценка ниже - порядок величины для команды 2-3 инженера, не календарное обязательство.

| Опция | Состав | Оценка | Риск потери функций |
| --- | --- | --- | --- |
| 1. Stabilize current | Benchmark, explicit dependency, BVH, tree model, buffer fixes, local geometry cache | 6-10 engineer-weeks | Низкий; IPC/selection/Excel сохраняются |
| 2. Local scalable core | Runtime package, property store, spatial chunks, Data Table, clipping, multi-model | 4-7 engineer-months | Средний; нужны compatibility tests для entity IDs/selection |
| 3. Cloud collaboration platform | Upload/storage/queue/API/auth/versions/views/BCF plus web frontend | 10-18 engineer-months до robust platform foundation | Высокий scope risk, но не требует выбрасывать IFC processing/Excel code |
| 4. Полная замена на чужой viewer core | xeokit/другой engine + новая интеграция | Сначала 2-4 week spike, затем неизвестно | Высокий риск regressions и vendor/API constraints |

Снижение migration risk:

- заморозить IPC и entity-selection contract как acceptance API;
- генерировать новый runtime параллельно текущему path;
- сравнивать counts, bounds, selected IDs, Psets и screenshots на одном corpus;
- включать новый loader feature flag/model by model;
- не удалять legacy/current loader до прохождения performance и semantic gates.

## 14. Development Roadmap

| ID | Задача | Результат | Приоритет | Сложность | Зависимости |
| --- | --- | --- | --- | --- | --- |
| E0-01 | Benchmark corpus и harness | Reproducible E2E/RSS/GPU baselines | P0 | M | Реальные IFC, test hardware |
| E0-02 | Зафиксировать runtime versions/direct NumPy dependency | Воспроизводимый build | P0 | S | Нет |
| E0-03 | Geometry failure report | Список пропущенных entities/errors | P1 | S | IfcOpenShell iterator |
| E0-04 | Origin rebasing spike | Доказанная precision на georeferenced models | P1 | M | Corpus |
| E0-05 | Explicit renderer lifecycle test | Нет роста RSS/GPU после reload | P1 | M | Harness |
| E1-01 | Ortho/perspective и standard views | Базовая camera parity | P1 | S | Нет |
| E1-02 | BVH picking | p95 click/Fit selected budget | P1 | M | Benchmark |
| E1-03 | Lazy `QAbstractItemModel` tree | Быстрый tree startup/filter | P1 | M | Structure index API |
| E1-04 | Schema-aware property extraction | QTO/material/type/classification data | P1 | L | IfcOpenShell data pass |
| E1-05 | Clipping plane MVP | Один plane, saveable state | P1 | M | Scene contracts |
| E1-06 | Distance/point measurement MVP | Measured values with units | P1 | M | BVH/snapping |
| E1-07 | Virtualized Data Table + 3D sync | Indexed browse/select | P1 | L | Property store |
| E2-01 | Versioned runtime manifest | Stable model artifact contract | P0 | L | E0-01 |
| E2-02 | Persistent geometry cache | Warm reopen without tessellation | P0 | L | E2-01 |
| E2-03 | Spatial tiling/index | View/storey/region chunks | P0 | XL | E2-01 |
| E2-04 | Precomputed normals/material table | Нет final main-thread normals; IFC appearance | P1 | L | Conversion pipeline |
| E2-05 | Worker decode/pre-sized upload | Нет typed-array copy stalls | P1 | L | Runtime chunks |
| E2-06 | RAM/VRAM tile budget + eviction | Predictable large-model memory | P1 | L | Spatial tiling |
| E2-07 | LOD/instancing spikes | Решение на измеренных данных | P2 | L | Runtime corpus |
| E3-01 | Multi-model scene registry | Concurrent IFC/model visibility | P1 | XL | Runtime package |
| E3-02 | Model transforms/alignment | Federated coordinate workflow | P1 | L | E3-01, origin model |
| E3-03 | Search/filter rule engine | Composable predicates, saved sets | P1 | L | Property store/Data Table |
| E3-04 | Colorization/legend | By property/class/storey/system | P2 | M | Rule engine |
| E3-05 | Views/viewpoints/screenshots | Persistent camera/visibility/clipping | P2 | L | Stable scene state |
| E3-06 | Version diff | Added/removed/changed entities | P2 | XL | Immutable versions |
| E4-01 | In-view edit session | Transactional staged property edits | P2 | XL | Schema-aware properties |
| E4-02 | Validation + atomic save | Safe IFC output and audit report | P2 | L | E4-01, existing Excel rules |
| E5-01 | Backend upload/storage/queue | Shared conversion service | P2 | XL | Runtime spec stable |
| E5-02 | Auth/projects/permissions/activity | Enterprise CDE foundation | P3 | XL | Backend |
| E5-03 | BCF 3.0 issues/comments/assignees | Coordination workflow | P2 | XL | Views, users, versions |
| E5-04 | Monitoring/quotas/cache policy | Operable multi-user platform | P3 | L | Backend production |

## 15. Final Recommendation

Не следует выбрасывать текущий Viewer. Уже реализованы трудные и полезные части: process isolation, full-model IfcOpenShell extraction, binary chunks, type batching, entity range mapping, selection/visibility state, large-tree safeguards, Excel identity contract и тестовый фундамент.

Не следует и продолжать наращивать функции поверх текущего data plane без изменения основы. Model-wide table, search, federation, versions и collaboration на monolithic JSON/source-IFC runtime приведут к повторным дорогим обходам и новым копиям данных. Сначала нужен versioned runtime и indexes, затем функции.

Рекомендация: **эволюционный существенный рефакторинг (вариант C)**.

1. Короткий горизонт: измерить, стабилизировать и добавить local persistent cache/BVH/lazy tree.
2. Средний горизонт: заменить runtime data plane на spatial geometry package + indexed lazy properties, сохранив Qt/IPC/Three/IfcOpenShell.
3. Длинный горизонт: если действительно нужна командная работа уровня Trimble Connect, вынести conversion/storage/version/view/BCF services в backend и добавить web client; не смешивать этот enterprise scope с локальным Viewer MVP.

### Итоговые оценки

**Current Viewer Readiness: 7/10**  
Базовый просмотр, дерево, details, selection, visibility, Excel workflow и process isolation работают; suite `71 passed`. Не хватает ключевых BIM tools и data workflows.

**Large IFC Readiness: 5/10**  
Есть важное подтверждение на одной 388 MB модели и грамотное batching/streaming начало, но нет полного benchmark/RSS budgets, persistent geometry cache, BVH, LOD и demand loading.

**Trimble Connect Feature Parity: 4/10**  
Совпадают базовая навигация, selection, visibility и часть properties. Data Table, search, measurements, clipping, federation, views, BCF, versions и collaboration отсутствуют.

**Architecture Scalability: 5/10**  

Roadmap reference: [docs/audit/VIEWER_7_10_ROADMAP.md](./audit/VIEWER_7_10_ROADMAP.md).
Process isolation, C++ threads, binary transport и batching масштабируются лучше прототипа. Source IFC runtime, двойной parse, monolithic property JSON, full-load geometry и отсутствие spatial indexes ограничивают следующий порядок размера.
