# Sentiment Analysis

Локальное приложение для загрузки TEI XML, просмотра документов, анализа тональности и построения графиков. Интерфейс написан на Vue, локальный API - на Django. Данные хранятся в SQLite, анализ выполняется во встроенной однопоточной очереди.

## Требования для запуска из исходников

- Python 3.12 или новее;
- Node.js 20.19 или новее, нужен только для сборки frontend;
- DjVuLibre с командой `ddjvu` в `PATH`, только если нужна загрузка DJVU.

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

RuBERT загружается при первом анализе, а GLiNER - при первом разборе русского письма. Поэтому отсутствие сети не блокирует запуск и просмотр уже загруженных документов. Загрузка повторяется при временной сетевой ошибке и возобновляется средствами Hugging Face. Версии моделей закреплены по commit SHA; загружаются только веса `safetensors`.

Для разработки модели можно скачать вручную:

```bash
cd backend

python - <<'PY'
from huggingface_hub import snapshot_download

snapshot_download(
    repo_id="mark-y/rubert-base-cased-russian-sentiment",
    revision="dac990a394c7b4b7e32ca21b87ab126410a12b88",
    local_dir="../models/rubert-base-cased-russian-sentiment",
    allow_patterns=["*.json", "*.txt", "*.model", "*.safetensors"],
)
snapshot_download(
    repo_id="urchade/gliner_multi-v2.1",
    revision="443d26d654e0324125a96bebd8e796c14ff2efe6",
    local_dir="../models/gliner_multi-v2.1",
    allow_patterns=["gliner_config.json", "model.safetensors"],
)
PY
```

Для полностью автономной работы GLiNER сохраните tokenizer в папку модели:

```bash
python - <<'PY'
from transformers import AutoTokenizer

AutoTokenizer.from_pretrained(
    "microsoft/mdeberta-v3-base",
    revision="a0484667b22365f84929a935b5e50a51f71f159d",
).save_pretrained(
    "../models/gliner_multi-v2.1"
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
2. перед изменением схемы сохраняет backup SQLite и применяет миграции;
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

В установленной Windows-версии программа и данные находятся внутри одного каталога:

```text
%LOCALAPPDATA%\Programs\SentimentAnalysis\
├─ SentimentAnalysis.exe
├─ _internal\
└─ data\
   ├─ database.sqlite3
   ├─ backups\
   ├─ media\
   ├─ models\
   └─ logs\application.log
```

Для резервной копии достаточно скопировать эту папку. Автоматически сохраняются пять последних копий базы перед миграциями.

## Сборка установщика Windows

Сборка выполняется в 64-битной Windows. Потребуются:

- Python 3.12, доступный через `py -3.12`;
- Node.js 20.19 или новее;
- Inno Setup 6.

Установщик предназначен для 64-битной Windows 10/11 и современных Windows Server.
Поддержка загрузки DJVU требует отдельно установленного DjVuLibre с командами `ddjvu` и `djvused` в `PATH`; загрузка XML, PDF и анализ тональности от него не зависят.

Из PowerShell в корне проекта выполните:

```powershell
powershell -ExecutionPolicy Bypass -File scripts\build_windows.ps1
```

Сценарий автоматически:

1. создаёт отдельное окружение `.build-venv`;
2. устанавливает CPU-версию PyTorch и остальные зависимости;
3. собирает Vue frontend;
4. формирует приложение через PyInstaller в режиме `onedir`;
5. запускает тесты и self-check собранного EXE;
6. проверяет цифровую подпись WebView2 bootstrapper;
7. создаёт установщик Inno Setup и SHA-256 файл.

Готовый файл появится здесь:

```text
installer-dist\SentimentAnalysisSetup-0.1.0.exe
installer-dist\SentimentAnalysisSetup-0.1.0.exe.sha256
```

Сборку также можно запустить на GitHub во вкладке **Actions**, выбрав workflow **Windows installer** и нажав **Run workflow**. Готовый установщик появится в разделе **Artifacts** выполненного задания. Для тега вида `v1.0.0` workflow автоматически создаёт постоянный GitHub Release с этой версией.

Чтобы проверить сборку без создания установщика:

```powershell
powershell -ExecutionPolicy Bypass -File scripts\build_windows.ps1 -SkipInstaller
```

Установщик добавляет Microsoft WebView2 Runtime через официальный bootstrapper. После установки приложение сразу открывает основной интерфейс; интернет потребуется только при первом использовании анализа или распознавания адресатов. При удалении установщик спрашивает, нужно ли удалить `data` вместе с базой, моделями и загруженными файлами.

Для подписи установщика добавьте в GitHub Secrets значения `WINDOWS_CERTIFICATE_BASE64` и `WINDOWS_CERTIFICATE_PASSWORD`. Без сертификата сборка продолжит работать, но Windows SmartScreen может показывать предупреждение.

При обычном запуске `manage.py` без launcher используется `backend/database.sqlite3` и `backend/media`. Путь можно переопределить переменной `APP_DATA_DIR`.
