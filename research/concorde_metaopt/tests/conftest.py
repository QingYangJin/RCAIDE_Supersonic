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
# 2b. pytest 的 tmp_path 工厂会在 tempfile.gettempdir() 下建 pytest-of-<user> 目录。
#     历史运行留下过一个 ACL 拒绝读取的 _pytmp/pytest-of-pc（属主不是当前用户），
#     会让工厂在 scandir 阶段直接 PermissionError。把 tempfile 根指到一个专用的
#     可写子目录，避免继承那份坏目录；TEMP/TMP 仍指向 _pytmp 以保持原生路径。
_TEMPFILE_ROOT = _REPO_TEMP_ROOT / "pt"
_TEMPFILE_ROOT.mkdir(parents=True, exist_ok=True)
tempfile.tempdir = str(_TEMPFILE_ROOT)


# 2c. ACL 安全的 mkdtemp。标准 tempfile.mkdtemp 用 os.mkdir(path, 0o700) 建目录，
#     而本机 DSH 文件沙箱拒绝在 0o700 目录里列目录 / 建子目录 / 写文件
#     （WinError 5），于是任何"建临时目录再往里放东西"的测试都会失败。
#     实测 os.mkdir 用默认模式（0o777 & ~umask = 0o755）建的目录完全可用。
#     同一个修法在 dreal001 的 R4 launcher shim 里已经验证过（见 p2a_v2.py 的
#     R4_AMENDMENT_REASON）。这里复刻一份，让全部 concorde_metaopt 测试受益。
def _acl_safe_mkdtemp(suffix=None, prefix=None, dir=None):
    """Drop-in replacement for tempfile.mkdtemp that avoids mode 0o700."""

    prefix = tempfile.template if prefix is None else prefix
    suffix = "" if suffix is None else suffix
    directory = tempfile.gettempdir() if dir is None else dir
    names = tempfile._get_candidate_names()
    for _ in range(tempfile.TMP_MAX):
        path = os.path.join(directory, prefix + next(names) + suffix)
        try:
            os.mkdir(path)
        except FileExistsError:
            continue
        return path
    raise FileExistsError("no usable temporary directory name found")


tempfile.mkdtemp = _acl_safe_mkdtemp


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
