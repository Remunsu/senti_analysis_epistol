# Sentiment Analysis

Локальное приложение для загрузки TEI XML, просмотра документов, анализа тональности и построения графиков. Интерфейс написан на Vue, локальный API - на Django. Данные хранятся в SQLite, анализ выполняется во встроенной однопоточной очереди.

## Требования для запуска из исходников

- Python 3.12 или новее;
- Node.js 20.19 или новее, нужен только для сборки frontend;
- DjVuLibre с командой `ddjvu` в `PATH`, только если нужна загрузка DJVU.

PostgreSQL, Redis и отдельный `qcluster` не нужны.

## Установка

Создайте виртуальное окружение и установите Python-зависимости:

```bash
python -m venv backend/venv

# Linux
source backend/venv/bin/activate

# Windows PowerShell
backend\venv\Scripts\Activate.ps1

pip install -r backend/requirements.txt
```

Соберите frontend:

```bash
cd frontend
npm install
npm run build
cd ..
```

## Модели

Модели по умолчанию должны находиться в следующих папках:

```text
models/
├─ sentiment/
└─ gliner/
```

Их можно скачать из папки `backend`:

```bash
cd backend

python - <<'PY'
from huggingface_hub import snapshot_download

snapshot_download(
    repo_id="seara/rubert-base-cased-russian-sentiment",
    local_dir="../models/sentiment",
)
snapshot_download(
    repo_id="urchade/gliner_multi-v2.1",
    local_dir="../models/gliner",
)
PY
```

Для полностью автономной работы GLiNER сохраните tokenizer в папку модели:

```bash
python - <<'PY'
from transformers import AutoTokenizer

AutoTokenizer.from_pretrained("microsoft/mdeberta-v3-base").save_pretrained(
    "../models/gliner"
)
PY
```

Для собственной дообученной модели укажите путь в `backend/.env`:

```env
SENTIMENT_MODEL_PATH=/path/to/model
RECIPIENT_GLINER_MODEL_PATH=/path/to/gliner
```

## Запуск приложения

Из корня проекта:

```bash
python scripts/local_app.py
```

Launcher автоматически:

1. создает локальную SQLite-базу;
2. применяет миграции;
3. запускает Django через Waitress только на `127.0.0.1`;
4. открывает приложение в отдельном окне pywebview, а при отсутствии GTK/Qt - в обычном браузере;
5. помечает незавершенные после прошлого закрытия анализы как прерванные.

Чтобы всегда открывать приложение в браузере, используйте:

```bash
python scripts/local_app.py --browser
```

В браузерном режиме терминал должен оставаться открытым. Для остановки приложения нажмите `Ctrl+C`.

Для разработки с Vite можно использовать:

```bash
python scripts/dev.py
```

## Пользовательские данные

При запуске через `local_app.py` база, загруженные XML/PDF и служебные данные хранятся отдельно от программы:

- Windows: `%LOCALAPPDATA%\SentimentAnalysis`;
- Linux: `~/.local/share/SentimentAnalysis`;
- macOS: `~/Library/Application Support/SentimentAnalysis`.

Для резервной копии достаточно скопировать эту папку.

При обычном запуске `manage.py` без launcher используется `backend/database.sqlite3` и `backend/media`. Путь можно переопределить переменной `APP_DATA_DIR`.

## Необязательный PostgreSQL

SQLite используется по умолчанию. Для временного запуска со старой PostgreSQL-базой установите `psycopg` и добавьте в `backend/.env`:

```env
DB_ENGINE=postgresql
DB_NAME=
DB_USER=
DB_PASSWORD=
DB_HOST=localhost
DB_PORT=5432
```
