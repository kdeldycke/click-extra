# Copyright Kevin Deldycke <kevin@deldycke.com> and contributors.
#
# This program is Free Software; you can redistribute it and/or
# modify it under the terms of the GNU General Public License
# as published by the Free Software Foundation; either version 2
# of the License, or (at your option) any later version.
#
# This program is distributed in the hope that it will be useful,
# but WITHOUT ANY WARRANTY; without even the implied warranty of
# MERCHANTABILITY or FITNESS FOR A PARTICULAR PURPOSE.  See the
# GNU General Public License for more details.
#
# You should have received a copy of the GNU General Public License
# along with this program; if not, write to the Free Software
# Foundation, Inc., 59 Temple Place - Suite 330, Boston, MA  02111-1307, USA.
"""Delete the build markers and an empty `_sources/` folder of an HTML build."""

from __future__ import annotations

from types import SimpleNamespace
from typing import cast

import pytest
from sphinx.application import Sphinx
from sphinx.util.docutils import docutils_namespace

from click_extra.sphinx import build_artifacts
from click_extra.sphinx.build_artifacts import (
    BUILD_MARKERS,
    PRUNE_OPT_IN,
    prune_build_artifacts,
)


def stand_in_app(outdir, opt_in):
    """A Sphinx app that holds only what the hook reads."""
    config = SimpleNamespace(**{PRUNE_OPT_IN: opt_in})
    return cast("Sphinx", SimpleNamespace(config=config, outdir=str(outdir)))


def output_tree(path):
    """An output folder that holds both markers and an empty `_sources/`."""
    for marker in BUILD_MARKERS:
        (path / marker).write_text("config: orchard\n", encoding="UTF-8")
    (path / "_sources").mkdir()
    return path


@pytest.mark.parametrize(
    ("opt_in", "ci", "exception", "markers_kept", "sources_kept"),
    (
        pytest.param(False, True, None, True, True, id="off"),
        pytest.param(True, True, None, False, False, id="ci"),
        pytest.param(True, False, None, True, False, id="local"),
        pytest.param(True, True, RuntimeError("frost"), True, True, id="failed-build"),
    ),
)
def test_prune_build_artifacts(
    tmp_path, monkeypatch, opt_in, ci, exception, markers_kept, sources_kept
):
    monkeypatch.setattr(build_artifacts, "is_github_ci", lambda: ci)
    outdir = output_tree(tmp_path)
    prune_build_artifacts(stand_in_app(outdir, opt_in), exception)
    assert all((outdir / marker).exists() for marker in BUILD_MARKERS) is markers_kept
    assert (outdir / "_sources").exists() is sources_kept


def test_a_sources_folder_that_holds_files_stays(tmp_path, monkeypatch):
    monkeypatch.setattr(build_artifacts, "is_github_ci", lambda: False)
    outdir = output_tree(tmp_path)
    (outdir / "_sources" / "index.rst.txt").write_text("Orchard\n", encoding="UTF-8")
    prune_build_artifacts(stand_in_app(outdir, True), None)
    assert (outdir / "_sources" / "index.rst.txt").exists()


def test_a_build_with_the_opt_in_leaves_no_empty_sources_folder(tmp_path):
    srcdir = tmp_path / "source"
    srcdir.mkdir()
    (srcdir / "conf.py").write_text(
        'root_doc = "index"\n'
        'extensions = ["click_extra.sphinx"]\n'
        "html_copy_source = False\n"
        f"{PRUNE_OPT_IN} = True\n",
        encoding="UTF-8",
    )
    (srcdir / "index.rst").write_text("Orchard\n=======\n", encoding="UTF-8")
    outdir = tmp_path / "build"
    with docutils_namespace():
        app = Sphinx(
            str(srcdir),
            str(srcdir),
            str(outdir),
            str(outdir / ".doctrees"),
            "html",
            status=None,
            warning=None,
        )
        app.build()
    assert (outdir / "index.html").exists()
    assert not (outdir / "_sources").exists()
