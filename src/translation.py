"""Optional local Russian-to-English query translation using Argos model weights."""

import argparse
from functools import lru_cache
import hashlib
import json
from pathlib import Path, PurePosixPath
import re
import shutil
import subprocess
import sys
from tempfile import TemporaryDirectory
from threading import Lock
from zipfile import ZipFile

from src.http import fetch_bytes
from src.runtime import PROJECT, project_python


MODEL_DIR = Path(__file__).resolve().parents[1] / ".models" / "ru-en"
MODEL_URL = "https://data.argosopentech.com/argospm/v1/translate-ru_en-1_0.argosmodel"
MODEL_SHA256 = "cfda9fc0b2164a525a9db96d8bfd8f20c15c366fef971462ac5abb29f3feba45"
MAX_ARCHIVE_BYTES = 110 * 1024 * 1024
RUSSIAN = re.compile(r"[а-яё]", re.IGNORECASE)
LOCK = Lock()


@lru_cache(maxsize=1)
def load_model():
    if not (MODEL_DIR / "sentencepiece.model").is_file() or not (MODEL_DIR / "model" / "model.bin").is_file():
        return None
    try:
        from ctranslate2 import Translator
        from sentencepiece import SentencePieceProcessor

        return (
            SentencePieceProcessor(model_file=str(MODEL_DIR / "sentencepiece.model")),
            Translator(str(MODEL_DIR / "model"), device="cpu", intra_threads=2, inter_threads=1),
        )
    except (ImportError, OSError, RuntimeError, ValueError):
        return None


@lru_cache(maxsize=256)
def english_topic(topic):
    if not RUSSIAN.search(topic) or len(topic) > 250:
        return None
    result = translate_here(topic)
    if result is not None or not (MODEL_DIR / "model" / "model.bin").is_file():
        return result
    python = project_python()
    if python is None:
        return None
    try:
        process = subprocess.run(
            [str(python), "-m", "src.translation", "--translate"],
            cwd=PROJECT, input=json.dumps(topic), encoding="utf-8",
            capture_output=True, timeout=15, check=True,
        )
        return json.loads(process.stdout)
    except (OSError, ValueError, subprocess.SubprocessError):
        return None


def translate_here(topic):
    with LOCK:
        model = load_model()
        if model is None:
            return None
        tokenizer, translator = model
        try:
            expanded = re.sub(r"\bооп\b", "объектно-ориентированное программирование", topic, flags=re.IGNORECASE)
            tokens = tokenizer.encode(expanded, out_type=str)
            if not 0 < len(tokens) <= 128:
                return None
            translated = translator.translate_batch([tokens], beam_size=2, max_decoding_length=128)
            text = tokenizer.decode(translated[0].hypotheses[0]).strip()
        except (RuntimeError, ValueError, IndexError):
            return None
    if text.casefold() == topic.strip().casefold() or not re.search(r"[a-z]", text, re.IGNORECASE):
        return None
    return text


def install_model(archive_path, destination):
    digest = hashlib.sha256()
    with archive_path.open("rb") as archive_file:
        size = 0
        while chunk := archive_file.read(1024 * 1024):
            size += len(chunk)
            if size > MAX_ARCHIVE_BYTES:
                raise ValueError("Translation model package is larger than expected.")
            digest.update(chunk)
    if digest.hexdigest() != MODEL_SHA256:
        raise ValueError("Translation model package checksum did not match.")

    with ZipFile(archive_path) as archive, TemporaryDirectory(dir=destination.parent) as temp:
        members = {PurePosixPath(info.filename): info for info in archive.infolist()}
        tokenizer = next(path for path in members if path.name == "sentencepiece.model")
        prefix = tokenizer.parent
        paths = {tokenizer: Path("sentencepiece.model")}
        for path, info in members.items():
            if path.parent == prefix / "model" and not info.is_dir():
                paths[path] = Path("model") / path.name
        if Path("model/model.bin") not in paths.values():
            raise ValueError("Incomplete translation model package.")

        target = Path(temp) / "ru-en"
        (target / "model").mkdir(parents=True)
        for part, local in paths.items():
            with archive.open(members[part]) as source, (target / local).open("wb") as output:
                shutil.copyfileobj(source, output)
        target.rename(destination)


def main():
    parser = argparse.ArgumentParser(description="Install the optional local Russian-to-English model.")
    parser.add_argument("--archive", type=Path, help="Use a previously downloaded official .argosmodel file.")
    parser.add_argument("--translate", action="store_true", help=argparse.SUPPRESS)
    args = parser.parse_args()
    if args.translate:
        print(json.dumps(translate_here(json.load(sys.stdin))))
        return
    if MODEL_DIR.is_dir():
        if load_model() is None:
            raise SystemExit("Local translation model or its dependencies could not be loaded.")
        print(f"Translation model already installed: {MODEL_DIR}")
        return
    MODEL_DIR.parent.mkdir(parents=True, exist_ok=True)
    if args.archive:
        install_model(args.archive, MODEL_DIR)
    else:
        with TemporaryDirectory(dir=MODEL_DIR.parent) as temp:
            path = Path(temp) / "translation.argosmodel"
            data, _, _ = fetch_bytes(MODEL_URL, "Argos model", max_bytes=MAX_ARCHIVE_BYTES)
            path.write_bytes(data)
            install_model(path, MODEL_DIR)
    if load_model() is None:
        raise SystemExit("Model installed but the translation dependencies are unavailable.")
    print(f"Translation model installed: {MODEL_DIR}")


if __name__ == "__main__":
    main()
