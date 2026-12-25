"""Build step: downloads model packages from the k2-fsa releases and unpacks what is needed.

The files inside are checked, not the package: the project packs its archives anew now and then under the same name, and
the same model then has another checksum outside. What is not exactly the known file never gets into the image.
"""

import hashlib
import sys
import tarfile
import time
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

BASE = "https://github.com/k2-fsa/sherpa-onnx/releases/download/"


def fetch(package: str, files: dict[str, str], target: Path, attempts: int = 4) -> str:
    """One pass from the network to the disk; bzip2 is slow and cannot jump."""
    target.mkdir(parents=True, exist_ok=True)
    for attempt in range(1, attempts + 1):
        try:
            missing = dict(files)
            with urllib.request.urlopen(f"{BASE}{package}.tar.bz2", timeout=300) as answer, tarfile.open(fileobj=answer, mode="r|bz2") as archive:
                for member in archive:
                    name = member.name.rsplit("/", 1)[-1]
                    if not member.isfile() or name not in missing:
                        continue
                    digest, source = hashlib.sha256(), archive.extractfile(member)
                    with open(target / name, "wb") as out:
                        while block := source.read(1 << 20):
                            digest.update(block)
                            out.write(block)
                    if digest.hexdigest() != missing.pop(name):
                        raise ValueError(f"{name} is not the known file, its checksum is {digest.hexdigest()}")
                    if not missing:
                        break
            if missing:
                raise ValueError(f"not in the package: {', '.join(missing)}")
            return f"{package}: {len(files)} files"
        except Exception as exc:  # noqa: BLE001 - a broken line, a cut archive, a wrong file: all the same here
            print(f"{package}, attempt {attempt}: {exc}", flush=True)
            for name in files:
                (target / name).unlink(missing_ok=True)
            if attempt == attempts:
                raise
            time.sleep(5 * attempt)
    raise AssertionError


# Dii and Miro (OpenVoiceOS): CC BY-NC-SA 4.0. GLaDOS (systemofapwne): trained on game audio.
# voice -> checksum of the model, checksum of its settings
PIPER = {
    "de_DE-dii-high": ("5c7651b27528698f4d2c2dee443fbe1f8765eef166daba85c147480ef143652a",
        "fa4031086c17a09b72ebb4f25257cea87129b593163d36b1e72fcae69758933d"),
    "de_DE-miro-high": ("498bd13123b6e909ed177b982cb99e5e04a9d510eb81ffaba5c643bce5f446aa",
        "fa4031086c17a09b72ebb4f25257cea87129b593163d36b1e72fcae69758933d"),
    "de_DE-glados-high": ("b76584d9e775fd6335b0c55a4415a03583508c7225bc7c28df9ec49afb393ec0",
        "74c9a4e648fd36d1f954f9b912783c7399c1bae93f061c749523e1a4d12a7589"),
    "de_DE-glados_turret-high": ("2e052faa527c995f35605f270cf353ce91d531279835bf029c2efdee469a6466",
        "94f3ab3a0435eebcd7240fc419a22408a5928878af1fe568f8a18b814373a06c"),
    "en_GB-dii-high": ("26cfaf32183f557c670e63a89746083fb9c3c74663940c341fa7d183976e1517",
        "92fde919f38e83b610fbda72b5dc84a5921b57ffd4f874f9d6c4e5a41c56f7bf"),
    "en_GB-miro-high": ("9167cbe5cc630160990932b1ea202541a17d4017a9a81f263fe6eab2d6768687",
        "92fde919f38e83b610fbda72b5dc84a5921b57ffd4f874f9d6c4e5a41c56f7bf"),
    "en_GB-southern_english_female-medium": ("a9c4f9084d69c2160b66612b0dad82f7e8307582df8743b54e23268c73ed1981",
        "6afbe9b563f82f12e6b262ddf2cdc654c5f9280de8dcbecc56caa2c902b7b038"),
    "en_US-hfc_female-medium": ("a8a935660c1d719e170312da2833f1e651ee29149b55087f89be7b44c3dfba52",
        "03f1fa0622b80463283592d97aca9f6e89aec345a5c56b7257723e0093c58b6c"),
    "en_US-amy-medium": ("fbaa8e36d8f26fe6f3ebb65cab461e629d8b37a5b7c5fb78fb64317db73e1c25",
        "95a23eb4d42909d38df73bb9ac7f45f597dbfcde2d1bf9526fdeaf5466977d77"),
    "en_US-kristin-medium": ("f9a5c375c70ddc33ccdb3969c76a4d7cc5255ac08119a312b0034a1d07041be6",
        "5681426d4aead22195de70531eeeeddb46493cfaffc5764b2ea3db73428b651c"),
    "en_US-ljspeech-high": ("fea8faae21240174e972568a004f1d7afb01a93dbc7b3a58c36ecdc1bae82e33",
        "7e1f4634af596d83cca997fb7a931ba80b70f8a316a2655ee69c55365e0ace14"),
}
# Supertonic 3 by Supertone, ten natural voices for 31 languages. Code MIT, model OpenRAIL-M.
SUPERTONIC = "sherpa-onnx-supertonic-3-tts-int8-2026-05-11"
SUPERTONIC_FILES = {
    "LICENSE": "0dfe0d0ba84416fe3879d9a34f4909d8d0137c78d1e95834177b0414ac096fa2",
    "duration_predictor.int8.onnx": "c3eb91414d5ff8a7a239b7fe9e34e7e2bf8a8140d8375ffb14718b1c639325db",
    "text_encoder.int8.onnx": "c7befd5ea8c3119769e8a6c1486c4edc6a3bc8365c67621c881bbb774b9902ff",
    "tts.json": "42078d3aef1cd43ab43021f3c54f47d2d75ceb4e75f627f118890128b06a0d09",
    "unicode_indexer.bin": "8402ca48e5189a8950138580b0fff64db6f072f24ac07cd54ba8b2fbb9883b30",
    "vector_estimator.int8.onnx": "20cd86fa5c6effedfda0e7cffe5b0569ca401c440a0c3a1d72bf39286c0db3fd",
    "vocoder.int8.onnx": "e923d60f53f95eb1ce235f1dc33ec56d9c057823c96fa6f8acf98f32b0da6152",
    "voice.bin": "67d5209b0ee8ce6c74105ffbe12fe6a7628aea3b4ba2fcb308a4a67938a93ce8",
}


def main(target: Path) -> None:
    jobs = [(f"tts-models/{SUPERTONIC}", SUPERTONIC_FILES, target / "supertonic")]
    for voice, (model, settings) in PIPER.items():
        jobs.append((f"tts-models/vits-piper-{voice}", {f"{voice}.onnx": model, f"{voice}.onnx.json": settings}, target))
    with ThreadPoolExecutor(3) as pool:
        for line in pool.map(lambda job: fetch(*job), jobs):
            print(line, flush=True)


if __name__ == "__main__":
    main(Path(sys.argv[1]))
