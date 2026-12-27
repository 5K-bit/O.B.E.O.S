# Pytest root conftest: ensure package is importable when running from repo root.
import atexit
import os
import shutil
import sys
import tempfile
from pathlib import Path

import pytest

# Services build default stores from this path. Without it, tests write their made-up operators and
# projects into the real event log and search index, where D.A.I.S.E. recalls them as fact. It has to
# be set before anything imports blackfong_ecosystem.config.
_test_data_root = tempfile.mkdtemp(prefix="obeos-test-data-")
os.environ["BLACKFONG_DATA_ROOT"] = _test_data_root
atexit.register(shutil.rmtree, _test_data_root, ignore_errors=True)

root = Path(__file__).resolve().parent
if str(root) not in sys.path:
    sys.path.insert(0, str(root))

for project_root in (
    "3000-main",
    "Blackforge",
    "EarthGlass",
    "Max-Payne",
    "Night-watch-OS",
    "QuietDrop",
):
    candidate = root / project_root
    if candidate.exists() and str(candidate) not in sys.path:
        sys.path.append(str(candidate))


# PySide6 inspects modules as they import, which breaks Textual's lazy widgets if it loads before the TUI.
try:
    import blackfong_ecosystem.ui.blackcomputer_tui  # noqa: F401
except ImportError:
    pass


@pytest.fixture(autouse=True)
def _no_live_project_docs(monkeypatch, tmp_path_factory):
    """Keep replies under test independent of what the status board says today."""
    from blackfong_ecosystem.project_docs import project_docs

    from blackfong_ecosystem.component_map import component_map

    nowhere = tmp_path_factory.getbasetemp() / "no-project-docs"
    monkeypatch.setattr(project_docs, "root", nowhere)
    monkeypatch.setattr(component_map, "root", nowhere)


@pytest.fixture(autouse=True)
def _no_background_learning(monkeypatch):
    """Keep a slow test's finished turn from calling the real model two minutes later."""
    from blackfong_ecosystem.memory_learning import MemoryLearner

    monkeypatch.setattr(MemoryLearner, "enabled", False)


@pytest.fixture(autouse=True)
def _no_real_desktop(monkeypatch):
    """Report a launch without opening a desktop shell that would outlive the test run."""
    from types import SimpleNamespace

    from blackfong_ecosystem import obeos_linux

    real_popen = obeos_linux.subprocess.Popen

    def popen(command, *args, **kwargs):
        if any(str(part).endswith("desktop_shell.py") for part in command):
            return SimpleNamespace(pid=0)
        return real_popen(command, *args, **kwargs)

    stand_in = SimpleNamespace(**{**vars(obeos_linux.subprocess), "Popen": popen})
    monkeypatch.setattr(obeos_linux, "subprocess", stand_in)


def pytest_collection_modifyitems(config, items):
    del config
    for item in items:
        node = item.nodeid.replace("\\", "/").lower()
        item.add_marker(pytest.mark.full)
        if "3000-main/tests/test_camera.py" in node or "3000-main/tests/test_motion.py" in node or "3000-main/tests/test_cli.py" in node:
            item.add_marker(pytest.mark.vision)
        elif "remaster" in node or "vm_acceptance" in node:
            item.add_marker(pytest.mark.remaster)
        elif "installer" in node or "docker" in node or "packaging" in node:
            item.add_marker(pytest.mark.packaging)
        elif "integration" in node or "benchmark" in node or "verification_and_integrations" in node:
            item.add_marker(pytest.mark.integration)
        else:
            item.add_marker(pytest.mark.quick)
