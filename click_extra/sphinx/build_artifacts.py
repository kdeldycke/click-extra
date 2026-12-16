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
"""Delete what Sphinx leaves in an HTML output tree that is not content.

The HTML builder writes `.buildinfo` from a finish task, whatever the settings:
it records the configuration that an incremental build compares against, and
`.buildinfo.bak` is the copy Sphinx keeps when that comparison fails. Neither is
content, and a deploy that uploads dot files, like `wrangler deploy`, publishes
them. Sphinx also creates `_sources/` before it reads `html_copy_source`, so a
project that turns that setting off gets an empty folder.

With `click_extra_prune_build_artifacts` on, the extension deletes an empty
`_sources/` once a build ends. It deletes the two markers in a GitHub Actions
build alone: that build starts from an empty output folder, and a workflow
publishes its tree. A local incremental build needs `.buildinfo`: without it,
Sphinx `9.2.0` compares the times of the files alone, so a changed setting of
the HTML output, like `html_title`, leaves each page as it was.
"""

from __future__ import annotations

from pathlib import Path

from extra_platforms import is_github_ci

TYPE_CHECKING = False
if TYPE_CHECKING:
    from sphinx.application import Sphinx

BUILD_MARKERS = (".buildinfo", ".buildinfo.bak")
"""The files that record the configuration of an HTML build."""

PRUNE_OPT_IN = "click_extra_prune_build_artifacts"
"""The configuration value that turns the deletion on."""


def prune_build_artifacts(app: Sphinx, exception: Exception | None) -> None:
    """Delete the build markers in a CI build, and an empty `_sources/` folder."""
    if exception or not getattr(app.config, PRUNE_OPT_IN):
        return
    outdir = Path(app.outdir)
    if is_github_ci():
        for marker in BUILD_MARKERS:
            (outdir / marker).unlink(missing_ok=True)
    sources = outdir / "_sources"
    if sources.is_dir() and not any(sources.iterdir()):
        sources.rmdir()


def setup(app: Sphinx) -> None:
    """Register the opt-in, and the deletion at the end of the build."""
    app.add_config_value(PRUNE_OPT_IN, False, "html", types=[bool])
    app.connect("build-finished", prune_build_artifacts)
