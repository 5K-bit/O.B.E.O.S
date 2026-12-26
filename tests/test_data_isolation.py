"""The suite must never write to the operator's real history or leave a desktop running."""
from __future__ import annotations

from pathlib import Path

from blackfong_ecosystem.config import Paths, paths
from blackfong_ecosystem.obeos_linux import OBEOSLinuxPlatformService
from blackfong_ecosystem.storage import EventStore

REPO = Path(__file__).resolve().parents[1]


def test_default_stores_stay_out_of_the_real_data_folder():
    for location in (paths.data_root, paths.events_db, paths.vector_db_path):
        assert REPO / "data" not in [location, *location.parents]
    assert Path(EventStore().db_path) == paths.events_db


def test_data_root_defaults_to_the_repository(monkeypatch):
    monkeypatch.delenv("BLACKFONG_DATA_ROOT")
    assert Paths.from_root(REPO).events_db == REPO / "data" / "events.db"


def test_launching_the_workspace_starts_no_process():
    result = OBEOSLinuxPlatformService(workspace_root=REPO).launch_workspace(execute=True)
    assert result["status"] == "launched"
    assert result["pid"] == 0
