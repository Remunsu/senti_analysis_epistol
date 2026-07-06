import os
from dataclasses import dataclass
from pathlib import Path
from typing import Callable


SENTIMENT_REPOSITORY = "mark-y/rubert-base-cased-russian-sentiment"
GLINER_REPOSITORY = "urchade/gliner_multi-v2.1"
GLINER_TOKENIZER_REPOSITORY = "microsoft/mdeberta-v3-base"
TOKENIZER_FILES = ("tokenizer.json", "spm.model", "vocab.txt")
MODEL_WEIGHTS = (
    "model.safetensors",
    "model-*.safetensors",
    "pytorch_model.bin",
    "pytorch_model-*.bin",
)
SENTIMENT_DOWNLOAD_FILES = (
    "config.json",
    "model.safetensors",
    "model.safetensors.index.json",
    "model-*.safetensors",
    "pytorch_model.bin",
    "pytorch_model.bin.index.json",
    "pytorch_model-*.bin",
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
    "tokenizer_config.json",
    "tokenizer.json",
    "special_tokens_map.json",
    "spm.model",
)

ProgressCallback = Callable[[str], None]


@dataclass(frozen=True)
class ModelPaths:
    sentiment: Path
    gliner: Path
    cache: Path


def get_model_paths(app_data_dir: Path) -> ModelPaths:
    models_dir = app_data_dir / "models"

    return ModelPaths(
        sentiment=models_dir / "rubert-base-cased-russian-sentiment",
        gliner=models_dir / "gliner_multi-v2.1",
        cache=models_dir / ".cache",
    )


def configure_model_environment(app_data_dir: Path) -> ModelPaths:
    paths = get_model_paths(app_data_dir)
    paths.cache.mkdir(parents=True, exist_ok=True)
    os.environ["SENTIMENT_MODEL_PATH"] = str(paths.sentiment)
    os.environ["RECIPIENT_GLINER_MODEL_PATH"] = str(paths.gliner)
    os.environ["HF_HOME"] = str(paths.cache)

    return paths


def models_are_ready(paths: ModelPaths) -> bool:
    return sentiment_model_is_ready(paths.sentiment) and gliner_model_is_ready(paths.gliner)


def sentiment_model_is_ready(path: Path) -> bool:
    return (
        (path / "config.json").is_file()
        and has_model_weights(path)
        and has_tokenizer(path)
    )


def gliner_model_is_ready(path: Path) -> bool:
    has_config = (path / "gliner_config.json").is_file() or (path / "config.json").is_file()

    return has_config and has_model_weights(path) and has_tokenizer(path)


def has_model_weights(path: Path) -> bool:
    return any(any(path.glob(pattern)) for pattern in MODEL_WEIGHTS)


def has_tokenizer(path: Path) -> bool:
    return any((path / file_name).is_file() for file_name in TOKENIZER_FILES)


def ensure_models(paths: ModelPaths, progress: ProgressCallback | None = None) -> None:
    progress = progress or (lambda message: None)
    token = os.getenv("HF_TOKEN") or None

    from huggingface_hub import snapshot_download

    if not sentiment_model_is_ready(paths.sentiment):
        progress("Скачивание модели анализа тональности...")
        paths.sentiment.mkdir(parents=True, exist_ok=True)
        snapshot_download(
            repo_id=SENTIMENT_REPOSITORY,
            local_dir=paths.sentiment,
            token=token,
            allow_patterns=list(SENTIMENT_DOWNLOAD_FILES),
        )

    if not sentiment_model_is_ready(paths.sentiment):
        raise RuntimeError("Модель анализа тональности скачана не полностью")

    if not gliner_model_files_are_ready(paths.gliner):
        progress("Скачивание модели распознавания адресатов...")
        paths.gliner.mkdir(parents=True, exist_ok=True)
        snapshot_download(
            repo_id=GLINER_REPOSITORY,
            local_dir=paths.gliner,
            token=token,
            allow_patterns=list(GLINER_DOWNLOAD_FILES),
        )

    if not has_tokenizer(paths.gliner):
        progress("Скачивание tokenizer для модели адресатов...")
        from transformers import AutoTokenizer

        tokenizer = AutoTokenizer.from_pretrained(
            GLINER_TOKENIZER_REPOSITORY,
            cache_dir=paths.cache,
            token=token,
        )
        tokenizer.save_pretrained(paths.gliner)

    if not gliner_model_is_ready(paths.gliner):
        raise RuntimeError("Модель распознавания адресатов скачана не полностью")

    progress("Модели готовы")


def gliner_model_files_are_ready(path: Path) -> bool:
    has_config = (path / "gliner_config.json").is_file() or (path / "config.json").is_file()

    return has_config and has_model_weights(path)
