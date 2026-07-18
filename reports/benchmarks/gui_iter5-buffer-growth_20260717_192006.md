# Native viewer GUI benchmark — iter5-buffer-growth

Дата: 2026-07-17T19:04:00.083961+00:00 | git: efd9492 | Windows-10-10.0.26200-SP0 | CPU x16

| Модель | Режим | T1 окно, с | T2 структура, с | T7 дерево, с | T3 первый chunk, с | T6 модель целиком, с | Orbit FPS | Zoom FPS | Draw calls | Треуг. в кадре | Peak RSS, МБ |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| Кіпр_1_Р_АР_High.ifc | cold | 2.9 | 21.75 | 22.0 | None | None | None | None | None | None | 3126.5 |
| Кіпр_1_Р_АР_High.ifc | warm | 0.66 | 2.13 | 2.91 | None | None | None | None | None | None | 631.4 |
| Кіпр 1_КР_Р_150726.ifc | cold | 0.73 | 19.86 | 20.96 | None | None | None | None | None | None | 2171.9 |
| Кіпр 1_КР_Р_150726.ifc | warm | 0.61 | 2.96 | 4.4 | None | None | None | None | None | None | 980.2 |

T-метки — секунды от старта viewer-процесса. Orbit/Zoom FPS — синтетические пробы с полным render() на каждый кадр (idle-рендер по дизайну on-demand и в покое равен нулю). Cold — бенч-копия исходника (кэши пользователя не тронуты), warm — второй запуск той же копии.