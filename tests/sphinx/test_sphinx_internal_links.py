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
"""Tests for the warning about each internal link of the built HTML that leads nowhere."""

from __future__ import annotations

import pytest

from click_extra.sphinx.internal_links import DEAD_LINK_WARNING, dead_links

from .conftest import build_parallel, build_serial

ORCHARD_PAGES = {
    "index.html": (
        '<p id="top"><a name="old"></a>'
        '<a href="fruits.html">fruits</a>'
        '<a href="fruits.html#pears">pears</a>'
        '<a href="fruits.html#plums">plums</a>'
        '<a href="missing.html">missing</a>'
        '<a href="missing.html">missing again</a>'
        '<a href="#top">top</a><a href="#old">old</a><a href="#">empty</a>'
        '<a href="cellar/">cellar</a>'
        '<a href="https://example.com/orchard.html#nowhere">external</a>'
        '<a href="mailto:grower@example.com">mail</a>'
        '<a href="/fruits.html#nowhere">root-relative</a>'
        '<a href="../outside.html">outside</a>'
        '<code>&lt;a href="missing.html"&gt;</code>'
        '<span>href="text.html"</span></p>'
    ),
    "fruits.html": '<h2 id="pears">Pears</h2>',
    "cellar/index.html": '<a href="../index.html#top">back</a>',
}
"""Pages that hold two dead links among links of every kind the check skips.

The text that only looks like a link, inside `<code>` or as a bare string, is no
`<a>` element, so it leads nowhere and gets no warning.
"""


def test_dead_links_finds_each_dead_target_once(tmp_path):
    """Each `href` that leads to no page or no anchor is reported once per page."""
    for name, body in ORCHARD_PAGES.items():
        page = tmp_path / name
        page.parent.mkdir(parents=True, exist_ok=True)
        page.write_text(f"<html><body>{body}</body></html>", encoding="UTF-8")

    assert dead_links(tmp_path) == [
        ("index.html", "fruits.html#plums", "anchor"),
        ("index.html", "missing.html", "page"),
    ]


def test_dead_links_reads_the_links_of_the_given_pages_only(tmp_path):
    """A page left out is read as a target alone: its own dead link goes unreported."""
    for name, body in {
        "index.html": '<a href="cellar.html#pears">pears</a><a href="gone.html">gone</a>',
        "cellar.html": '<h2 id="pears">Pears</h2><a href="attic.html">attic</a>',
    }.items():
        (tmp_path / name).write_text(
            f"<html><body>{body}</body></html>", encoding="UTF-8"
        )

    assert dead_links(tmp_path, [tmp_path / "index.html"]) == [
        ("index.html", "gone.html", "page"),
    ]


def write_project(srcdir, conf=""):
    """Write a project whose only page holds a raw HTML block of dead links."""
    srcdir.mkdir()
    (srcdir / "conf.py").write_text(
        f'extensions = ["click_extra.sphinx"]\n{conf}', encoding="UTF-8"
    )
    (srcdir / "index.rst").write_text(
        "Orchard\n=======\n\n.. raw:: html\n\n"
        '   <a href="pears.html">pears</a> <a href="pears.html">pears again</a>\n'
        '   <a href="index.html#plums">plums</a>\n',
        encoding="UTF-8",
    )


def test_build_warns_once_per_dead_link(tmp_path):
    """A build warns once about each dead link of a page, with the warning type."""
    srcdir = tmp_path / "source"
    write_project(srcdir)

    warnings = build_serial(srcdir, tmp_path / "build")

    assert warnings.count(f"[{DEAD_LINK_WARNING}]") == 2
    assert "index.html links pears.html, which leads to no page." in warnings
    assert "index.html links index.html#plums, which leads to no anchor." in warnings


def test_build_reads_no_link_of_a_page_an_older_build_left(tmp_path):
    """A page of an older build, whose source is gone, gets no warning."""
    srcdir = tmp_path / "source"
    write_project(srcdir)
    outdir = tmp_path / "build"
    outdir.mkdir()
    (outdir / "cellar.html").write_text(
        '<html><body><a href="attic.html">attic</a></body></html>', encoding="UTF-8"
    )

    warnings = build_serial(srcdir, outdir)

    assert warnings.count(f"[{DEAD_LINK_WARNING}]") == 2
    assert "cellar.html" not in warnings


def test_parallel_build_reads_the_pages_its_workers_render(tmp_path):
    """The workers of a parallel build render pages whose dead links still warn."""
    srcdir = tmp_path / "source"
    srcdir.mkdir()
    (srcdir / "conf.py").write_text(
        'extensions = ["click_extra.sphinx"]\n', encoding="UTF-8"
    )
    fruits = ("apple", "banana", "cherry", "damson")
    (srcdir / "index.rst").write_text(
        "Orchard\n=======\n\n.. toctree::\n\n"
        + "".join(f"   {fruit}\n" for fruit in fruits),
        encoding="UTF-8",
    )
    for fruit in fruits:
        (srcdir / f"{fruit}.rst").write_text(
            f"{fruit.title()}\n{'=' * len(fruit)}\n\n.. raw:: html\n\n"
            f'   <a href="{fruit}-tree.html">tree</a>\n',
            encoding="UTF-8",
        )

    warnings = build_parallel(srcdir, tmp_path / "build")

    for fruit in fruits:
        assert f"{fruit}.html links {fruit}-tree.html, which leads" in warnings


@pytest.mark.parametrize("suppressed", ("click_extra", DEAD_LINK_WARNING))
def test_suppressed_warning_turns_the_check_off(tmp_path, suppressed):
    """Listing the type in `suppress_warnings`, or its parent, silences the check."""
    srcdir = tmp_path / "source"
    write_project(srcdir, conf=f"suppress_warnings = [{suppressed!r}]\n")

    warnings = build_serial(srcdir, tmp_path / "build")

    assert DEAD_LINK_WARNING not in warnings
