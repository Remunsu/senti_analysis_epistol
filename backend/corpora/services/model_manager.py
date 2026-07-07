import logging
import os
from pathlib import Path
import shutil
import threading
import time


logger = logging.getLogger(__name__)

SENTIMENT_REPOSITORY = "mark-y/rubert-base-cased-russian-sentiment"
SENTIMENT_REVISION = "dac990a394c7b4b7e32ca21b87ab126410a12b88"
GLINER_REPOSITORY = "urchade/gliner_multi-v2.1"
GLINER_REVISION = "443d26d654e0324125a96bebd8e796c14ff2efe6"
GLINER_TOKENIZER_REPOSITORY = "microsoft/mdeberta-v3-base"
GLINER_TOKENIZER_REVISION = "a0484667b22365f84929a935b5e50a51f71f159d"

TOKENIZER_FILES = ("tokenizer.json", "spm.model", "vocab.txt")
MODEL_WEIGHTS = ("model.safetensors", "model-*.safetensors")
MIN_MODEL_WEIGHT_SIZE = 10 * 1024 * 1024
SENTIMENT_REQUIRED_SPACE = 2 * 1024 * 1024 * 1024
GLINER_REQUIRED_SPACE = 3 * 1024 * 1024 * 1024
DOWNLOAD_ATTEMPTS = 5

SENTIMENT_DOWNLOAD_FILES = (
    "config.json",
    "model.safetensors",
    "model.safetensors.index.json",
    "model-*.safetensors",
    "tokenizer_config.json",
    "tokenizer.json",
    "special_tokens_map.json",
    "added_tokens.json",
    "vocab.txt",
    "merges.txt",
    "spm.model",
)
GLINER_DOWNLOAD_FILES = (
    "gliner_config.json",
    "config.json",
    "model.safetensors",
)

sentiment_download_lock = threading.Lock()
gliner_download_lock = threading.Lock()


def ensure_sentiment_model(model_path: Path) -> Path:
    model_path = Path(model_path)
    ready_path = find_model_path(model_path, sentiment_model_is_ready)

    if ready_path:
        return ready_path

    with sentiment_download_lock:
        ready_path = find_model_path(model_path, sentiment_model_is_ready)

        if ready_path:
            return ready_path

        ensure_free_space(model_path, SENTIMENT_REQUIRED_SPACE)
        model_path.mkdir(parents=True, exist_ok=True)
        download_snapshot(
            repository=SENTIMENT_REPOSITORY,
            revision=SENTIMENT_REVISION,
            destination=model_path,
            allow_patterns=SENTIMENT_DOWNLOAD_FILES,
            readiness_check=sentiment_model_is_ready,
        )

        if not sentiment_model_is_ready(model_path):
            raise RuntimeError("Модель анализа тональности скачана не полностью")

    return model_path


def ensure_gliner_model(model_path: Path) -> Path:
    model_path = Path(model_path)
    ready_path = find_model_path(model_path, gliner_model_is_ready)

    if ready_path:
        return ready_path

    with gliner_download_lock:
        ready_path = find_model_path(model_path, gliner_model_is_ready)

        if ready_path:
            return ready_path

        model_files_path = find_model_path(model_path, gliner_model_files_are_ready)
        destination = model_files_path or model_path
        ensure_free_space(destination, GLINER_REQUIRED_SPACE)
        destination.mkdir(parents=True, exist_ok=True)

        if not gliner_model_files_are_ready(destination):
            download_snapshot(
                repository=GLINER_REPOSITORY,
                revision=GLINER_REVISION,
                destination=destination,
                allow_patterns=GLINER_DOWNLOAD_FILES,
                readiness_check=gliner_model_files_are_ready,
            )

        if not has_tokenizer(destination):
            download_gliner_tokenizer(destination)

        if not gliner_model_is_ready(destination):
            raise RuntimeError("Модель распознавания адресатов скачана не полностью")

    return destination


def download_snapshot(
    repository,
    revision,
    destination,
    allow_patterns,
    readiness_check=None,
):
    configure_huggingface_environment(destination.parent)
    from huggingface_hub import snapshot_download

    def download():
        snapshot_download(
            repo_id=repository,
            revision=revision,
            local_dir=destination,
            token=os.getenv("HF_TOKEN") or None,
            allow_patterns=list(allow_patterns),
            max_workers=1,
        )

        if readiness_check and not readiness_check(destination):
            raise RuntimeError(
                f"Hugging Face вернул неполную локальную копию {repository}"
            )

    run_with_retries(download, repository)


def download_gliner_tokenizer(destination):
    configure_huggingface_environment(destination.parent)
    from transformers import AutoTokenizer

    def download():
        tokenizer = AutoTokenizer.from_pretrained(
            GLINER_TOKENIZER_REPOSITORY,
            revision=GLINER_TOKENIZER_REVISION,
            cache_dir=destination.parent / ".cache",
            token=os.getenv("HF_TOKEN") or None,
        )
        tokenizer.save_pretrained(destination)

    run_with_retries(download, GLINER_TOKENIZER_REPOSITORY)


def run_with_retries(callback, resource_name):
    last_error = None

    for attempt in range(1, DOWNLOAD_ATTEMPTS + 1):
        try:
            callback()
            return
        except Exception as error:
            last_error = error
            logger.warning(
                "Model download attempt %s/%s failed for %s",
                attempt,
                DOWNLOAD_ATTEMPTS,
                resource_name,
                exc_info=True,
            )
            if attempt < DOWNLOAD_ATTEMPTS:
                time.sleep(attempt * 2)

    raise RuntimeError(
        f"Не удалось скачать модель {resource_name}: {last_error}"
    ) from last_error


def configure_huggingface_environment(models_dir):
    cache_dir = Path(models_dir) / ".cache"
    cache_dir.mkdir(parents=True, exist_ok=True)
    os.environ["HF_HOME"] = str(cache_dir)
    os.environ["HF_HUB_DISABLE_XET"] = "1"
    os.environ.setdefault("HF_HUB_DOWNLOAD_TIMEOUT", "300")
    os.environ.setdefault("HF_HUB_ETAG_TIMEOUT", "30")


def ensure_free_space(path, required_bytes):
    existing_parent = next(
        (parent for parent in (path, *path.parents) if parent.exists()),
        None,
    )

    if existing_parent is None:
        return

    free_bytes = shutil.disk_usage(existing_parent).free

    if free_bytes < required_bytes:
        required_gb = required_bytes / (1024 ** 3)
        free_gb = free_bytes / (1024 ** 3)
        raise RuntimeError(
            f"Недостаточно места для модели: требуется не менее {required_gb:.1f} ГБ, "
            f"доступно {free_gb:.1f} ГБ"
        )


def sentiment_model_is_ready(path):
    path = Path(path)
    return (
        (path / "config.json").is_file()
        and has_model_weights(path)
        and has_tokenizer(path)
    )


def gliner_model_is_ready(path):
    path = Path(path)
    return gliner_model_files_are_ready(path) and has_tokenizer(path)


def gliner_model_files_are_ready(path):
    path = Path(path)
    has_config = (path / "gliner_config.json").is_file() or (path / "config.json").is_file()
    return has_config and has_model_weights(path)


def has_model_weights(path):
    for pattern in MODEL_WEIGHTS:
        for weight_path in Path(path).glob(pattern):
            if weight_path.stat().st_size >= MIN_MODEL_WEIGHT_SIZE:
                return True

    return False


def has_tokenizer(path):
    return any((Path(path) / file_name).is_file() for file_name in TOKENIZER_FILES)


def find_model_path(path, readiness_check):
    path = Path(path)

    if readiness_check(path):
        return path

    snapshots_path = path / "snapshots"

    if not snapshots_path.is_dir():
        return None

    ref_path = path / "refs" / "main"

    if ref_path.is_file():
        referenced_path = snapshots_path / ref_path.read_text(encoding="utf-8").strip()

        if readiness_check(referenced_path):
            return referenced_path

    ready_snapshots = [
        snapshot_path
        for snapshot_path in snapshots_path.iterdir()
        if snapshot_path.is_dir() and readiness_check(snapshot_path)
    ]

    if not ready_snapshots:
        return None

    return max(ready_snapshots, key=lambda snapshot_path: snapshot_path.stat().st_mtime)
