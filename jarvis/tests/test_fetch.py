"""Model downloads of both images: the files count, not how they are packed."""

import hashlib
import importlib.util
import io
import tarfile
from pathlib import Path

import pytest

ROOT = Path(__file__).parents[2]


def packed(files: dict[str, bytes], mtime: int, level: int = 9) -> bytes:
    out = io.BytesIO()
    with tarfile.open(fileobj=out, mode="w:bz2", compresslevel=level) as archive:
        for name, data in files.items():
            info = tarfile.TarInfo(f"package/{name}")
            info.size, info.mtime = len(data), mtime
            archive.addfile(info, io.BytesIO(data))
    return out.getvalue()


@pytest.fixture(params=["jarvis", "piper"])
def module(request, monkeypatch):
    path = ROOT / request.param / "fetch.py"
    if not path.exists():
        pytest.skip("only in the repository")
    spec = importlib.util.spec_from_file_location(f"fetch_{request.param}", path)
    loaded = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(loaded)
    monkeypatch.setattr(loaded.time, "sleep", lambda s: None)
    return loaded


def serve(module, monkeypatch, *answers):
    left = list(answers)
    monkeypatch.setattr(module.urllib.request, "urlopen", lambda url, timeout: io.BytesIO(left.pop(0) if len(left) > 1 else left[0]))
    return left


MODEL = {"model.onnx": b"gewichte" * 5000, "tokens.txt": b"a b c", "extra.wav": b"x"}
WANTED = {name: hashlib.sha256(MODEL[name]).hexdigest() for name in ("model.onnx", "tokens.txt")}


def test_the_same_files_packed_anew_are_accepted(module, monkeypatch, tmp_path):
    one, two = packed(MODEL, 1), packed({**MODEL, "more.txt": b"new"}, 2)
    assert hashlib.sha256(one).digest() != hashlib.sha256(two).digest()
    for index, archive in enumerate((one, two)):
        serve(module, monkeypatch, archive)
        module.fetch("p", WANTED, tmp_path / str(index))
        assert sorted(f.name for f in (tmp_path / str(index)).iterdir()) == ["model.onnx", "tokens.txt"]


@pytest.mark.parametrize("files", [{**MODEL, "model.onnx": b"anders"}, {"tokens.txt": b"a b c"}])
def test_another_or_a_missing_file_stops_the_build_and_leaves_nothing(module, monkeypatch, tmp_path, files):
    serve(module, monkeypatch, packed(files, 1))
    with pytest.raises(ValueError):
        module.fetch("p", WANTED, tmp_path)
    assert not list(tmp_path.iterdir())


def test_a_cut_download_is_tried_again(module, monkeypatch, tmp_path):
    whole = packed(MODEL, 1)
    serve(module, monkeypatch, whole[: len(whole) // 2], whole)
    module.fetch("p", WANTED, tmp_path)
    assert (tmp_path / "model.onnx").read_bytes() == MODEL["model.onnx"]
