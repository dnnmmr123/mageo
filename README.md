# mageo

CLI-инструмент на Python для извлечения, проверки и экспорта геоданных из фотографий.

## Состав проекта

- `main.py` — CLI-интерфейс и сценарии запуска
- `extractor.py` — источники чтения (`pillow` + `pillow-heif`, `exifread`, `exiftool`, `xmp-text`) и нормализация
- `geocoder.py` — обратное геокодирование с кешированием, гаверсинус и bounding box
- `exporters.py` — экспорт в GeoJSON, KML, CSV, GPX и расчёт статистики

## Установка

```bash
pip install -r requirements.txt
```

Опционально для RAW/видео и сложных контейнеров установите системный `exiftool`.

## Примеры

```bash
python main.py ./photos --reverse --summary
python main.py ./photos --only-gps --geojson out.geojson --gpx track.gpx --csv out.csv
python main.py photo.heic --sources pillow,exiftool --json
```
