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
"""Pytest fixtures and marks to help testing Click CLIs."""

from __future__ import annotations

from ._utils import missing_extra_message

try:
    import pytest
except ImportError as err:
    raise ImportError(missing_extra_message("pytest", subject="This module")) from err


import difflib
import os
import subprocess

import click
import cloup
from extra_platforms import is_windows

from .color import COLOR_ENVVARS
from .decorators import argument, command, group, option
from .envvar import temporary_env
from .testing import (
    CliRunner,
    RegexLineMismatch,
    regex_fullmatch_line_by_line,
)

TYPE_CHECKING = False
if TYPE_CHECKING:
    from collections.abc import Iterable
    from pathlib import Path
    from typing import Any, TypeAlias

    from _pytest.mark.structures import ParameterSet

    _TKindRow: TypeAlias = tuple[str, bool, tuple[Any, Any, Any]]
    """One decorator kind of a matrix: its name, whether to leave it out, and its
    Click, Cloup and Click Extra decorators.

    The decorators are typed `Any`: a row mixes Click's overloaded callables with
    Click Extra's decorator protocols, and the matrix calls each one the same way.
    """


@pytest.fixture
def runner():
    """Runner fixture for {class}`click_extra.testing.CliRunner`.

    Pins `HOME` (and its platform-specific equivalents) to a subdirectory of
    the runner's isolated filesystem so configuration-file discovery is
    deterministic and independent of the ambient environment. Without this, the
    handful of tests asserting on the config-search debug output depend on the
    caller's `HOME`: hermetic builders set `HOME=/homeless-shelter`, which
    would otherwise leak into those assertions. `XDG_CACHE_HOME` is pinned too,
    so {func}`~click_extra.carapace.get_cache_dir` never sends a CLI under test
    to the cache of the user running the tests.

    It also unsets every variable in {data}`~click_extra.color.COLOR_ENVVARS`. The
    color option reads them, so a `FORCE_COLOR` or `CLICOLOR_FORCE` in the caller's
    shell would otherwise leave ANSI codes in the output a test matches as plain
    text. A test that wants them passes `env=` or `force_color=True` to `invoke()`.

    The environment is patched directly (via
    {func}`~click_extra.envvar.temporary_env`) rather than through the
    `monkeypatch` fixture on purpose: depending on `monkeypatch` here would
    tear it down *after* `isolated_filesystem` removed the working directory
    it tries to restore, breaking unrelated tests that `chdir` within the
    runner. For the same reason, an autouse fixture that patches the environment
    must use its own `pytest.MonkeyPatch.context()`, not the `monkeypatch`
    fixture, which would outlive this one.

    ```{warning}
    The pinning is scoped to each test requesting this fixture, but a cache
    filled from inside one is not: a module-global populated lazily during a
    test records what a home-less environment answered, and keeps serving that
    for the rest of the worker's session. A binary resolved through a
    `$HOME`-dependent shim is the usual victim, answering an error rather than
    a version, after which every later test on that worker sees the tool as
    missing. Seed such a cache from a session-scoped fixture, which runs
    before the first test and outside this isolation.
    ```
    """
    home_vars = (
        "HOME",
        "USERPROFILE",
        "XDG_CACHE_HOME",
        "XDG_CONFIG_HOME",
        "APPDATA",
        "LOCALAPPDATA",
    )
    runner = CliRunner()
    with runner.isolated_filesystem():
        home = os.path.join(os.getcwd(), "home")
        os.mkdir(home)
        with temporary_env(dict.fromkeys(home_vars, home), unset_vars=COLOR_ENVVARS):
            yield runner


@pytest.fixture
def invoke(runner):
    """Invoke fixture shorthand for {meth}`click_extra.testing.CliRunner.invoke`."""
    return runner.invoke


@pytest.fixture
def isolated_app_dir(monkeypatch, tmp_path):
    r"""Repoint configuration-file discovery at a fresh, empty directory.

    The default `--config` search pattern derives from
    {func}`click.get_app_dir`, which resolves to the *host* configuration
    folder (`~/Library/Application Support/<app>` on macOS,
    `~/.config/<app>` on Unix, `%APPDATA%\<app>` on Windows). Any
    configuration file living there bleeds into every in-process CLI
    invocation, making a test suite pass or fail depending on the developer's
    personal configuration.

    This fixture repoints `get_app_dir` (both `click`'s and the reference
    bound into click-extra's config machinery) at a per-test temporary
    directory, whatever application name is requested. It returns that
    directory, so a test can also plant a configuration file in it to
    exercise the default discovery against a controlled file.

    An explicit `--config <path>` bypasses the default search pattern and is
    left unaffected.

    ```{note}
    The {func}`runner` fixture pins `HOME` and its platform equivalents
    inside an isolated filesystem, which also redirects the discovery
    paths built from the home directory, but only for tests requesting
    that fixture. This one intercepts `get_app_dir` directly, covering
    any in-process invocation, without touching `HOME` (a suite may need
    the real one elsewhere) and without leaking into subprocesses.
    ```

    To make a whole suite hermetic, alias it to an `autouse` fixture in your
    `conftest.py`:

    ```{code-block} python

    import pytest


    @pytest.fixture(autouse=True)
    def isolate_user_config(isolated_app_dir):
        return isolated_app_dir
    ```
    """
    app_dir = tmp_path / "app-dir"
    app_dir.mkdir()

    def patched_app_dir(*args, **kwargs) -> str:
        return str(app_dir)

    monkeypatch.setattr(click, "get_app_dir", patched_app_dir)
    monkeypatch.setattr("click_extra.config.option.get_app_dir", patched_app_dir)
    return app_dir


GIT_OBJECT_FORMATS = ("sha1", "sha256")
"""The object formats of a Git repository, the current default first.

A SHA-256 repository names each commit, tree and blob with 64 hexadecimal
characters instead of 40. Git
[plans to make it the default](https://git-scm.com/docs/BreakingChanges) for a
new repository in version `3.0`.
"""


@pytest.fixture(params=GIT_OBJECT_FORMATS)
def git_object_format(request: pytest.FixtureRequest) -> str:
    """Each object format of {data}`GIT_OBJECT_FORMATS`, one test run per format."""
    return str(request.param)


@pytest.fixture
def git_repository(git_object_format: str, tmp_path: Path) -> Path:
    """An empty Git repository in the object format of {func}`git_object_format`.

    A test that requests it runs once per format, so the code under test meets
    hashes of both lengths. The repository sets a commit author and turns off
    commit and tag signing, so a commit works whatever the user's Git
    configuration holds.

    The test skips where no `git` command runs, like a build sandbox that leaves
    Git out, and where the Git release cannot create the format.
    """
    path = tmp_path / "repository"
    try:
        result = subprocess.run(
            [
                "git",
                "init",
                "--quiet",
                "--initial-branch=main",
                f"--object-format={git_object_format}",
                str(path),
            ],
            capture_output=True,
            text=True,
            encoding="UTF-8",
            check=False,
        )
    except OSError as error:
        pytest.skip(f"Git does not run: {error}")
    if result.returncode:
        pytest.skip(
            f"Git cannot create a {git_object_format} repository:"
            f" {result.stderr.strip()}"
        )
    for key, value in (
        ("user.name", "Orchard Keeper"),
        ("user.email", "orchard@example.com"),
        ("commit.gpgsign", "false"),
        ("tag.gpgsign", "false"),
    ):
        subprocess.run(["git", "-C", str(path), "config", key, value], check=True)
    return path


_FRAMEWORKS = ("click", "cloup", "click_extra")
"""The frameworks a decorator matrix spans, in the order its rows list them."""


def _expand_decorator_params(
    kind_rows: Iterable[_TKindRow],
    skip_frameworks: tuple[bool, bool, bool],
    *,
    with_parenthesis: bool,
    with_types: bool,
) -> tuple[ParameterSet, ...]:
    """Expand a decorator matrix into pytest parameters.

    `kind_rows` holds one row per decorator kind, its decorators in
    {data}`_FRAMEWORKS` order, and `skip_frameworks` the frameworks to leave out
    in that same order.

    Each kept decorator yields the naked variant, then (`with_parenthesis`)
    the parenthesized one. Parameter IDs are `<framework>.<kind>` and
    `<framework>.<kind>()`. With `with_types`, each parameter also carries
    its ``{framework-tag, kind}`` descriptor set (the `click_extra`
    framework is tagged `extra`).
    """
    params = []
    for kind, skip_kind, decorators in kind_rows:
        if skip_kind:
            continue
        for deco, framework, skip_framework in zip(
            decorators, _FRAMEWORKS, skip_frameworks, strict=True
        ):
            if skip_framework:
                continue
            tags = {framework.removeprefix("click_"), kind}
            variants = [(deco, f"{framework}.{kind}")]
            if with_parenthesis:
                variants.append((deco(), f"{framework}.{kind}()"))
            for variant, label in variants:
                values = (variant, tags) if with_types else (variant,)
                params.append(pytest.param(*values, id=label))
    return tuple(params)


def command_decorators(
    no_commands: bool = False,
    no_groups: bool = False,
    no_click: bool = False,
    no_cloup: bool = False,
    no_extra: bool = False,
    with_parenthesis: bool = True,
    with_types: bool = False,
) -> tuple[ParameterSet, ...]:
    """Return the Pytest parameters testing every command-like decorator.

    :return: Pytest parameters covering each command-like decorator variant:

        - `click.command`
        - `click.command()`
        - `cloup.command`
        - `cloup.command()`
        - `click_extra.command`
        - `click_extra.command()`
        - `click.group`
        - `click.group()`
        - `cloup.group`
        - `cloup.group()`
        - `click_extra.group`
        - `click_extra.group()`
    """
    kind_rows: tuple[_TKindRow, ...] = (
        ("command", no_commands, (click.command, cloup.command, command)),
        ("group", no_groups, (click.group, cloup.group, group)),
    )
    return _expand_decorator_params(
        kind_rows,
        (no_click, no_cloup, no_extra),
        with_parenthesis=with_parenthesis,
        with_types=with_types,
    )


def option_decorators(
    no_options: bool = False,
    no_arguments: bool = False,
    no_click: bool = False,
    no_cloup: bool = False,
    no_extra: bool = False,
    with_parenthesis: bool = True,
    with_types: bool = False,
) -> tuple[ParameterSet, ...]:
    """Return the Pytest parameters testing every parameter-like decorator.

    :return: Pytest parameters covering each parameter-like decorator variant:

        - `click.option`
        - `click.option()`
        - `cloup.option`
        - `cloup.option()`
        - `click_extra.option`
        - `click_extra.option()`
        - `click.argument`
        - `click.argument()`
        - `cloup.argument`
        - `cloup.argument()`
        - `click_extra.argument`
        - `click_extra.argument()`
    """
    kind_rows: tuple[_TKindRow, ...] = (
        ("option", no_options, (click.option, cloup.option, option)),
        ("argument", no_arguments, (click.argument, cloup.argument, argument)),
    )
    return _expand_decorator_params(
        kind_rows,
        (no_click, no_cloup, no_extra),
        with_parenthesis=with_parenthesis,
        with_types=with_types,
    )


@pytest.fixture
def create_config(tmp_path: Path):
    """A generic fixture to produce a temporary configuration file."""

    def _create_config(filename: str | Path, content: str) -> Path:
        """Create a fake configuration file."""
        config_path: Path
        if isinstance(filename, str):
            config_path = tmp_path.joinpath(filename)
        else:
            config_path = filename.resolve()

        # Create the missing folder structure, like "mkdir -p" does.
        config_path.parent.mkdir(parents=True, exist_ok=True)
        config_path.write_text(content, encoding="UTF-8")

        return config_path

    return _create_config


default_options_uncolored_help = (
    r"  -h, --help                   Show this message and exit\.\n"
    r"\n"
    r"Configuration options:\n"
    r"  --config LOCATION            Location of the configuration file\. Supports\n"
    r"                               local path with glob patterns or remote URL\.\n"
    r"                               \[default: (?:.*\n                               )*.*\]\n"
    r"  --no-config                  Ignore all configuration files and only use\n"
    r"                               command line parameters and environment\n"
    r"                               variables\.\n"
    r"  --validate-config LOCATION   Validate the configuration file and exit\.\n"
    r"  --export-config FORMAT       Export the configuration in the selected format\n"
    r"                               to <stdout>, then exit\.\n"
    r"\n"
    r"Output options:\n"
    r"  --accessible                 Accessibility mode: disable colors and render\n"
    r"                               tables in a borderless, screen-reader-friendly\n"
    r"                               format\.\n"
    r"  --color \[auto\|always\|never\]  Colorize the output\. A bare --color is the same\n"
    r"                               as --color=always\.  \[default: auto\]\n"
    r"  --no-color                   Disable colorization \(alias of --color=never\)\.\n"
    r"  --progress / --no-progress   Show progress indicators during long operations\.\n"
    r"                               Disabled for non-interactive output \(pipes, dumb\n"
    r"                               terminals, CI\) and by --accessible\.  \[default:\n"
    r"                               progress\]\n"
    r"  --theme \[auto\|dark\|dracula\|light\|manpage\|monokai\|nord\|solarized-dark\]\n"
    r"                               Color theme used for help screens\.  \[default:\n"
    r"                               dark\]\n"
    # Click 8.6 no longer breaks a line after a hyphen: either wrapping matches.
    r"  --table-format FORMAT        Rendering style of tables\.  \[default:"
    r"(?: rounded-\n                               outline"
    r"|\n                               rounded-outline)\]\n"
    r"\n"
    r"Logging options:\n"
    r"  --verbosity LEVEL            Either CRITICAL, ERROR, WARNING, INFO, DEBUG\.\n"
    r"                               \[default: WARNING\]\n"
    r"  -v, --verbose                Increase the default WARNING verbosity by one\n"
    r"                               level for each additional repetition of the\n"
    r"                               option\.  \[default: 0\]\n"
    r"  -q, --quiet                  Decrease the default WARNING verbosity by one\n"
    r"                               level for each additional repetition of the\n"
    r"                               option\.  \[default: 0\]\n"
    r"  --debug                      Shorthand for --verbosity DEBUG\.\n"
    r"\n"
    r"Introspection options:\n"
    r"  --time / --no-time           Measure and print elapsed execution time\.\n"
    r"                               \[default: no-time\]\n"
    r"  --params                     Show all CLI parameters, their provenance,\n"
    r"                               defaults and value, then exit\.\n"
    r"  --tree                       Show the tree of nested subcommands and exit\.\n"
    r"  --man                        Read the command's manual page and exit\.\n"
    r"  --help-format \[carapace\|json\|json-full\|man\|markdown\|markdown-full\]\n"
    r"                               Render the command in the given format and exit\.\n"
    r"  --version                    Show the version and exit\.\n"
)


default_options_colored_help = (
    r"  \x1b\[36m\x1b\[1m-h\x1b\[0m, \x1b\[36m\x1b\[1m--help\x1b\[0m                   Show this message and exit\.\n"
    r"\n"
    r"\x1b\[94m\x1b\[4mConfiguration options:\x1b\[0m\n"
    r"  \x1b\[36m\x1b\[1m--config\x1b\[0m \x1b\[36m\x1b\[2m\x1b\[3mLOCATION\x1b\[0m            Location of the configuration file\. Supports\n"
    r"                               local path with glob patterns or remote URL\.\n"
    r"                               \x1b\[2m\[\x1b\[0m\x1b\[2mdefault: \x1b\[0m\x1b\[32m\x1b\[2m\x1b\[3m(?:.*\n                               )*.*\x1b\[0m\x1b\[2m\]\x1b\[0m\n"
    r"  \x1b\[36m\x1b\[1m--no-config\x1b\[0m                  Ignore all configuration files and only use\n"
    r"                               command line parameters and environment\n"
    r"                               variables\.\n"
    r"  \x1b\[36m\x1b\[1m--validate-config\x1b\[0m \x1b\[36m\x1b\[2m\x1b\[3mLOCATION\x1b\[0m   Validate the configuration file and exit\.\n"
    r"  \x1b\[36m\x1b\[1m--export-config\x1b\[0m \x1b\[36m\x1b\[2m\x1b\[3mFORMAT\x1b\[0m       Export the configuration in the selected format\n"
    r"                               to <stdout>, then exit\.\n"
    r"\n"
    r"\x1b\[94m\x1b\[4mOutput options:\x1b\[0m\n"
    r"  \x1b\[36m\x1b\[1m--accessible\x1b\[0m                 Accessibility mode: disable colors and render\n"
    r"                               tables in a borderless, screen-reader-friendly\n"
    r"                               format\.\n"
    r"  \x1b\[36m\x1b\[1m--color\x1b\[0m \[\x1b\[35m\x1b\[1mauto\x1b\[0m\|\x1b\[35m\x1b\[1malways\x1b\[0m\|\x1b\[35m\x1b\[1mnever\x1b\[0m\]  Colorize the output\. A bare \x1b\[36m\x1b\[1m--color\x1b\[0m is the same\n"
    r"                               as \x1b\[36m\x1b\[1m--color\x1b\[0m=\x1b\[35m\x1b\[1malways\x1b\[0m\.  \x1b\[2m\[\x1b\[0m\x1b\[2mdefault: \x1b\[0m\x1b\[32m\x1b\[2m\x1b\[3mauto\x1b\[0m\x1b\[2m\]\x1b\[0m\n"
    r"  \x1b\[36m\x1b\[1m--no-color\x1b\[0m                   Disable colorization \(alias of \x1b\[36m\x1b\[1m--color\x1b\[0m=\x1b\[35m\x1b\[1mnever\x1b\[0m\)\.\n"
    r"  \x1b\[36m\x1b\[1m--progress\x1b\[0m / \x1b\[36m\x1b\[1m--no-progress\x1b\[0m   Show progress indicators during long operations\.\n"
    r"                               Disabled for non-interactive output \(pipes, dumb\n"
    r"                               terminals, CI\) and by \x1b\[36m\x1b\[1m--accessible\x1b\[0m\.  \x1b\[2m\[\x1b\[0m\x1b\[2mdefault:\n"
    r"                               \x1b\[0m\x1b\[32m\x1b\[2m\x1b\[3mprogress\x1b\[0m\x1b\[2m\]\x1b\[0m\n"
    r"  \x1b\[36m\x1b\[1m--theme\x1b\[0m \[\x1b\[35m\x1b\[1mauto\x1b\[0m\|\x1b\[35m\x1b\[1mdark\x1b\[0m\|\x1b\[35m\x1b\[1mdracula\x1b\[0m\|\x1b\[35m\x1b\[1mlight\x1b\[0m\|\x1b\[35m\x1b\[1mmanpage\x1b\[0m\|\x1b\[35m\x1b\[1mmonokai\x1b\[0m\|\x1b\[35m\x1b\[1mnord\x1b\[0m\|\x1b\[35m\x1b\[1msolarized-dark\x1b\[0m\]\n"
    r"                               Color theme used for help screens\.  \x1b\[2m\[\x1b\[0m\x1b\[2mdefault:\n"
    r"                               \x1b\[0m\x1b\[32m\x1b\[2m\x1b\[3mdark\x1b\[0m\x1b\[2m\]\x1b\[0m\n"
    # Click 8.6 no longer breaks a line after a hyphen: either wrapping matches.
    r"  \x1b\[36m\x1b\[1m--table-format\x1b\[0m \x1b\[36m\x1b\[2m\x1b\[3mFORMAT\x1b\[0m        Rendering style of tables\.  \x1b\[2m\[\x1b\[0m\x1b\[2mdefault:"
    r"(?: \x1b\[0m\x1b\[32m\x1b\[2m\x1b\[3mrounded-\n                               outline"
    r"|\n                               \x1b\[0m\x1b\[32m\x1b\[2m\x1b\[3mrounded-outline)"
    r"\x1b\[0m\x1b\[2m\]\x1b\[0m\n"
    r"\n"
    r"\x1b\[94m\x1b\[4mLogging options:\x1b\[0m\n"
    r"  \x1b\[36m\x1b\[1m--verbosity\x1b\[0m \x1b\[36m\x1b\[2m\x1b\[3mLEVEL\x1b\[0m            Either \x1b\[35m\x1b\[1mCRITICAL\x1b\[0m, \x1b\[35m\x1b\[1mERROR\x1b\[0m, \x1b\[35m\x1b\[1mWARNING\x1b\[0m, \x1b\[35m\x1b\[1mINFO\x1b\[0m, \x1b\[35m\x1b\[1mDEBUG\x1b\[0m\.\n"
    r"                               \x1b\[2m\[\x1b\[0m\x1b\[2mdefault: \x1b\[0m\x1b\[32m\x1b\[2m\x1b\[3mWARNING\x1b\[0m\x1b\[2m\]\x1b\[0m\n"
    r"  \x1b\[36m\x1b\[1m-v\x1b\[0m, \x1b\[36m\x1b\[1m--verbose\x1b\[0m                Increase the default \x1b\[35m\x1b\[1mWARNING\x1b\[0m verbosity by one\n"
    r"                               level for each additional repetition of the\n"
    r"                               option\.  \x1b\[2m\[\x1b\[0m\x1b\[2mdefault: \x1b\[0m\x1b\[32m\x1b\[2m\x1b\[3m0\x1b\[0m\x1b\[2m\]\x1b\[0m\n"
    r"  \x1b\[36m\x1b\[1m-q\x1b\[0m, \x1b\[36m\x1b\[1m--quiet\x1b\[0m                  Decrease the default \x1b\[35m\x1b\[1mWARNING\x1b\[0m verbosity by one\n"
    r"                               level for each additional repetition of the\n"
    r"                               option\.  \x1b\[2m\[\x1b\[0m\x1b\[2mdefault: \x1b\[0m\x1b\[32m\x1b\[2m\x1b\[3m0\x1b\[0m\x1b\[2m\]\x1b\[0m\n"
    r"  \x1b\[36m\x1b\[1m--debug\x1b\[0m                      Shorthand for \x1b\[36m\x1b\[1m--verbosity\x1b\[0m \x1b\[35m\x1b\[1mDEBUG\x1b\[0m\.\n"
    r"\n"
    r"\x1b\[94m\x1b\[4mIntrospection options:\x1b\[0m\n"
    r"  \x1b\[36m\x1b\[1m--time\x1b\[0m / \x1b\[36m\x1b\[1m--no-time\x1b\[0m           Measure and print elapsed execution time\.\n"
    r"                               \x1b\[2m\[\x1b\[0m\x1b\[2mdefault: \x1b\[0m\x1b\[32m\x1b\[2m\x1b\[3mno-time\x1b\[0m\x1b\[2m\]\x1b\[0m\n"
    r"  \x1b\[36m\x1b\[1m--params\x1b\[0m                     Show all CLI parameters, their provenance,\n"
    r"                               defaults and value, then exit\.\n"
    r"  \x1b\[36m\x1b\[1m--tree\x1b\[0m                       Show the tree of nested subcommands and exit\.\n"
    r"  \x1b\[36m\x1b\[1m--man\x1b\[0m                        Read the command's manual page and exit\.\n"
    r"  \x1b\[36m\x1b\[1m--help-format\x1b\[0m \[\x1b\[35m\x1b\[1mcarapace\x1b\[0m\|\x1b\[35m\x1b\[1mjson\x1b\[0m\|\x1b\[35m\x1b\[1mjson-full\x1b\[0m\|\x1b\[35m\x1b\[1mman\x1b\[0m\|\x1b\[35m\x1b\[1mmarkdown\x1b\[0m\|\x1b\[35m\x1b\[1mmarkdown-full\x1b\[0m\]\n"
    r"                               Render the command in the given format and exit\.\n"
    r"  \x1b\[36m\x1b\[1m--version\x1b\[0m                    Show the version and exit\.\n"
)


def _colored_debug_log(regex: str) -> str:
    r"""Derive the colored twin of an uncolored debug log regex.

    A colored log line differs from its uncolored twin by the level label alone:
    the `debug:` prefix is drawn blue. Every regex pair below that follows this
    rule takes its colored member from here instead of spelling it out twice.
    """
    return regex.replace("debug:", r"\x1b\[34mdebug\x1b\[0m:")


default_debug_uncolored_logging = (
    r"debug: Set <Logger click_extra \(DEBUG\)> to DEBUG.\n"
    r"debug: Set <RootLogger root \(DEBUG\)> to DEBUG.\n"
)
default_debug_colored_logging = _colored_debug_log(default_debug_uncolored_logging)


default_debug_uncolored_verbose_log = (
    r"debug: Increased log verbosity by (?:1 level|[2-9] levels|[1-9]\d+ levels): "
    r"from WARNING to [A-Z]+.\n"
)
default_debug_colored_verbose_log = _colored_debug_log(
    default_debug_uncolored_verbose_log
)


default_debug_uncolored_quiet_log = (
    r"debug: Decreased log verbosity by (?:1 level|[2-9] levels|[1-9]\d+ levels): "
    r"from WARNING to [A-Z]+.\n"
)
default_debug_colored_quiet_log = _colored_debug_log(default_debug_uncolored_quiet_log)


default_config_file_pattern = (
    # `*.json5` and `*.jwcc` are only emitted by `ConfigFormat` when the
    # optional `json5` package is importable (see `click_extra.config`). Make
    # the group optional in the regex so the same assertion matches whether or
    # not that extra is installed: full match in upstream CI, gracefully
    # shorter match in hermetic builders (Guix, Nixpkgs) that ship no extra.
    # `*.sqlite` and `*.sqlite3` are optional for the same reason, on the
    # standard library instead of an extra: FreeBSD serves the `sqlite3`
    # bindings as a `pyXXX-sqlite3` package apart from the interpreter.
    # Same shape as the `git_long_hash = (?:hash|None)` graceful-degradation
    # pattern further down.
    r"\{\*\.toml,\*\.yaml,\*\.yml,\*\.json"
    r"(?:,\*\.json5,\*\.jwcc)?"
    r",\*\.jsonc,\*\.hjson,\*\.ini,\*\.xml,\*\.plist"
    r"(?:,\*\.sqlite,\*\.sqlite3)?"
    r",\*\.conf,pyproject\.toml\}"
)
default_debug_uncolored_config = (
    rf"debug: Load configuration matching .+{default_config_file_pattern}\n"
    rf"debug: Search filesystem for .+{default_config_file_pattern}\n"
    + (
        r"debug: Windows pattern converted from"
        rf" .+{default_config_file_pattern} to .+{default_config_file_pattern}\n"
        if is_windows()
        else ""
    )
    + r"debug: No configuration file found.\n"
)
default_debug_colored_config = _colored_debug_log(default_debug_uncolored_config)


default_debug_uncolored_version_details = (
    r"debug: Version string template variables:\n"
    r"debug: {module}           : <module '\S+' from '.+'>\n"
    r"debug: {module_name}      : \S+\n"
    r"debug: {module_file}      : .+\n"
    r"debug: {module_version}   : \S+\n"
    r"debug: {package_name}     : \S+\n"
    r"debug: {package_version}  : \S+\n"
    r"debug: {author}           : .+\n"
    r"debug: {license}          : .+\n"
    r"debug: {exec_name}        : \S+\n"
    r"debug: {version}          : \S+\n"
    r"debug: {git_repo_path}    : \S+\n"
    r"debug: {git_branch}       : \S+\n"
    # A commit hash has 40 hexadecimal characters in a SHA-1 repository, and 64 in a
    # SHA-256 one. With `core.abbrev = no`, the short hash has the full length too.
    r"debug: {git_long_hash}    : (?:[a-f0-9]{40}|[a-f0-9]{64}|None)\n"
    r"debug: {git_short_hash}   : (?:[a-f0-9]{4,64}|None)\n"
    r"debug: {git_date}         : (?:\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2} [+-]\d{4}|None)\n"
    r"debug: {git_tag}          : \S+\n"
    r"debug: {git_tag_sha}      : \S+\n"
    r"debug: {git_distance}     : (?:\d+|None)\n"
    r"debug: {git_dirty}        : (?:dirty|clean|None)\n"
    r"debug: {build_time}       : (?:\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}Z|None)\n"
    r"debug: {build_os}         : \S+\n"
    r"debug: {build_target}     : \S+\n"
    r"debug: {build_target_arch}: .+\n"
    r"debug: {prog_name}        : \S+\n"
)
default_debug_colored_version_details = (
    r"\x1b\[34mdebug\x1b\[0m: Version string template variables:\n"
    r"\x1b\[34mdebug\x1b\[0m: {module}           : <module '\S+' from '.+'>\n"
    r"\x1b\[34mdebug\x1b\[0m: {module_name}      : \x1b\[97m\S+\x1b\[0m\n"
    r"\x1b\[34mdebug\x1b\[0m: {module_file}      : .+\n"
    r"\x1b\[34mdebug\x1b\[0m: {module_version}   : \x1b\[32m\S+\x1b\[0m\n"
    r"\x1b\[34mdebug\x1b\[0m: {package_name}     : \x1b\[97m\S+\x1b\[0m\n"
    r"\x1b\[34mdebug\x1b\[0m: {package_version}  : \x1b\[32m\S+\x1b\[0m\n"
    r"\x1b\[34mdebug\x1b\[0m: {author}           : .+\n"
    r"\x1b\[34mdebug\x1b\[0m: {license}          : .+\n"
    r"\x1b\[34mdebug\x1b\[0m: {exec_name}        : \x1b\[97m\S+\x1b\[0m\n"
    r"\x1b\[34mdebug\x1b\[0m: {version}          : \x1b\[32m\S+\x1b\[0m\n"
    r"\x1b\[34mdebug\x1b\[0m: {git_repo_path}    : \x1b\[90m\S+\x1b\[0m\n"
    r"\x1b\[34mdebug\x1b\[0m: {git_branch}       : \x1b\[36m\S+\x1b\[0m\n"
    # A commit hash has 40 hexadecimal characters in a SHA-1 repository, and 64 in a
    # SHA-256 one. With `core.abbrev = no`, the short hash has the full length too.
    r"\x1b\[34mdebug\x1b\[0m: {git_long_hash}    : \x1b\[33m(?:[a-f0-9]{40}|[a-f0-9]{64}|None)\x1b\[0m\n"
    r"\x1b\[34mdebug\x1b\[0m: {git_short_hash}   : \x1b\[33m(?:[a-f0-9]{4,64}|None)\x1b\[0m\n"
    r"\x1b\[34mdebug\x1b\[0m: {git_date}         : \x1b\[90m(?:\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2} [+-]\d{4}|None)\x1b\[0m\n"
    r"\x1b\[34mdebug\x1b\[0m: {git_tag}          : \x1b\[36m\S+\x1b\[0m\n"
    r"\x1b\[34mdebug\x1b\[0m: {git_tag_sha}      : \x1b\[33m\S+\x1b\[0m\n"
    r"\x1b\[34mdebug\x1b\[0m: {git_distance}     : \x1b\[32m(?:\d+|None)\x1b\[0m\n"
    r"\x1b\[34mdebug\x1b\[0m: {git_dirty}        : \x1b\[31m(?:dirty|clean|None)\x1b\[0m\n"
    r"\x1b\[34mdebug\x1b\[0m: {build_time}       : \x1b\[90m(?:\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}Z|None)\x1b\[0m\n"
    r"\x1b\[34mdebug\x1b\[0m: {build_os}         : \x1b\[90m\S+\x1b\[0m\n"
    r"\x1b\[34mdebug\x1b\[0m: {build_target}     : \x1b\[90m\S+\x1b\[0m\n"
    r"\x1b\[34mdebug\x1b\[0m: {build_target_arch}: \x1b\[90m.+\x1b\[0m\n"
    r"\x1b\[34mdebug\x1b\[0m: {prog_name}        : \x1b\[97m\S+\x1b\[0m\n"
)


default_debug_uncolored_log_start = (
    default_debug_uncolored_logging
    + default_debug_uncolored_config
    + default_debug_uncolored_version_details
)
default_debug_colored_log_start = (
    default_debug_colored_logging
    + default_debug_colored_config
    + default_debug_colored_version_details
)


default_debug_uncolored_log_end = (
    r"debug: Reset <RootLogger root \(DEBUG\)> to WARNING.\n"
    r"debug: Reset <Logger click_extra \(DEBUG\)> to WARNING.\n"
)
default_debug_colored_log_end = _colored_debug_log(default_debug_uncolored_log_end)


@pytest.fixture
def assert_output_regex():
    """An assert-like utility for Pytest to compare CLI output against the regex.

    Designed for the regexes defined above.
    """

    def _check_output(output: str, regex: str) -> None:
        """Check that the `output` matches the given `regex`.

        On mismatch, raise an `AssertionError` carrying a line diff (built
        with {func}`difflib.ndiff`) that points at the offending characters.
        """
        try:
            regex_fullmatch_line_by_line(regex, output)
        except RegexLineMismatch as ex:
            diff = "\n".join(
                line.rstrip("\n")
                for line in difflib.ndiff([ex.regex_line], [ex.content_line])
            )
            raise AssertionError(
                f"Output line #{ex.line_number} does not match:\n{diff}"
            ) from ex

    return _check_output
