"""Shared pytest configuration for the concorde_metaopt tests."""

from __future__ import annotations

import os
import re
import sys
import tempfile
from pathlib import Path

import pytest


# ---------------------------------------------------------------------------
# Host quirks neutralised once, so no individual test has to care:
#
# 1. MSYS temp paths.  When pytest is launched from the bundled MSYS bash, TEMP
#    and TMP arrive as POSIX-style paths such as /d/RCAIDE/_pytmp.  The OpenVSP C
#    extension that RCAIDE pulls in cannot resolve those and aborts the whole
#    process (0xC0000409) instead of raising.  We rewrite them to native Windows
#    paths before any RCAIDE import happens.
# 2. Unwritable default temp root.  pytest tmp_path factory needs a writable base
#    directory; on this host the per-user default is ACL-denied, so we point the
#    base at the repository-local _pytmp folder.
# ---------------------------------------------------------------------------

_POSIX_DRIVE = re.compile(r"^/([a-zA-Z])/(.*)$")


def _to_windows_path(value: str) -> str:
    match = _POSIX_DRIVE.match(value)
    if match:
        return "%s:/%s" % (match.group(1).upper(), match.group(2))
    return value


def _normalise_temp_variables() -> None:
    for name in ("TEMP", "TMP", "TMPDIR"):
        raw = os.environ.get(name)
        if not raw:
            continue
        os.environ[name] = _to_windows_path(raw.strip())


ROOT = Path(__file__).resolve().parents[3]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

_normalise_temp_variables()
_REPO_TEMP_ROOT = ROOT / "_pytmp"
_REPO_TEMP_ROOT.mkdir(parents=True, exist_ok=True)
os.environ["TEMP"] = str(_REPO_TEMP_ROOT)
os.environ["TMP"] = str(_REPO_TEMP_ROOT)
tempfile.tempdir = str(_REPO_TEMP_ROOT)


#: 12D 提升面设计空间配置（frozen: false，边界为 provisional）。
DESIGN_SPACE_12D = (
    ROOT / "research" / "concorde_metaopt" / "configs" / "design_space_12d_lifting_surfaces.yaml"
)


@pytest.fixture(scope="session")
def design_space_12d():
    """加载 12D 提升面设计空间（W01–W10 + V01–V02）。"""
    from research.concorde_metaopt.aircraft.design_space import load_design_space

    return load_design_space(DESIGN_SPACE_12D)


@pytest.fixture(scope="session")
def fixed_cruise_task():
    """加载冻结的固定巡航任务（Mach 2.02 / 18288 m / 3028020 m / 136000 kg）。"""
    from research.concorde_metaopt.tasks.task_spec import load_task_spec

    return load_task_spec()


@pytest.fixture()
def mock_evaluator(design_space_12d, fixed_cruise_task):
    """F1 合成评价器（物理调用恒为 0）。"""
    from research.concorde_metaopt.f_line import MockEvaluator

    return MockEvaluator(design_space_12d, fixed_cruise_task)


@pytest.fixture()
def archive_replay_evaluator(design_space_12d, fixed_cruise_task):
    """F1 归档 replay 评价器（只读 geometry-check-p1-20261028T1835 归档）。"""
    from research.concorde_metaopt.f_line import ArchiveReplayEvaluator

    return ArchiveReplayEvaluator(design_space_12d, fixed_cruise_task)
