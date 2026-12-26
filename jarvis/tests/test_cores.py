"""The recognition works on all cores it is given, and says so when there are few."""

import threading
import time
from concurrent.futures import ThreadPoolExecutor

import numpy as np
import pytest

from jarvis import cores as cores_module
from jarvis.voice.kroko import Kroko


@pytest.mark.parametrize("quota, expected", [("max 100000", 8), ("200000 100000", 2), ("150000 100000", 2), ("50000 100000", 1),
                                             ("1600000 100000", 8), ("rubbish", 8), (None, 8)])
def test_the_limit_of_the_container_counts(tmp_path, monkeypatch, quota, expected):
    monkeypatch.setattr(cores_module.os, "sched_getaffinity", lambda _: set(range(8)), raising=False)
    monkeypatch.setattr(cores_module, "QUOTA", tmp_path / "cpu.max")
    if quota:
        (tmp_path / "cpu.max").write_text(quota)
    assert cores_module.cores() == expected


def test_hyperthreads_are_no_cores_of_their_own(tmp_path, monkeypatch):
    """The i7-4770K: eight threads on four cores."""
    monkeypatch.setattr(cores_module.os, "sched_getaffinity", lambda _: set(range(8)), raising=False)
    monkeypatch.setattr(cores_module, "QUOTA", tmp_path / "cpu.max")
    monkeypatch.setattr(cores_module, "TOPOLOGY", tmp_path)
    assert cores_module.real_cores() == 8, "nothing to read"
    for number in range(8):
        (tmp_path / f"cpu{number}" / "topology").mkdir(parents=True)
        (tmp_path / f"cpu{number}" / "topology" / "thread_siblings_list").write_text(f"{number % 4},{number % 4 + 4}\n")
    assert (cores_module.cores(), cores_module.real_cores()) == (8, 4)
    (tmp_path / "cpu.max").write_text("200000 100000")
    assert cores_module.real_cores() == 2


def test_both_versions_of_a_recording_are_worked_on_at_the_same_time():
    engine, together = Kroko.__new__(Kroko), threading.Barrier(2, timeout=5)
    engine._cores = ThreadPoolExecutor(2)

    def one(sounds):
        together.wait()  # raises when the second one only comes after the first
        time.sleep(0.02 if sounds[0][0] else 0)
        return np.full((3, 1, 512), sounds[0][0])

    engine._encode = one
    out = engine.encode([np.ones(4), np.zeros(4)])
    assert out.shape == (3, 2, 512) and (out[:, 0] == 1).all() and (out[:, 1] == 0).all()


@pytest.mark.parametrize("count, told", [(1, True), (2, True), (4, False)])
def test_a_server_with_few_cores_is_mentioned(house, monkeypatch, count, told):
    monkeypatch.setattr("jarvis.house.cores", lambda: count)
    said = []
    monkeypatch.setattr(house.events, "log", lambda *a, **k: said.append(a))
    house._mention_cores()
    assert bool(said) == told and (not told or f"{count} Prozessorkern" in said[0][1])
