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
"""Conventions the whole code base follows, checked file by file."""

from __future__ import annotations

import ast
import builtins
import inspect
import re
from pathlib import Path

import pytest

import click_extra

ROOT = Path(__file__).parent.parent
"""Root of the repository."""

PYTHON_FILES = tuple(
    sorted(
        path
        for folder in ("click_extra", "tests")
        for path in (ROOT / folder).rglob("*.py")
    )
)
"""Python sources of the package and its test suite."""

UNQUALIFIED_REFERENCE = re.compile(
    r"\{(?:py:)?(?:attr|class|const|data|exc|func|meth|obj)\}`(?P<target>[A-Za-z_]\w*)`"
)
"""A Python cross-reference role whose target names no module or class."""

INIT_DOCUMENTED_CLASSES = tuple(
    sorted(
        name
        for name in click_extra.__all__
        if inspect.isclass(cls := getattr(click_extra, name))
        and "__init__" in vars(cls)
        and vars(cls)["__init__"].__doc__
    )
)
"""Public classes whose own `__init__` carries a docstring."""

HEX_RUN = re.compile(r"\[(?=[^\]]*0-9)(?=[^\]]*a-f)[^\]]*\]\{(?:\d+,)?(?P<most>\d+)\}")
"""A run of hexadecimal characters in a regular expression, like a Git hash.

The `most` group is the largest number of characters the run takes.
"""

HASH_PATTERN_SOURCES = tuple(
    path
    for path in (
        *PYTHON_FILES,
        ROOT / "readme.md",
        *sorted((ROOT / "docs").glob("*.md")),
    )
    # The samples of the detector test match on purpose.
    if path != Path(__file__)
)
"""Files whose regular expressions can match a Git hash.

The documentation is one of them: its examples run, and assert, at build time.
"""


def codec_names(tree: ast.AST) -> list[tuple[int, str]]:
    """Each codec name an `encoding=` argument, `encode()` or `decode()` receives.

    :return: the line and the literal of every codec spelled as a string
        constant, in the order of the source.
    """
    found: list[tuple[int, str]] = []
    for node in ast.walk(tree):
        if not isinstance(node, ast.Call):
            continue
        values = [
            keyword.value for keyword in node.keywords if keyword.arg == "encoding"
        ]
        if (
            isinstance(node.func, ast.Attribute)
            and node.func.attr in {"encode", "decode"}
            and node.args
        ):
            values.append(node.args[0])
        found.extend(
            (value.lineno, value.value)
            for value in values
            if isinstance(value, ast.Constant) and isinstance(value.value, str)
        )
    return sorted(found)


def test_codec_names_detected() -> None:
    """The scan sees every way the suite spells a codec name."""
    source = (
        'open(path, encoding="utf-8")\n'
        "text.encode('utf8')\n"
        'data.decode("UTF-8")\n'
        'subprocess.run(args, text=True, encoding="ascii")\n'
    )
    assert codec_names(ast.parse(source)) == [
        (1, "utf-8"),
        (2, "utf8"),
        (3, "UTF-8"),
        (4, "ascii"),
    ]


@pytest.mark.once
def test_utf8_spelled_uppercase() -> None:
    """Every UTF-8 codec name reads `UTF-8`, the one spelling of this code base.

    Python normalizes `utf-8`, `utf8` and `UTF-8` alike, so the difference carries
    no meaning, and a mixed code base only makes a reader stop to work that out.
    """
    wrong = [
        f"{path.relative_to(ROOT)}:{line}: {name!r}"
        for path in PYTHON_FILES
        for line, name in codec_names(ast.parse(path.read_text(encoding="UTF-8")))
        if name.replace("_", "-").lower() in {"utf-8", "utf8"} and name != "UTF-8"
    ]
    assert not wrong, "\n".join(wrong)


@pytest.mark.once
@pytest.mark.parametrize("name", INIT_DOCUMENTED_CLASSES)
def test_init_docstring_references_are_qualified(name: str) -> None:
    """Every cross-reference of a public `__init__` docstring names its full path.

    With `autoclass_content = "both"`, autodoc appends the `__init__` docstring
    to a class that keeps its parent's constructor, so a downstream subclass of
    {class}`click_extra.Command` documents this text in its own module. A bare
    target like `` {meth}`invoke` `` then resolves against that module, where it
    does not exist, and a nitpicky build fails on it. A builtin name resolves
    from anywhere, so it can stay bare.
    """
    docstring = vars(getattr(click_extra, name))["__init__"].__doc__
    bare = [
        match.group(0)
        for match in UNQUALIFIED_REFERENCE.finditer(docstring)
        if not hasattr(builtins, match.group("target"))
    ]
    assert not bare, f"{name}.__init__: " + ", ".join(bare)


def caps_hash_at_sha1(line: str) -> bool:
    """Whether a regular expression on `line` takes a run of 40 hexadecimal
    characters, and no run of 64.
    """
    most = {run["most"] for run in HEX_RUN.finditer(line)}
    return "40" in most and "64" not in most


@pytest.mark.parametrize(
    ("line", "capped"),
    (
        (r"(?:[a-f0-9]{40}|None)", True),
        (r"(\+[0-9a-f]{4,40})?", True),
        (r"[0-9a-fA-F]{40}", True),
        (r"(?:[a-f0-9]{40}|[a-f0-9]{64}|None)", False),
        (r"(\+[a-f0-9]{4,64})?", False),
        (r"#[0-9a-f]{6}", False),
    ),
)
def test_hash_cap_detected(line: str, capped: bool) -> None:
    """The scan tells a pattern capped at a SHA-1 hash from one taking both."""
    assert caps_hash_at_sha1(line) is capped


@pytest.mark.once
def test_hash_patterns_take_both_object_formats() -> None:
    """A pattern taking a 40-character hexadecimal run takes a 64-character one too.

    A SHA-1 repository names a commit with 40 hexadecimal characters, and a SHA-256
    one with 64. Git plans to make SHA-256 the default for a new repository in
    version `3.0`.
    """
    capped = [
        f"{path.relative_to(ROOT)}:{number}: {line.strip()}"
        for path in HASH_PATTERN_SOURCES
        for number, line in enumerate(
            path.read_text(encoding="UTF-8").splitlines(), start=1
        )
        if caps_hash_at_sha1(line)
    ]
    assert not capped, "\n".join(capped)
