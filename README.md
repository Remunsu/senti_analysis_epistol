# Sentiment Analysis

Локальное приложение для загрузки TEI XML, просмотра документов, анализа тональности и построения графиков. Интерфейс написан на Vue, локальный API - на Django. Данные хранятся в SQLite, анализ выполняется во встроенной однопоточной очереди.

## Требования для запуска из исходников

- Python 3.12 или новее;
- Node.js 20.19 или новее, нужен только для сборки frontend;
- DjVuLibre с командой `ddjvu` в `PATH`, только если нужна загрузка DJVU.

## Модели

Недостающие модели скачиваются автоматически по мере необходимости:

- анализ тональности: `mark-y/rubert-base-cased-russian-sentiment`;
- распознавание адресатов: `urchade/gliner_multi-v2.1`;
- tokenizer GLiNER: `microsoft/mdeberta-v3-base`.

Модели сохраняются рядом с остальными пользовательскими данными:

```text
data/models/
├─ rubert-base-cased-russian-sentiment/
└─ gliner_multi-v2.1/
```

Для собственной дообученной модели укажите путь в `backend/.env`:

```env
SENTIMENT_MODEL_PATH=/path/to/model
RECIPIENT_GLINER_MODEL_PATH=/path/to/gliner
```
