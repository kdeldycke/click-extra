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

"""Every `{click:run}` block pins the outcome of the CLI it invokes.

The directive executes its body at build time through a bare `exec()`
(`click_extra.sphinx.click_runner`), so any exception a block raises aborts
`sphinx-build`. That makes the documentation build a real gate, but only over
the blocks that raise: a block asserting nothing renders whatever the CLI
printed, and a broken invocation prints a usage error into the published page
while the build stays green. A stale option has shipped that way.

So the build cannot be the only check, and this module supplies the half it
misses: it reads the Markdown as text and requires each block to carry at
least one assertion. A block that calls `invoke()` must also assert the exit
code of the run, since a containment check alone can pass on a failed run,
like a `not in` check on the empty `stdout` of a usage error.

The build never runs a static `python` block, so an example there can call
click-extra with a keyword that it does not take. This module compares the
keywords of these calls with the signatures.

The pages are read as text: no build, no network, no platform floor. The fences
are parsed through {func}`click_extra.markdown.blocks.fence_spans`, which
consumes a fence as an opaque unit, so a `{click:run}` example quoted inside a
longer `code-block` fence is never mistaken for a live directive.
"""

from __future__ import annotations

import ast
import inspect
from collections.abc import Iterator
from pathlib import Path
from textwrap import dedent

import click
import pytest

import click_extra
from click_extra.markdown.blocks import fence_spans, split_options

PROJECT_ROOT = Path(__file__).parent.parent

# Every page a documentation build renders, plus the readme, which carries the
# same directives whenever a feature is showcased there.
MARKDOWN_FILES = (
    *sorted(PROJECT_ROOT.glob("*.md")),
    *sorted((PROJECT_ROOT / "docs").glob("*.md")),
)

# Name of a live directive, the first word of its opening line once the
# backticks are stripped: an argument may follow it, like the lexer of
# `{click:run} sql`. A `{click:source}` block only defines a CLI, so it asserts
# nothing by design.
RUN_DIRECTIVE = "{click:run}"

# The two ways to open a static Python block, which the build renders but never
# runs.
STATIC_OPENINGS = ("python", "{code-block} python")

# Keywords that a decorator like `@option` keeps for itself, in place of handing
# them to the class it builds.
DECORATOR_KEYWORDS = frozenset({"cls", "group"})


def code_blocks(path: Path, *openings: str) -> list[tuple[int, str]]:
    """Return the body of each block in `path`, as `(line number, source)`.

    A block counts when the first words of its opening line are one of `openings`.
    The leading `:option:` lines the directive consumes are dropped, so the
    remainder parses as plain Python. Line numbers are 1-based, naming the
    opening fence.
    """
    lines = path.read_text(encoding="UTF-8").splitlines()
    blocks = []
    for start, span in sorted(fence_spans(lines).items()):
        words = lines[start].strip().lstrip("`").split()
        if not any(words[: len(o.split())] == o.split() for o in openings):
            continue
        _options, body = split_options(lines[span.body])
        blocks.append((start + 1, dedent("\n".join(body))))
    return blocks


def run_blocks(path: Path) -> list[tuple[int, str]]:
    """Return each `{click:run}` body in `path`, as `(line number, source)`."""
    return code_blocks(path, RUN_DIRECTIVE)


def test_markdown_files_are_collected():
    """The glob feeding the check still finds the documentation."""
    assert len(MARKDOWN_FILES) > 40, "documentation pages went missing"


def test_run_directives_are_collected():
    """The fence parser still recognizes the directives it is pointed at."""
    total = sum(len(run_blocks(path)) for path in MARKDOWN_FILES)
    assert total > 300, f"only {total} {RUN_DIRECTIVE} blocks found"


@pytest.mark.parametrize(
    "path",
    MARKDOWN_FILES,
    ids=lambda path: str(path.relative_to(PROJECT_ROOT)),
)
def test_run_directives_assert_their_outcome(path):
    """No `{click:run}` block renders its CLI's output unchecked."""
    unchecked = []
    for number, body in run_blocks(path):
        location = f"{path.relative_to(PROJECT_ROOT)}:{number}"
        try:
            tree = ast.parse(body)
        except SyntaxError as error:
            pytest.fail(f"{location} does not parse as Python: {error}")
        if not any(isinstance(node, ast.Assert) for node in ast.walk(tree)):
            unchecked.append(location)

    assert not unchecked, (
        "These {} blocks assert nothing, so a broken invocation renders its "
        "usage error into the page while the build stays green:\n  {}".format(
            RUN_DIRECTIVE,
            "\n  ".join(unchecked),
        )
    )


def calls_invoke(tree: ast.AST) -> bool:
    """Whether a block calls the `invoke()` function that the directive provides."""
    return any(
        isinstance(node, ast.Call)
        and isinstance(node.func, ast.Name)
        and node.func.id == "invoke"
        for node in ast.walk(tree)
    )


def asserts_exit_code(tree: ast.AST) -> bool:
    """Whether an assertion of a block reads an `exit_code` attribute."""
    return any(
        isinstance(node, ast.Assert)
        and any(
            isinstance(child, ast.Attribute) and child.attr == "exit_code"
            for child in ast.walk(node.test)
        )
        for node in ast.walk(tree)
    )


@pytest.mark.parametrize(
    "path",
    MARKDOWN_FILES,
    ids=lambda path: str(path.relative_to(PROJECT_ROOT)),
)
def test_run_directives_assert_their_exit_code(path):
    """Each `{click:run}` block that calls `invoke()` asserts an exit code.

    A block that does not parse is left to
    `test_run_directives_assert_their_outcome`, which reports it.
    """
    unchecked = []
    for number, body in run_blocks(path):
        try:
            tree = ast.parse(body)
        except SyntaxError:
            continue
        if calls_invoke(tree) and not asserts_exit_code(tree):
            unchecked.append(f"{path.relative_to(PROJECT_ROOT)}:{number}")

    assert not unchecked, (
        "These {} blocks call invoke() but assert no exit code, so a failed "
        "run can pass their other checks:\n  {}".format(
            RUN_DIRECTIVE,
            "\n  ".join(unchecked),
        )
    )


def parse_fragment(source: str) -> ast.AST | None:
    """Parse a static example, or return `None` when it is not complete Python.

    A decorator shown alone parses once it has a function to decorate. A list that
    a bare `...` cuts short does not.
    """
    for candidate in (source, f"{source}\ndef cli(): ..."):
        try:
            return ast.parse(candidate)
        except SyntaxError:
            continue
    return None


def documented_calls(path: Path) -> Iterator[tuple[int, str, list[str]]]:
    """Yield the click-extra calls of the static blocks in `path` that pass keywords.

    Each one comes as `(line number, name, keywords)`. A name counts when the root
    package exports it, unless the block defines it or imports it from elsewhere.
    """
    for number, body in code_blocks(path, *STATIC_OPENINGS):
        tree = parse_fragment(body)
        if tree is None:
            continue
        nodes = list(ast.walk(tree))
        packages = {"click_extra"}
        foreign: set[str] = set()
        for node in nodes:
            if isinstance(node, (ast.ClassDef, ast.FunctionDef)):
                foreign.add(node.name)
            elif isinstance(node, (ast.Import, ast.ImportFrom)):
                for alias in node.names:
                    if isinstance(node, ast.Import):
                        if alias.name == "click_extra":
                            packages.add(alias.asname or alias.name)
                    elif (node.module or "").partition(".")[0] != "click_extra":
                        foreign.add(alias.asname or alias.name)
        for node in nodes:
            if not isinstance(node, ast.Call):
                continue
            function = node.func
            if isinstance(function, ast.Name) and function.id not in foreign:
                name = function.id
            elif (
                isinstance(function, ast.Attribute)
                and isinstance(function.value, ast.Name)
                and function.value.id in packages
            ):
                name = function.attr
            else:
                continue
            keywords = [keyword.arg for keyword in node.keywords if keyword.arg]
            if keywords and hasattr(click_extra, name):
                yield number, name, keywords


def accepted_keywords(name: str) -> set[str] | None:
    """Name the keywords that a click-extra callable takes, `None` when it takes any.

    A decorator like `config_option` takes those of the class it builds, here
    `ConfigOption`. A class hands the keywords it does not name to its parents, down
    to the first constructor that accepts no other.
    """
    names: set[str] = set()
    function = getattr(click_extra, name)
    built = getattr(click_extra, name.title().replace("_", ""), None)
    if (
        not inspect.isclass(function)
        and inspect.isclass(built)
        and issubclass(built, (click.Command, click.Parameter))
    ):
        function = built
        names |= DECORATOR_KEYWORDS
    constructors = [function]
    if inspect.isclass(function):
        constructors = [
            vars(base)["__init__"]
            for base in function.__mro__[:-1]
            if "__init__" in vars(base)
        ]
    for constructor in constructors:
        parameters = inspect.signature(constructor).parameters.values()
        names |= {
            parameter.name
            for parameter in parameters
            if parameter.kind
            in (parameter.KEYWORD_ONLY, parameter.POSITIONAL_OR_KEYWORD)
        }
        if all(parameter.kind != parameter.VAR_KEYWORD for parameter in parameters):
            return names
    return None


def test_documented_calls_are_collected():
    """The parser still finds the calls it is pointed at, and reads their signature."""
    calls = [call for path in MARKDOWN_FILES for call in documented_calls(path)]
    checked = [name for _, name, _ in calls if accepted_keywords(name) is not None]
    assert len(checked) > 30, f"only {len(checked)} calls checked of {len(calls)}"


@pytest.mark.parametrize(
    "path",
    MARKDOWN_FILES,
    ids=lambda path: str(path.relative_to(PROJECT_ROOT)),
)
def test_documented_calls_pass_known_keywords(path):
    """No static example passes a keyword that click-extra does not take."""
    unknown = []
    for number, name, keywords in documented_calls(path):
        accepted = accepted_keywords(name)
        if accepted is None:
            continue
        unknown.extend(
            f"{path.relative_to(PROJECT_ROOT)}:{number} {name}({keyword}=...)"
            for keyword in keywords
            if keyword not in accepted
        )

    assert not unknown, (
        "These examples pass a keyword that the function does not take, so the "
        "reader who copies one gets a TypeError:\n  {}".format("\n  ".join(unknown))
    )
