import threading
import time
from types import SimpleNamespace

import pytest

from blackfong_ecosystem import session_turn as turns


def test_one_turn_per_session_without_blocking_other_sessions(tmp_path, monkeypatch):
    monkeypatch.setattr(turns, "paths", SimpleNamespace(data_root=tmp_path))
    with turns.session_turn("first"):
        with pytest.raises(turns.SessionBusy):
            with turns.session_turn("first"):
                pytest.fail("duplicate admitted")
        with turns.session_turn("second"):
            pass
    with turns.session_turn("first"):
        pass


def test_turn_lease_released_on_error(tmp_path, monkeypatch):
    monkeypatch.setattr(turns, "paths", SimpleNamespace(data_root=tmp_path))
    with pytest.raises(ValueError):
        with turns.session_turn("first"):
            raise ValueError("generation failed")
    with turns.session_turn("first"):
        pass


def test_a_second_message_waits_for_the_first_to_finish(tmp_path, monkeypatch):
    monkeypatch.setattr(turns, "paths", SimpleNamespace(data_root=tmp_path))
    holding, order = threading.Event(), []

    def first():
        with turns.session_turn("chat"):
            holding.set()
            time.sleep(0.3)
            order.append("first")

    worker = threading.Thread(target=first)
    worker.start()
    assert holding.wait(5)
    with turns.session_turn("chat", wait_seconds=10):
        order.append("second")
    worker.join()
    assert order == ["first", "second"]
