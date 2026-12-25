"""Build step: downloads model packages from the k2-fsa releases and unpacks what is needed.

The files inside are checked, not the package: the project packs its archives anew now and then under the same name, and
the same model then has another checksum outside. What is not exactly the known file never gets into the image.
"""

import hashlib
import sys
import tarfile
import time
import urllib.request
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


# name -> package, files
MODELS = {
    "kroko": ("asr-models/sherpa-onnx-streaming-zipformer-de-kroko-2025-08-06", {
        "encoder.onnx": "6e83993d6967ec7a3498b055b7e85ace85b5d64d1b1e8773cb29a43a11f5edb5",
        "decoder.onnx": "94a29592b403c53fa2231b478637da1ab4abcef7f5e46e432098416a4a3ed562",
        "joiner.onnx": "28356bff070aea51ab1d725a3278e81d19f9300f860d3248a7014292264df15a",
        "tokens.txt": "86e8370994ff2c01149ba8c4f8709aa93cdc18914b27a717e291e96faf39a6eb",
    }),
    "parakeet": ("asr-models/sherpa-onnx-nemo-parakeet-tdt-0.6b-v3-int8", {
        "encoder.int8.onnx": "d3b34b1c10a55f1346d8d7d9ab20e162ecda65dc128c3eb46cc80580d5e126ec",
        "encoder.int8.weights": "20ae5418d9d0a91e0ebe711d1c308dc01b63995aa7e46da42ab2b4e53106e98f",
        "decoder.int8.onnx": "0222a86147299d4dee90edf95b6d13827edb42ad8b7c9cf0b2582f030937c0b5",
        "joiner.int8.onnx": "cbd02f3696e9944970111fb439d9c3fd365a80374565f13f2b9c7007d253fc98",
        "tokens.txt": "d58544679ea4bc6ac563d1f545eb7d474bd6cfa467f0a6e2c1dc1c7d37e3c35d",
    }),
    "voxlock": ("speech-enhancement-models/sherpa-onnx-voxlock", {
        "enroll.onnx": "5d06048c156bb8cd422d29848e6d38fb26a7b39f6f7fd92eccf2a6ed1ce003c6",
        "chunk.onnx": "f02a548fcbdc921b8ff22760bc2e69a86eb098e70016e0d77a49f99defc25571",
    }),
}


if __name__ == "__main__":
    package, wanted = MODELS[sys.argv[1]]
    print(fetch(package, wanted, Path(sys.argv[2]) / sys.argv[1]), flush=True)
