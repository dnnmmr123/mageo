# mageo

CLI-инструмент на Python для извлечения, проверки, фильтрации, обратного геокодирования и экспорта геоданных из фотографий и медиафайлов.

## Состав проекта

```text
mageo/
├── main.py          # CLI-интерфейс, обход файлов, фильтры, вывод и экспорт
├── extractor.py     # Каскад источников (Pillow + pillow-heif, ExifRead, exiftool, XMP/текст)
├── geocoder.py      # Nominatim + кеш, гаверсинус, bounding box, фильтры и дубликаты
├── exporters.py     # Экспорт в GeoJSON, KML, CSV, GPX и сводная статистика
├── requirements.txt # Зависимости Python
└── README.md        # Документация
```

## Установка

```bash
python -m venv .venv
source .venv/bin/activate  # Windows: .venv\Scripts\activate
pip install -r requirements.txt
```

Опционально для RAW, видео и сложных контейнеров установите системный `exiftool` и убедитесь, что он доступен в `PATH`.

## Примеры использования

Базовое сканирование папки со сводкой и границами охвата:

```bash
python main.py ./photos --summary
```

Только снимки с GPS и обратное геокодирование с кешем:

```bash
python main.py ./photos --only-gps --reverse --cache-file .mageo_geocode_cache.json
```

Фильтрация по диапазону дат и радиусу от точки:

```bash
python main.py ./photos --from-date 2026-01-01 --to-date 2026-12-31 --near 41.3111,69.2797 --radius-km 5
```

Поиск дубликатов координат (допуск 15 м):

```bash
python main.py ./photos --duplicates --dup-tolerance-m 15 --duplicates-only --json > duplicates.json
```

Экспорт в форматы карт и таблиц:

```bash
python main.py ./photos --only-gps --geojson out/points.geojson --kml out/points.kml --gpx out/track.gpx --csv out/report.csv
```

## Ограничения

* Поддержка `.heic`/`.heif` зависит от `pillow-heif` и системных кодеков.
* Мессенджеры и соцсети часто удаляют EXIF при сжатии, поэтому для анализа лучше использовать оригиналы файлов.
* При использовании `--reverse` соблюдайте лимиты запросов Nominatim и храните локальный кеш.
