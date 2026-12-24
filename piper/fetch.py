"""Build step: downloads voices from the k2-fsa release, checks them and unpacks what the server needs."""

import hashlib
import io
import sys
import tarfile
import time
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

BASE = "https://github.com/k2-fsa/sherpa-onnx/releases/download/tts-models/"
PIPER = {
    "de_DE-dii-high": "64d46d39afb0f53a49871f5415259ffe474f443696148930b34a003612b69110",
    "de_DE-miro-high": "8226bb45d3684286981a55b3e0937e373f37673036a7eee27fc51def2d8c926d",
    "de_DE-glados-high": "77a041d0f7a0a6a27bf6e260aa5de0d17ad0772d46a815e83f0594bd498291f6",
    "de_DE-glados_turret-high": "00d404363d5ea825d5e6bdb9e7776424c300b4bfcba5c73a33e7a8baee6f1fa0",
    "en_GB-dii-high": "1cc07423996e0aadb19ac62a08c2f2760362dafb3b5598d2f301ca789edacf86",
    "en_GB-miro-high": "c42907615e1a95bb69a85674f9d7979eeb2352c40fe86a0ae84d5479149c03d1",
    "en_GB-southern_english_female-medium": "cea2dcbe8a8e2a44a4bab6824e10dc38fcd5cf84458e8b3f3e5be1c5fb804512",
    "en_US-hfc_female-medium": "3fffdceb0c65bd9415a085d09c3cb88cc82f9d74a6ca453f8ce7fc5eaee81ff8",
    "en_US-amy-medium": "9a5d1fc497f85e8022b785bff5f8105203b1e33099ee6265203efc70b0cb0264",
    "en_US-kristin-medium": "c2206f572df2956c50b1ae3367eebce3853c663e890cba8048cd62b1e4dbe6c7",
    "en_US-ljspeech-high": "00c6408d2409050312193b0d40ae07fde28af7d3d45a56efcc55440db516b935",
}
# Supertonic 3 by Supertone, ten natural voices for 31 languages. Code MIT, model OpenRAIL-M.
SUPERTONIC = "sherpa-onnx-supertonic-3-tts-int8-2026-05-11"
SUPERTONIC_SHA = "82fa96f91c4ef8abaae3a14a3f4153facf88bed821d1f7331cec2700f432c427"


def fetch(name: str, sha: str, target: Path, wanted) -> str:
    """Unpacks in one pass from front to back; bzip2 is slow and cannot jump."""
    for attempt in range(4):
        try:
            with urllib.request.urlopen(f"{BASE}{name}.tar.bz2", timeout=300) as answer:
                data = answer.read()
            if hashlib.sha256(data).hexdigest() != sha:
                raise OSError(f"{name}: checksum differs")
            break
        except OSError as exc:
            print(exc, flush=True)
            if attempt == 3:
                raise
            time.sleep(5 * (attempt + 1))
    written = 0
    with tarfile.open(fileobj=io.BytesIO(data), mode="r|bz2") as archive:
        for member in archive:
            file = member.name.rsplit("/", 1)[-1]
            if member.isfile() and wanted(file):
                (target / file).write_bytes(archive.extractfile(member).read())
                written += 1
    if written < 2:
        raise RuntimeError(f"{name}: files missing")
    return f"{name}: {written} files"


def main(target: Path) -> None:
    folder = target / "supertonic"
    folder.mkdir(exist_ok=True)
    jobs = [(SUPERTONIC, SUPERTONIC_SHA, folder, lambda file: file.endswith((".onnx", ".bin")) or file in ("tts.json", "LICENSE"))]
    for voice, sha in PIPER.items():
        jobs.append((f"vits-piper-{voice}", sha, target, {f"{voice}.onnx", f"{voice}.onnx.json"}.__contains__))
    with ThreadPoolExecutor(3) as pool:
        for line in pool.map(lambda job: fetch(*job), jobs):
            print(line, flush=True)


if __name__ == "__main__":
    main(Path(sys.argv[1]))
