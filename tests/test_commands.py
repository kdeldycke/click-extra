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
"""Test defaults of our custom commands, as well as their customizations and attached
options, and how they interact with each others."""

from __future__ import annotations

import ast
import importlib.metadata
import inspect
import json
import os
import re
import sys
import time
import warnings
from contextlib import nullcontext
from functools import partial
from subprocess import run
from textwrap import dedent

import click
import cloup
import pytest
from click.utils import _make_default_short_help

import click_extra
from click_extra import (
    ExtraOptionGroup,
    HelpCommand,
    HelpFormat,
    LazyGroup,
    LazySubcommand,
    VersionOption,
    argument,
    color_option,
    command,
    echo,
    group,
    option,
    option_group,
    pass_context,
    render_command_tree,
    render_help,
    render_manpages,
    table_format_option,
    verbosity_option,
    version_option,
)
from click_extra.cli import LAZY_SUBCOMMANDS, demo
from click_extra.commands import (
    _DEFAULT_PARAMS,
    DEFAULT_OPTION_GROUPS,
    DEFAULT_PRIORITY,
    default_params,
)
from click_extra.param_tools import (
    full_short_help,
    iter_params_for_display,
    iter_subcommand_contexts,
    iter_subcommands,
    make_resilient_context,
)
from click_extra.pytest import (
    command_decorators,
    default_debug_uncolored_log_end,
    default_debug_uncolored_log_start,
    default_options_colored_help,
    default_options_uncolored_help,
)

from .conftest import walk_commands


@pytest.mark.once
def test_module_root_declarations():
    """Verify ``click_extra.__all__`` is a superset of click and cloup.

    Sort order is enforced by ``ruff`` (RUF022).
    """
    click_extra_members = set(click_extra.__all__)

    # ``annotations`` is the ``from __future__ import annotations`` binding
    # click's ``__init__`` leaves behind: a namespace artifact, not real API.
    click_members = {
        name
        for name, member in inspect.getmembers(click)
        if not name.startswith("_")
        and not inspect.ismodule(member)
        and name != "annotations"
    }
    assert click_members <= click_extra_members

    # Cloup also lists Click's deprecated names, which click-extra forwards on
    # access instead of declaring.
    cloup_members = {
        m
        for m in cloup.__all__
        if not m.startswith("_") and m not in click_extra._DEPRECATED_CLICK_EXPORTS
    }
    assert cloup_members <= click_extra_members


@pytest.mark.parametrize("name", sorted(click_extra._DEPRECATED_CLICK_EXPORTS))
def test_deprecated_click_exports_are_forwarded(name):
    """Click's deprecated names resolve to Click's objects, never bound eagerly.

    A binding would bypass Click's deprecation shim, and fetching it at import
    time would warn in every program importing click-extra. Whether Click warns
    on access depends on its version, so only the forwarding is checked.

    Click 9 removes the five names, and click-extra then serves none of them.
    """
    assert name not in vars(click_extra)
    with warnings.catch_warnings():
        warnings.simplefilter("ignore", DeprecationWarning)
        if hasattr(click, name):
            assert getattr(click_extra, name) is getattr(click, name)
        else:
            with pytest.raises(AttributeError):
                getattr(click_extra, name)


@pytest.mark.parametrize(
    "statement", ["import click_extra", "from click_extra import *"]
)
def test_import_raises_no_deprecation_warning(statement):
    """Importing the package sets off no deprecation warning.

    Cloup lists Click's deprecated names in its ``__all__``, so a plain star
    import of cloup fetches each of them, and Click warns once per name. A star
    import of click-extra would do the same for any such name its own
    ``__all__`` declared.

    Runs on every cell of the matrix, not as a ``once`` test: a deprecation
    shows first on the cells tracking the development branches of Click and
    Cloup, like the warning Click raises when a class is created with an
    override of a member it retired.
    """
    process = run(
        (sys.executable, "-W", "error::DeprecationWarning", "-c", statement),
        capture_output=True,
        text=True,
        check=False,
    )
    assert process.returncode == 0, process.stderr


@pytest.mark.once
def test_public_namespace_integrity():
    """The package namespace and ``__all__`` agree: nothing missing or extra.

    click ships no ``__all__``, so its star import would otherwise leak every
    submodule bound by click's ``__init__`` (``click.core``, ``click.globals``,
    ...) into the package namespace, handing out click's un-enhanced classes
    and shadowing the ``globals`` builtin. Those bindings are scrubbed at the
    end of ``click_extra/__init__.py``: verify the scrub held, that every
    public binding is declared in ``__all__``, and that every declared name
    resolves (eagerly, lazily, or as one of our own submodules).
    """
    foreign_modules = {
        name
        for name, value in vars(click_extra).items()
        if inspect.ismodule(value) and not value.__name__.startswith("click_extra.")
    }
    assert not foreign_modules

    # TYPE_CHECKING is the module's own typing idiom, not API. Lazy test
    # tooling cached by an earlier access is fine: those names are declared.
    public = {
        name
        for name, value in vars(click_extra).items()
        if not name.startswith("_")
        and not inspect.ismodule(value)
        and name != "TYPE_CHECKING"
    }
    assert public <= set(click_extra.__all__)

    for name in click_extra.__all__:
        getattr(click_extra, name)


@pytest.mark.once
def test_no_debugger_ballast_on_import():
    """Importing the package must not load the test tooling nor the debugger stack.

    ``click_extra.testing`` imports ``click.testing``, whose module-level
    ``import pdb`` cascades into asyncio and the ``_pyrepl`` machinery on
    Python 3.13+. Loaded eagerly, that chain ends up bundled into every
    Nuitka-compiled CLI binary, so the test tooling is exported lazily: check
    from a pristine interpreter that none of it leaks at import time.
    """
    ballast = (
        "click.testing",
        "click_extra.test_suite",
        "click_extra.testing",
        "pdb",
        "bdb",
        "asyncio",
        "_pyrepl",
    )
    probe = (
        "import sys; import click_extra; "
        f"leaked = [m for m in {ballast!r} if m in sys.modules]; "
        "assert not leaked, f'leaked at import time: {leaked}'"
    )
    process = run(
        (sys.executable, "-c", probe), capture_output=True, text=True, check=False
    )
    assert process.returncode == 0, process.stderr


CLOUP_METADATA_PROBE_VERSION = (4, 0, 0)
"""Last cloup release importing `importlib.metadata` at module scope.

Up to this release, cloup reads Click's version at import time, which loads
`importlib.metadata` and the `email` tree behind it.
[janluke/cloup#242](https://github.com/janluke/cloup/pull/242) removes that
probe, so any later cloup keeps both off the startup path.
"""


@pytest.mark.once
def test_no_heavy_dependency_ballast_on_startup():
    """Importing the package and rendering a ``--help`` must not load the
    dependencies the package defers.

    Each module below is imported where it is used rather than at module scope,
    so that a CLI pays for it only on the code path that needs it: see the
    deferred-imports house rule in ``AGENTS.md``. The probe runs a hello-world
    through decoration and ``--help`` in a pristine interpreter, since pytest
    itself has most of these loaded already.

    ``importlib.metadata`` and the ``email`` tree it drags in join the list
    above ``CLOUP_METADATA_PROBE_VERSION`` only: up to that release, cloup
    imports them at module scope itself.
    """
    ballast: tuple[str, ...] = (
        "click._termui_impl",
        "concurrent.futures",
        "configparser",
        "difflib",
        "extra_platforms",
        "plistlib",
        "requests",
        "sqlite3",
        "subprocess",
        "sysconfig",
        "tabulate",
        "tempfile",
        "termios",
        "tomllib",
        "tty",
        "wcmatch",
        "wcwidth",
        "xml",
        "yaml",
    )
    if (
        tuple(int(p) for p in importlib.metadata.version("cloup").split(".")[:3])
        > CLOUP_METADATA_PROBE_VERSION
    ):
        ballast += ("email", "importlib.metadata")
    probe = (
        "import sys\n"
        "from click_extra import command\n"
        "@command\n"
        "def hello():\n"
        "    pass\n"
        "hello.main(['--help'], prog_name='hello', standalone_mode=False)\n"
        "loaded = set(sys.modules)\n"
        f"leaked = [m for m in {ballast!r} "
        "if m in loaded or any(n.startswith(m + '.') for n in loaded)]\n"
        "assert not leaked, f'loaded at startup: {leaked}'\n"
    )
    process = run(
        (sys.executable, "-c", probe), capture_output=True, text=True, check=False
    )
    assert process.returncode == 0, process.stderr


@pytest.mark.once
def test_import_module_budget():
    """``import click_extra`` stays within a module-count budget.

    A coarse net under the denylist above: a new eager import of a dependency
    with a deep tree shows up here as a jump of tens of modules, whichever
    package it comes from. Measured at 264 modules on Python 3.14 and cloup
    4.0.0; the budget leaves room for the platform and version differences of
    the stdlib.
    """
    probe = "import sys; import click_extra; print(len(sys.modules))"
    process = run(
        (sys.executable, "-c", probe), capture_output=True, text=True, check=False
    )
    assert process.returncode == 0, process.stderr
    loaded = int(process.stdout)
    assert loaded <= 300, f"import click_extra loaded {loaded} modules"


STARTUP_RATIO_TO_CLICK = 3.0
"""Most a hello-world ``--help`` of click-extra may take, as a multiple of Click's.

Measured at 2.4 on Python 3.14 with Click 8.5.0, for the `10.0.0` release.
"""

HELLO_CLICK = '''\
import click


@click.command()
@click.option("--name", default="World", help="The person to greet.")
def hello(name):
    """Simple program that greets NAME."""
    click.echo(f"Hello, {name}!")


if __name__ == "__main__":
    hello()
'''
"""The hello-world CLI the startup comparison times, written with Click."""


@pytest.mark.once
def test_startup_time_stays_within_a_ratio_of_click(tmp_path):
    """A hello-world ``--help`` takes at most a few times as long as Click's own.

    Milliseconds depend on the runner, so the bound is relative: both CLIs run in
    alternation in fresh interpreters, and the best run of each is compared, as
    the one a loaded runner disturbs least. The children run without the color
    and coverage variables, which would add work to one side only.
    """
    sources = {
        "click": HELLO_CLICK,
        "click-extra": HELLO_CLICK.replace(
            "import click\n", "import click_extra as click\n"
        ).replace("@click.command()", "@click.command"),
    }
    scripts = {}
    for name, source in sources.items():
        script = tmp_path / f"{name.replace('-', '_')}_hello.py"
        script.write_text(source, encoding="UTF-8")
        scripts[name] = script
    ignored = {"COVERAGE_PROCESS_START", "FORCE_COLOR", "LLM", "NO_COLOR"}
    env = {key: value for key, value in os.environ.items() if key not in ignored}

    def timed(script):
        start = time.perf_counter()
        process = run(
            (sys.executable, str(script), "--help"),
            capture_output=True,
            env=env,
            check=False,
        )
        elapsed = time.perf_counter() - start
        assert process.returncode == 0, process.stderr
        return elapsed

    # Warm up the bytecode cache of both before timing.
    for script in scripts.values():
        timed(script)
    best = dict.fromkeys(scripts, float("inf"))
    for index in range(15):
        names = list(scripts)
        if index % 2:
            names.reverse()
        for name in names:
            best[name] = min(best[name], timed(scripts[name]))

    ratio = best["click-extra"] / best["click"]
    assert ratio <= STARTUP_RATIO_TO_CLICK, (
        f"click-extra --help took {best['click-extra'] * 1000:.1f} ms,"
        f" {ratio:.2f} times Click's {best['click'] * 1000:.1f} ms"
    )


@pytest.mark.once
def test_lazy_test_tooling_exports():
    """The lazy test-tooling names resolve, cache, and show up in ``dir()``."""
    assert "CliRunner" in dir(click_extra)
    assert "run_test_suite" in dir(click_extra)

    from click_extra import CliRunner, testing

    assert CliRunner is testing.CliRunner
    # First access caches the symbol in the module namespace, bypassing the
    # PEP 562 hook for later lookups.
    assert "CliRunner" in vars(click_extra)
    assert click_extra.run_test_suite is click_extra.test_suite.run_test_suite


@pytest.mark.once
def test_lazy_converter_exports():
    """The converter names resolve on first access, off the startup path.

    Checked in a pristine interpreter, since another test may have imported the
    converters already.
    """
    probe = (
        "import sys; import click_extra\n"
        "modules = ('click_extra.markdown', 'click_extra.prebake', "
        "'click_extra.project')\n"
        "leaked = [m for m in modules if m in sys.modules]\n"
        "assert not leaked, f'loaded at import time: {leaked}'\n"
        "assert 'convert_source' in dir(click_extra)\n"
        "from click_extra import convert_source, detect_source_package\n"
        "from click_extra.markdown import myst\n"
        "from click_extra import project\n"
        "assert convert_source is myst.convert_source\n"
        "assert detect_source_package is project.detect_source_package\n"
        "assert 'convert_source' in vars(click_extra)\n"
    )
    process = run(
        (sys.executable, "-c", probe), capture_output=True, text=True, check=False
    )
    assert process.returncode == 0, process.stderr


LAZY_REGISTRIES = (
    "_LAZY_BUG_REPORT",
    "_LAZY_CAPTURES",
    "_LAZY_CONVERTERS",
    "_LAZY_DISPLAYS",
    "_LAZY_TEST_TOOLING",
)
"""The registries of names the package root serves through its `__getattr__`."""


def _typed_root_names() -> set[str]:
    """The names that the `TYPE_CHECKING` block of `click_extra/__init__.py` imports."""
    return {
        alias.asname or alias.name
        for node in ast.parse(inspect.getsource(click_extra)).body
        if isinstance(node, ast.If)
        and isinstance(node.test, ast.Name)
        and node.test.id == "TYPE_CHECKING"
        for child in ast.walk(node)
        if isinstance(child, ast.ImportFrom)
        for alias in child.names
    }


@pytest.mark.once
@pytest.mark.parametrize("registry", LAZY_REGISTRIES)
def test_lazy_exports_are_declared_and_typed(registry):
    """Each lazy name is in ``__all__``, typed, and resolves to its source object.

    A lazy name has no binding until its first access, so the ``TYPE_CHECKING``
    import in ``click_extra/__init__.py`` is what shows it to type checkers.
    """
    typed = _typed_root_names()
    for name, module in getattr(click_extra, registry).items():
        assert name in click_extra.__all__, name
        assert name in typed, f"{name} has no TYPE_CHECKING import"
        source = importlib.import_module(f"click_extra.{module}")
        assert getattr(click_extra, name) is getattr(source, name), name


@pytest.mark.once
def test_reimplemented_exports_are_typed():
    """Each Click or Cloup name that click-extra re-implements is typed as its own.

    The star imports of `click` and `cloup` bind their names before the package
    root imports its own, and a type checker like mypy keeps the first binding of
    a name. So a re-implemented name needs a `TYPE_CHECKING` import ahead of the
    star imports. Without it, such a checker reads `from click_extra import group`
    as Click's `group`, and the group it decorates as a `click.Group`.
    """
    star_bound = {name for name in vars(click) if not name.startswith("_")}
    star_bound.update(cloup.__all__)
    typed = _typed_root_names()
    untyped = sorted(
        name
        for node in ast.parse(inspect.getsource(click_extra)).body
        if isinstance(node, ast.ImportFrom) and node.level
        for name in (alias.asname or alias.name for alias in node.names)
        if name in star_bound
        and name not in typed
        and getattr(click_extra, name)
        not in (getattr(click, name, None), getattr(cloup, name, None))
    )
    assert not untyped, f"No TYPE_CHECKING import for: {', '.join(untyped)}"


@pytest.mark.once
def test_lazy_export_modules_stay_off_startup():
    """``import click_extra`` loads none of the modules the lazy names live in.

    Checked in a pristine interpreter, since other tests have imported them.
    """
    modules = sorted({
        f"click_extra.{module}"
        for registry in LAZY_REGISTRIES
        for module in getattr(click_extra, registry).values()
    })
    probe = (
        "import sys; import click_extra\n"
        f"leaked = [m for m in {modules!r} if m in sys.modules]\n"
        "assert not leaked, f'loaded at import time: {leaked}'\n"
    )
    process = run(
        (sys.executable, "-c", probe), capture_output=True, text=True, check=False
    )
    assert process.returncode == 0, process.stderr


@pytest.mark.once
def test_lazy_export_modules_are_visible_to_freezers():
    """Each module a lazy name lives in has an import statement in a function.

    Nuitka bundles what a live import statement names. It drops the
    `TYPE_CHECKING` block as dead code, and cannot follow a computed
    `import_module()` call, so a module missing here is missing from every
    binary built on click-extra, which then crashes on the lazy name.
    """
    imported = {
        ".".join(filter(None, (node.module, alias.name)))
        for function in ast.walk(ast.parse(inspect.getsource(click_extra)))
        if isinstance(function, ast.FunctionDef)
        for node in ast.walk(function)
        if isinstance(node, ast.ImportFrom) and node.level == 1
        for alias in node.names
    }
    modules = {
        module
        for registry in LAZY_REGISTRIES
        for module in getattr(click_extra, registry).values()
    }
    assert not modules - imported, sorted(modules - imported)


@pytest.fixture
def all_command_cli():
    """A CLI that is mixing all variations and flavors of subcommands."""

    def versioned_extra_params():
        params = default_params()
        for p in params:
            if isinstance(p, VersionOption):
                p.version = "2021.10.08"
        return params

    @group(params=versioned_extra_params)
    def command_cli1():
        echo("It works!")

    @command_cli1.command()
    def default_subcommand():
        echo("Run default subcommand...")

    @command
    def click_extra_subcommand():
        echo("Run click-extra subcommand...")

    @cloup.command()
    def cloup_subcommand():
        echo("Run cloup subcommand...")

    @click.command
    def click_subcommand():
        echo("Run click subcommand...")

    command_cli1.section(
        "Subcommand group",
        click_extra_subcommand,
        cloup_subcommand,
        click_subcommand,
    )

    return command_cli1


help_screen = (
    r"Usage: command-cli1 \[OPTIONS\] COMMAND \[ARGS\]\.\.\.\n"
    r"\n"
    r"Options:\n"
    rf"{default_options_uncolored_help}"
    r"\n"
    r"Subcommand group:\n"
    r"  click-extra-subcommand\n"
    r"  cloup-subcommand\n"
    r"  click-subcommand\n"
    r"\n"
    r"Other commands:\n"
    r"  default-subcommand\n"
    r"  help +Show help for a command\.\n"
)


def test_unknown_option(invoke, all_command_cli):
    result = invoke(all_command_cli, "--blah")
    assert not result.stdout
    assert "No such option" in result.stderr
    assert result.exit_code == 2


@pytest.mark.parametrize(
    ("cli_options", "args", "exit_code", "expected_fragment"),
    [
        pytest.param(
            {"--alpha/-a": True},
            ["-dbgwrong"],
            2,
            "-dbgwrong",
            id="full_token_no_match",
        ),
        pytest.param(
            {"--debug/-d": True},
            ["--deubg"],
            2,
            "--deubg",
            id="long_option_typo_suggest",
        ),
        pytest.param(
            {"-a": True, "-b": True, "-c": True},
            ["-abc"],
            0,
            "a=True b=True c=True",
            id="combining_still_works",
        ),
        pytest.param(
            {"-a": True, "-b": True},
            ["-abZ"],
            2,
            "-Z",
            id="combining_error_on_later_char",
        ),
    ],
)
def test_short_option_error_enhancement(
    invoke,
    cli_options,
    args,
    exit_code,
    expected_fragment,
):
    """``Command.parse_args`` improves error messages for single-dash
    multi-character tokens whose first character is not a registered short
    option.  Vanilla Click would split ``-dbgwrong`` character by character and
    report "No such option: -d"; we re-raise with the full token and close-match
    suggestions instead.

    The enhancement must not interfere with valid ``-abc``-style combining or
    with the per-character diagnostic when a *later* character is unknown.

    Upstream context: https://github.com/pallets/click/issues/2779
    """
    # Build a minimal CLI from the option spec.
    params = []
    param_names = []
    for spec, is_flag in cli_options.items():
        opts = spec.split("/")
        # Derive the Python parameter name from the longest option.
        name = max(opts, key=len).lstrip("-").replace("-", "_")  # ty: ignore[missing-attribute]
        param_names.append(name)
        params.append(click_extra.option(*opts, is_flag=is_flag))

    def callback(**kwargs):
        parts = " ".join(f"{k}={v}" for k, v in kwargs.items())
        click_extra.echo(parts)

    # Apply option decorators, then the command decorator.
    decorated = callback
    for param in reversed(params):
        decorated = param(decorated)
    cli = click_extra.command()(decorated)

    result = invoke(cli, *args)
    assert result.exit_code == exit_code
    output = result.output if exit_code == 0 else result.stderr
    assert expected_fragment in output


def test_unknown_command(invoke, all_command_cli):
    result = invoke(all_command_cli, "blah")
    assert not result.stdout
    assert "Error: No such command 'blah'." in result.stderr
    assert result.exit_code == 2


def test_required_command(invoke, all_command_cli, assert_output_regex):
    result = invoke(all_command_cli, "--verbosity", "DEBUG", color=False)
    # In debug mode, the version is always printed.
    assert not result.stdout
    assert_output_regex(
        result.stderr,
        (
            rf"{default_debug_uncolored_log_start}"
            rf"{default_debug_uncolored_log_end}"
            r"Usage: command-cli1 \[OPTIONS\] COMMAND \[ARGS\]\.\.\.\n"
            r"Try 'command-cli1 --help' for help\.\n"
            r"\n"
            r"Error: Missing command\.\n"
        ),
    )
    assert result.exit_code == 2


@pytest.mark.parametrize(("param", "exit_code"), ((None, 2), ("-h", 0), ("--help", 0)))
def test_group_help(invoke, all_command_cli, param, exit_code, assert_output_regex):
    result = invoke(all_command_cli, param, color=False)
    assert "It works!" not in result.stdout
    if exit_code == 2:
        assert_output_regex(result.stderr, help_screen)
    else:
        assert_output_regex(result.stdout, help_screen)
        assert not result.stderr
    assert result.exit_code == exit_code


@pytest.mark.parametrize(
    ("params", "exit_code", "expect_help", "expect_empty_stderr"),
    (
        (("--help", "--version"), 0, True, True),
        # --version takes precedence over --help.
        (("--version", "--help"), 0, False, True),
        (("--help", "blah"), 0, True, True),
        (("--help", "--verbosity", "DEBUG"), 0, True, True),
        # stderr will contain DEBUG log messages.
        (("--verbosity", "DEBUG", "--help"), 0, True, False),
        (("--help", "--config", "random.toml"), 0, True, True),
        # Config file does not exist and stderr will contain the error message.
        (("--config", "random.toml", "--help"), 2, False, False),
    ),
)
def test_help_eagerness(
    invoke,
    all_command_cli,
    params,
    exit_code,
    expect_help,
    expect_empty_stderr,
    assert_output_regex,
):
    """See:
    https://click.palletsprojects.com/en/stable/click-concepts/#callback-evaluation-order
    """
    result = invoke(all_command_cli, params, color=False)
    assert "It works!" not in result.stdout
    if expect_help:
        assert_output_regex(result.stdout, help_screen)
    elif result.stdout:
        with pytest.raises(AssertionError):
            assert_output_regex(result.stdout, help_screen)
    if expect_empty_stderr:
        assert not result.stderr
    else:
        assert result.stderr
    assert result.exit_code == exit_code


def test_help_custom_name(invoke):
    """Removes the ``-h`` short option as we reserve it for a custom ``-h/--header`` option.

    See: https://github.com/kdeldycke/mail-deduplicate/issues/762
    """

    @command(context_settings={"help_option_names": ("--help",)})
    @option("-h", "--header", is_flag=True)
    def cli(header):
        echo(f"--header is {header}")

    result = invoke(cli, "--help", color=False)
    assert "-h, --header" in result.stdout
    assert "-h, --help" not in result.stdout
    assert "--help" in result.stdout
    assert not result.stderr
    assert result.exit_code == 0


@pytest.mark.parametrize(
    "cmd_id",
    (
        "default-subcommand",
        "click-extra-subcommand",
        "cloup-subcommand",
        "click-subcommand",
    ),
)
@pytest.mark.parametrize("param", ("-h", "--help"))
def test_subcommand_help(invoke, all_command_cli, cmd_id, param, assert_output_regex):
    # Force color: under the GNU auto default, piped output (like this runner) is
    # left uncolored, but here we exercise the colored rendering of extra commands.
    result = invoke(all_command_cli, cmd_id, param, force_color=True)

    colored_help_header = (
        r"It works!\n"
        r"\x1b\[94m\x1b\[4mUsage:\x1b\[0m "
        r"\x1b\[1mcommand-cli1\x1b\[0m "
        rf"\x1b\[36m\x1b\[1m{cmd_id}\x1b\[0m"
        r" \x1b\[36m\x1b\[2m\x1b\[3m\[OPTIONS\]\x1b\[0m\n"
        r"\n"
        r"\x1b\[94m\x1b\[4mOptions:\x1b\[0m\n"
    )
    # Extra sucommands are colored and include all extra options.
    if cmd_id == "click-extra-subcommand":
        assert_output_regex(
            result.stdout,
            rf"{colored_help_header}{default_options_colored_help}",
        )

    # Default subcommand inherits from extra family and is colored, but does not include
    # extra options.
    elif cmd_id == "default-subcommand":
        assert_output_regex(
            result.stdout,
            (
                rf"{colored_help_header}"
                r"  \x1b\[36m\x1b\[1m-h\x1b\[0m, \x1b\[36m\x1b\[1m--help\x1b\[0m"
                r"  Show this message and exit\.\n"
            ),
        )

    # Non-extra subcommands are not colored.
    else:
        assert result.stdout == dedent(
            f"""\
            It works!
            Usage: command-cli1 {cmd_id} [OPTIONS]

            Options:
              -h, --help  Show this message and exit.
            """,
        )

    assert result.exit_code == 0
    assert not result.stderr


@pytest.mark.parametrize("cmd_id", ("default", "click-extra", "cloup", "click"))
def test_subcommand_execution(invoke, all_command_cli, cmd_id):
    result = invoke(all_command_cli, f"{cmd_id}-subcommand", color=False)
    assert result.stdout == dedent(
        f"""\
        It works!
        Run {cmd_id} subcommand...
        """,
    )
    assert not result.stderr
    assert result.exit_code == 0


def test_integrated_version_value(invoke, all_command_cli):
    result = invoke(all_command_cli, "--version", color=False)
    assert result.stdout == "command-cli1, version 2021.10.08\n"
    assert not result.stderr
    assert result.exit_code == 0


@pytest.mark.parametrize(
    "cmd_decorator",
    command_decorators(no_click=True, no_cloup=True, with_parenthesis=False),
)
@pytest.mark.parametrize("param", ("-h", "--help"))
def test_colored_bare_help(invoke, cmd_decorator, param):
    """Extra decorators are always colored.

    Even when stripped of their default parameters, as reported in:
    https://github.com/kdeldycke/click-extra/issues/534
    https://github.com/kdeldycke/click-extra/pull/543
    """

    @cmd_decorator(params=None)
    def bare_cli():
        pass

    # Force color: with the GNU auto default, piped output is uncolored, but this
    # test asserts the extra formatter still colorizes even a bare command.
    result = invoke(bare_cli, param, force_color=True)
    assert (
        "\n"
        "\x1b[94m\x1b[4mOptions:\x1b[0m\n"
        "  \x1b[36m\x1b[1m-h\x1b[0m, \x1b[36m\x1b[1m--help\x1b[0m  Show this message and exit.\n"
    ) in result.stdout
    assert not result.stderr
    assert result.exit_code == 0


def test_duplicate_option(invoke):
    """
    See:
    - https://kdeldycke.github.io/click-extra/commands.html#change-default-options
    - https://github.com/kdeldycke/click-extra/issues/232
    """

    @command
    @version_option(fields={"version": "0.1"})
    def cli():
        pass

    result = invoke(cli, "--help", color=False)
    version_line = "  --version                    Show the version and exit.\n"
    # The CLI's own --version opens its section, ungrouped alongside --help, and
    # replaces the default one of the introspection section.
    assert result.stdout.startswith(
        "Usage: cli [OPTIONS]\n"
        "\n"
        "Options:\n"
        f"{version_line}"
        "  -h, --help                   Show this message and exit.\n"
    )
    assert result.stdout.count(version_line) == 1
    assert not result.stderr
    assert result.exit_code == 0


@pytest.mark.parametrize(
    ("option_decorator", "spelling"),
    [
        pytest.param(color_option, "--color", id="color"),
        pytest.param(table_format_option, "--table-format", id="table-format"),
        pytest.param(verbosity_option, "--verbosity", id="verbosity"),
        pytest.param(version_option, "--version", id="version"),
    ],
)
def test_declared_option_replaces_default_option(option_decorator, spelling):
    """An option declared with the name of a default option replaces it.

    Two options with one name make Click 8 warn, and the parser rewrite of Click 9
    raise a `TypeError`.
    """

    @command
    @option_decorator
    def cli():
        pass

    holders = [param for param in cli.params if spelling in param.opts]
    assert len(holders) == 1
    assert holders[0] not in _DEFAULT_PARAMS

    with warnings.catch_warnings():
        warnings.simplefilter("error", UserWarning)
        cli.get_params(click.Context(cli))


def test_no_option_leaks_between_subcommands(invoke, assert_output_regex):
    """As reported in https://github.com/kdeldycke/click-extra/issues/489."""

    @click.group
    def cli():
        echo("Run cli...")

    @command
    @click.option("--one")
    def foo():
        echo("Run foo...")

    @command(short_help="Bar subcommand.")
    @click.option("--two")
    def bar():
        echo("Run bar...")

    cli.add_command(foo)
    cli.add_command(bar)

    result = invoke(cli, "--help", color=False)
    assert result.stdout == dedent(
        """\
        Usage: cli [OPTIONS] COMMAND [ARGS]...

        Options:
          --help  Show this message and exit.

        Commands:
          bar  Bar subcommand.
          foo
        """,
    )
    assert not result.stderr
    assert result.exit_code == 0

    result = invoke(cli, "foo", "--help", color=False)
    assert_output_regex(
        result.stdout,
        (
            r"Run cli\.\.\.\n"
            r"Usage: cli foo \[OPTIONS\]\n"
            r"\n"
            r"Options:\n"
            r"  --one TEXT\n"
            rf"{default_options_uncolored_help}"
        ),
    )
    assert not result.stderr
    assert result.exit_code == 0

    result = invoke(cli, "bar", "--help", color=False)
    assert_output_regex(
        result.stdout,
        (
            r"Run cli\.\.\.\n"
            r"Usage: cli bar \[OPTIONS\]\n"
            r"\n"
            r"Options:\n"
            r"  --two TEXT\n"
            rf"{default_options_uncolored_help}"
        ),
    )
    assert not result.stderr
    assert result.exit_code == 0


def test_option_group_integration(invoke, assert_output_regex):
    # Mix regular and grouped options
    @group
    @option_group(
        "Group 1",
        click.option("-a", "--opt1"),
        option("-b", "--opt2"),
    )
    @click.option("-c", "--opt3")
    @option("-d", "--opt4")
    def command_cli2(opt1, opt2, opt3, opt4):
        echo("It works!")

    @command_cli2.command()
    def default_command():
        echo("Run command...")

    # Remove colors to simplify output comparison.
    result = invoke(command_cli2, "--help", color=False)
    assert_output_regex(
        result.stdout,
        (
            r"Usage: command-cli2 \[OPTIONS\] COMMAND \[ARGS\]\.\.\.\n"
            r"\n"
            r"Group 1:\n"
            r"  -a, --opt1 TEXT\n"
            r"  -b, --opt2 TEXT\n"
            r"\n"
            r"Other options:\n"
            r"  -c, --opt3 TEXT\n"
            r"  -d, --opt4 TEXT\n"
            rf"{default_options_uncolored_help}"
            r"\n"
            r"Commands:\n"
            r"  default\n"
            r"  help +Show help for a command\.\n"
        ),
    )
    assert "It works!" not in result.stdout
    assert not result.stderr
    assert result.exit_code == 0


@pytest.mark.parametrize(
    ("cmd_decorator", "ctx_settings", "expected_help"),
    (
        # Click does not show all envvar in the help screen by default, unless
        # specifficaly set on an option.
        (
            click.command,
            {},
            "  --flag1\n  --flag2  [env var: custom2]\n  --flag3\n",
        ),
        # Click Extra defaults to let each option choose its own show_envvar value.
        (
            command,
            {},
            "  --flag1\n"
            "  --flag2                      [env var: "
            + ("CUSTOM2" if os.name == "nt" else "custom2")
            + ", CLI_FLAG2]\n"
            "  --flag3\n",
        ),
        # Click Extra allow bypassing its global show_envvar setting.
        (
            command,
            {"show_envvar": None},
            "  --flag1\n"
            "  --flag2                      [env var: "
            + ("CUSTOM2" if os.name == "nt" else "custom2")
            + ", CLI_FLAG2]\n"
            "  --flag3\n",
        ),
        # Click Extra force the show_envvar value on all options.
        (
            command,
            {"show_envvar": True},
            "  --flag1                      [env var: "
            + ("CUSTOM1" if os.name == "nt" else "custom1")
            + ", CLI_FLAG1]\n"
            "  --flag2                      [env var: "
            + ("CUSTOM2" if os.name == "nt" else "custom2")
            + ", CLI_FLAG2]\n"
            "  --flag3                      [env var: "
            + ("CUSTOM3" if os.name == "nt" else "custom3")
            + ", CLI_FLAG3]\n",
        ),
        (
            command,
            {"show_envvar": False},
            "  --flag1\n  --flag2\n  --flag3\n",
        ),
    ),
)
def test_show_envvar_parameter(invoke, cmd_decorator, ctx_settings, expected_help):
    @cmd_decorator(context_settings=ctx_settings)
    @option("--flag1", is_flag=True, envvar=["custom1"])
    @option("--flag2", is_flag=True, envvar=["custom2"], show_envvar=True)
    @option("--flag3", is_flag=True, envvar=["custom3"], show_envvar=False)
    def cli():
        pass

    # Remove colors to simplify output comparison.
    result = invoke(cli, "--help", color=False)
    assert expected_help in result.stdout
    assert not result.stderr
    assert result.exit_code == 0


@pytest.mark.parametrize(
    ("ctx_settings", "expected"),
    (
        # Click Extra leaves each option's show_choices untouched by default.
        ({}, (True, True, False)),
        ({"show_choices": None}, (True, True, False)),
        # Click Extra forces the show_choices value on all options when set.
        ({"show_choices": True}, (True, True, True)),
        ({"show_choices": False}, (False, False, False)),
    ),
)
def test_show_choices_parameter(ctx_settings, expected):
    """The show_choices context setting is forced on every option when set."""

    @command(context_settings=ctx_settings)
    @option("--opt1", prompt=True, type=click.Choice(["a", "b"]))
    @option("--opt2", prompt=True, type=click.Choice(["a", "b"]), show_choices=True)
    @option("--opt3", prompt=True, type=click.Choice(["a", "b"]), show_choices=False)
    def cli():
        pass

    resolved = {
        param.name: param.show_choices
        for param in cli.params
        if isinstance(param, click.Option)
    }
    assert (resolved["opt1"], resolved["opt2"], resolved["opt3"]) == expected


def test_raw_args(invoke):
    """Raw args are expected to be scoped in subcommands."""

    @group
    @option("--dummy-flag/--no-flag")
    @pass_context
    def my_cli(ctx, dummy_flag):
        echo("-- Group output --")
        echo(f"dummy_flag is {dummy_flag!r}")
        echo(f"Raw parameters: {ctx.meta.get('click_extra.raw_args', [])}")

    @my_cli.command()
    @pass_context
    @option("--int-param", type=int, default=10)
    def subcommand(ctx, int_param):
        echo("-- Subcommand output --")
        echo(f"int_parameter is {int_param!r}")
        echo(f"Raw parameters: {ctx.meta.get('click_extra.raw_args', [])}")

    result = invoke(my_cli, "--dummy-flag", "subcommand", "--int-param", "33")
    assert result.stdout == dedent(
        """\
        -- Group output --
        dummy_flag is True
        Raw parameters: ['--dummy-flag', 'subcommand', '--int-param', '33']
        -- Subcommand output --
        int_parameter is 33
        Raw parameters: ['--int-param', '33']
        """,
    )
    assert not result.stderr
    assert result.exit_code == 0


def test_group_command_takes_the_options_of_command():
    """`Group.command` passes the options of Click Extra's `Command` on.

    Cloup types the method without them, so the override serves the type checker.
    The subcommand still comes from `command_class`, with its examples.
    """

    @group()
    def orchard():
        pass

    @orchard.command(examples=(("Pick a mango", "orchard pick mango"),))
    def pick():
        pass

    assert isinstance(pick, click_extra.Command)
    assert pick.examples == (("Pick a mango", "orchard pick mango"),)


def test_group_group_takes_the_options_of_group():
    """`Group.group` passes the options of Click Extra's `Group` on.

    Cloup types the method without them, so the override serves the type checker.
    The subgroup still takes the class of its parent, with its examples.
    """

    @group()
    def orchard():
        pass

    @orchard.group(examples=(("Prune a pear", "orchard prune pear"),))
    def prune():
        pass

    assert type(prune) is type(orchard)
    assert prune.examples == (("Prune a pear", "orchard prune pear"),)


@pytest.mark.parametrize(
    "lazy_cmd_decorator",
    (
        "@click.command",
        "@click_extra.command",
        "@cloup.command()",
    ),
)
@pytest.mark.parametrize(
    "lazy_group_decorator",
    (
        "@click.group(cls=LazyGroup,",
        "@cloup.group(cls=LazyGroup,",
        "@click_extra.group(cls=LazyGroup,",
    ),
)
def test_lazy_group(invoke, tmp_path, lazy_cmd_decorator, lazy_group_decorator):
    """Test extends the `snippet from Click documentation
    <https://click.palletsprojects.com/en/stable/complex/#using-lazygroup-to-define-a-cli>`_.
    """

    (tmp_path / "foo_cmd.py").write_text(
        dedent(
            f"""
            import click
            import cloup
            import click_extra

            from click import echo, option


            print("<foo_cmd module loaded>")

            {lazy_cmd_decorator}
            @option("--foo-param", default=5)
            def foo_cli(foo_param):
                echo(f"foo_param = {{foo_param}}")
            """
        ),
        encoding="UTF-8",
    )

    (tmp_path / "fur_cmd.py").write_text(
        dedent(
            f"""
            import click
            import cloup
            import click_extra

            from click import echo, option


            print("<fur_cmd module loaded>")

            {lazy_cmd_decorator}
            @option("--fur-param", default=7)
            def fur_cli(fur_param):
                echo(f"fur_param = {{fur_param}}")
            """
        ),
        encoding="UTF-8",
    )

    (tmp_path / "bar_cmd.py").write_text(
        dedent(
            f"""
            import click
            import cloup
            import click_extra

            from click import echo, option
            from click_extra import LazyGroup


            print("<bar_cmd module loaded>")

            {lazy_group_decorator}
                lazy_subcommands={{"baz_cmd": "baz_cmd.baz_cli"}},
                help="bar command for lazy example.",
            )
            @option("--bar-param", default=11)
            def bar_cli(bar_param):
                echo(f"bar_param = {{bar_param}}")
            """
        ),
        encoding="UTF-8",
    )

    (tmp_path / "baz_cmd.py").write_text(
        dedent(
            f"""
            import click
            import cloup
            import click_extra

            from click import echo, option


            print("<baz_cmd module loaded>")

            {lazy_cmd_decorator}
            @option("--baz-param", default=13)
            def baz_cli(baz_param):
                echo(f"baz_param = {{baz_param}}")
            """
        ),
        encoding="UTF-8",
    )

    def reset_main_cli():
        """Create the main CLI command with lazy subcommands.

        Also forces a reset of the lazy-loaded module. Else we'll have an issue
        with ``invoke()`` reusing the same CLI instance, and modules attached to it
        not getting reloaded because ``LazyGroup`` caches the resolved commands.
        """
        # Remove lazy-loaded modules from sys.modules to force reloading.
        for module_name in ["foo_cmd", "fur_cmd", "bar_cmd", "baz_cmd"]:
            sys.modules.pop(module_name, None)

        @click.group(
            cls=LazyGroup,
            lazy_subcommands={
                "foo_cmd": "foo_cmd.foo_cli",
                "fur_cmd": "fur_cmd.fur_cli",
                "bar_cmd": "bar_cmd.bar_cli",
            },
            help="main CLI command for lazy example.",
        )
        @click.option("--main-param", default=3)
        def main_cli(main_param):
            echo(f"main_param = {main_param}")

        return main_cli

    help_screen = dedent(
        """\
        Usage: main-cli [OPTIONS] COMMAND [ARGS]...

          main CLI command for lazy example.

        Options:
          --main-param INTEGER  [default: 3]
          -h, --help            Show this message and exit.

        Commands:
          bar_cmd  bar command for lazy example.
          foo_cmd
          fur_cmd
          help     Show help for a command.
        """
    )

    # Allow discoverability of the modules implementing the lazy subcommands.
    sys.path.insert(0, str(tmp_path))

    try:
        main_cli = reset_main_cli()

        # Calling --help load the modules in a stable order. Also check that the
        # subcommands are featured in the help screen. But not the nested baz_cmd.
        result = invoke(main_cli, "--help", color=False)
        assert result.stdout == (
            dedent(
                """\
                <bar_cmd module loaded>
                <foo_cmd module loaded>
                <fur_cmd module loaded>
                """
            )
            + help_screen
        )
        assert not result.stderr
        assert result.exit_code == 0

        # A second help invocation should not reload already loaded modules.
        result = invoke(main_cli, "--help", color=False)
        assert result.stdout == help_screen

        # Recreate the CLI to reset the lazy-loaded commands cache.
        main_cli = reset_main_cli()

        # Check modules are reloaded.
        result = invoke(main_cli, "--help", color=False)
        assert result.stdout == (
            dedent(
                """\
                <bar_cmd module loaded>
                <foo_cmd module loaded>
                <fur_cmd module loaded>
                """
            )
            + help_screen
        )
        assert not result.stderr
        assert result.exit_code == 0

        # Execute a lazy subcommand: no module gets loaded because it was already done
        # in the previous --help invocation.
        result = invoke(main_cli, "foo_cmd")
        assert result.stdout == dedent(
            """\
            main_param = 3
            foo_param = 5
            """
        )
        assert not result.stderr
        assert result.exit_code == 0

        # Reset the CLI.
        main_cli = reset_main_cli()

        # Execute a lazy subcommand: only the invoked module gets lazy loaded.
        result = invoke(main_cli, "--main-param", "30", "foo_cmd", "--foo-param", "50")
        assert result.stdout == dedent(
            """\
            <foo_cmd module loaded>
            main_param = 30
            foo_param = 50
            """
        )
        assert not result.stderr
        assert result.exit_code == 0

        # Execute a nested lazy subcommand.
        result = invoke(main_cli, "bar_cmd", "baz_cmd", "--baz-param", "17")
        assert result.stdout == dedent(
            """\
            <bar_cmd module loaded>
            main_param = 3
            <baz_cmd module loaded>
            bar_param = 11
            baz_param = 17
            """
        )
        assert not result.stderr
        assert result.exit_code == 0

    finally:
        sys.path.remove(str(tmp_path))


def write_produce_modules(tmp_path):
    """Write the command modules the sectioned lazy-group tests import."""
    (tmp_path / "apple_cmd.py").write_text(
        dedent(
            """
            from click_extra import command, echo


            @command
            def apple_cli():
                "Count the apples."
                echo("apples = 3")
            """
        ),
        encoding="UTF-8",
    )

    (tmp_path / "banana_cmd.py").write_text(
        dedent(
            """
            from click_extra import command, echo


            @command
            def banana_cli():
                "Count the bananas."
                echo("bananas = 5")
            """
        ),
        encoding="UTF-8",
    )

    (tmp_path / "carrot_cmd.py").write_text(
        dedent(
            """
            from click_extra import command, echo


            @command
            def carrot_cli():
                "Count the carrots."
                echo("carrots = 7")
            """
        ),
        encoding="UTF-8",
    )


def test_lazy_group_sections(invoke, tmp_path):
    """A `LazySubcommand` files its command under the section it declares."""
    write_produce_modules(tmp_path)

    fruits = cloup.Section("Fruits")
    vegetables = cloup.Section("Vegetables")

    # Sections are declared out of alphabetical order, and interleaved, to prove the
    # help screen follows declaration order instead of import order.
    @click.group(
        cls=LazyGroup,
        lazy_subcommands={
            "carrot": LazySubcommand("carrot_cmd.carrot_cli", section=vegetables),
            "apple": LazySubcommand("apple_cmd.apple_cli", section=fruits),
            "banana": LazySubcommand("banana_cmd.banana_cli", section=fruits),
        },
        help="Count the produce.",
    )
    def basket():
        pass

    sys.path.insert(0, str(tmp_path))
    try:
        result = invoke(basket, "--help", color=False)
        assert result.stdout == dedent(
            """\
            Usage: basket [OPTIONS] COMMAND [ARGS]...

              Count the produce.

            Options:
              -h, --help  Show this message and exit.

            Vegetables:
              carrot  Count the carrots.

            Fruits:
              apple   Count the apples.
              banana  Count the bananas.

            Other commands:
              help    Show help for a command.
            """
        )
        assert not result.stderr
        assert result.exit_code == 0

        # A sectioned subcommand is still invocable.
        result = invoke(basket, "banana", color=False)
        assert result.stdout == "bananas = 5\n"
        assert not result.stderr
        assert result.exit_code == 0

    finally:
        sys.path.remove(str(tmp_path))


def test_lazy_group_lists_declared_help_without_importing(invoke, tmp_path):
    """A lazy subcommand declaring its help is listed without being imported."""
    (tmp_path / "quince_cmd.py").write_text(
        dedent(
            """
            from click_extra import command, echo


            @command
            def quince_cli():
                \"\"\"Count the quinces.

                They ripen late in the season.
                \"\"\"
                echo("quinces = 2")
            """
        ),
        encoding="UTF-8",
    )

    @click.group(
        cls=LazyGroup,
        lazy_subcommands={
            "quince": LazySubcommand(
                "quince_cmd.quince_cli", short_help="Count the quinces."
            ),
        },
    )
    def orchard():
        pass

    sys.path.insert(0, str(tmp_path))
    try:
        listing = invoke(orchard, "--help", color=False)
        assert listing.exit_code == 0
        assert "  quince  Count the quinces.\n" in listing.stdout
        assert "quince_cmd" not in sys.modules

        result = invoke(orchard, "quince", color=False)
        assert result.stdout == "quinces = 2\n"
        assert "quince_cmd" in sys.modules

        # Imported, the subcommand takes the place of its stand-in, in the same
        # words.
        assert invoke(orchard, "--help", color=False).stdout == listing.stdout
    finally:
        sys.path.remove(str(tmp_path))
        sys.modules.pop("quince_cmd", None)


def test_lazy_group_keeps_a_listed_subcommand_in_place(invoke, tmp_path):
    """Importing a subcommand listed by its declared help keeps its place."""
    write_produce_modules(tmp_path)
    fruits = cloup.Section("Fruits")

    @click.group(
        cls=LazyGroup,
        lazy_subcommands={
            "banana": LazySubcommand(
                "banana_cmd.banana_cli", section=fruits, short_help="Count the bananas."
            ),
            "apple": LazySubcommand(
                "apple_cmd.apple_cli", section=fruits, short_help="Count the apples."
            ),
        },
    )
    def basket():
        pass

    sys.path.insert(0, str(tmp_path))
    try:
        listing = invoke(basket, "--help", color=False).stdout
        assert listing.index("banana") < listing.index("apple")
        assert invoke(basket, "banana", color=False).stdout == "bananas = 5\n"
        assert invoke(basket, "--help", color=False).stdout == listing
    finally:
        sys.path.remove(str(tmp_path))


def test_cli_help_imports_no_lazy_subcommand():
    """The root help of the click-extra CLI lists its lazy subcommands unimported."""
    probe = (
        "import sys\n"
        "from click_extra.cli import LAZY_SUBCOMMANDS, demo\n"
        "demo.main(['--help'], standalone_mode=False)\n"
        "modules = {spec.import_path.rpartition('.')[0]\n"
        "           for spec in LAZY_SUBCOMMANDS.values()}\n"
        "loaded = sorted(modules & set(sys.modules))\n"
        "assert not loaded, f'imported by --help: {loaded}'\n"
    )
    process = run(
        (sys.executable, "-c", probe), capture_output=True, text=True, check=False
    )
    assert process.returncode == 0, process.stderr
    for name in LAZY_SUBCOMMANDS:
        assert f"  {name} " in process.stdout


@pytest.mark.parametrize("name", sorted(LAZY_SUBCOMMANDS))
def test_cli_lazy_subcommand_lists_as_its_command(name):
    """The help a lazy subcommand declares lists it the way the command does.

    The declared text and the command's own help are two copies of one sentence:
    this fails the moment they drift apart.
    """
    spec = LAZY_SUBCOMMANDS[name]
    fresh = LazyGroup(lazy_subcommands={name: spec})
    ctx = click.Context(fresh)
    stand_in = fresh.listed_command(ctx, name)
    command = fresh.get_command(ctx, name)
    assert stand_in is not None
    assert command is not None
    assert stand_in is not command
    for limit in (20, 45, 80, 120):
        assert stand_in.get_short_help_str(limit) == command.get_short_help_str(limit)


def test_lazy_group_section_shared_with_eager_subcommand(invoke, tmp_path):
    """A `Section` can hold both eagerly and lazily registered subcommands."""
    write_produce_modules(tmp_path)

    @click_extra.command
    def cherry():
        """Count the cherries."""
        echo("cherries = 11")

    fruits = cloup.Section("Fruits", [cherry])

    @click.group(
        cls=LazyGroup,
        sections=[fruits],
        lazy_subcommands={"apple": LazySubcommand("apple_cmd.apple_cli", fruits)},
        help="Count the produce.",
    )
    def basket():
        pass

    sys.path.insert(0, str(tmp_path))
    try:
        result = invoke(basket, "--help", color=False)
        assert result.stdout == dedent(
            """\
            Usage: basket [OPTIONS] COMMAND [ARGS]...

              Count the produce.

            Options:
              -h, --help  Show this message and exit.

            Fruits:
              cherry  Count the cherries.
              apple   Count the apples.

            Other commands:
              help    Show help for a command.
            """
        )
        assert not result.stderr
        assert result.exit_code == 0

    finally:
        sys.path.remove(str(tmp_path))


def test_lazy_group_no_default_section(invoke, tmp_path):
    """`fallback_to_default_section=False` hides a subcommand but keeps it invocable."""
    write_produce_modules(tmp_path)

    @click.group(
        cls=LazyGroup,
        lazy_subcommands={
            "apple": "apple_cmd.apple_cli",
            "carrot": LazySubcommand(
                "carrot_cmd.carrot_cli",
                fallback_to_default_section=False,
            ),
        },
        help="Count the produce.",
    )
    def basket():
        pass

    sys.path.insert(0, str(tmp_path))
    try:
        result = invoke(basket, "--help", color=False)
        assert result.stdout == dedent(
            """\
            Usage: basket [OPTIONS] COMMAND [ARGS]...

              Count the produce.

            Options:
              -h, --help  Show this message and exit.

            Commands:
              apple  Count the apples.
              help   Show help for a command.
            """
        )
        assert not result.stderr
        assert result.exit_code == 0

        result = invoke(basket, "carrot", color=False)
        assert result.stdout == "carrots = 7\n"
        assert not result.stderr
        assert result.exit_code == 0

    finally:
        sys.path.remove(str(tmp_path))


def test_lazy_subcommand_normalizes_bare_import_paths(tmp_path):
    """A bare import path is normalized into a `LazySubcommand`."""

    @click.group(
        cls=LazyGroup,
        lazy_subcommands={"apple": "apple_cmd.apple_cli"},
    )
    def basket():
        pass

    assert basket.lazy_subcommands == {
        "apple": LazySubcommand(
            "apple_cmd.apple_cli",
            section=None,
            fallback_to_default_section=True,
        ),
    }


def test_decorator_overrides():
    """Ensure our decorators are not just alias of Click and Cloup ones."""

    assert click_extra.command not in (click.command, cloup.command)
    assert click_extra.group not in (click.group, cloup.group)

    assert click_extra.Option not in (click.Option, cloup.Option)
    assert issubclass(click_extra.Option, click.Option)
    assert issubclass(click_extra.Option, cloup.Option)

    assert click_extra.Argument not in (click.Argument, cloup.Argument)
    assert issubclass(click_extra.Argument, click.Argument)
    assert issubclass(click_extra.Argument, cloup.Argument)

    assert click_extra.option not in (click.option, cloup.option)
    assert click_extra.argument not in (click.argument, cloup.argument)

    assert click_extra.version_option not in (
        click.version_option,
        cloup.version_option,
    )


@pytest.mark.parametrize(
    ("klass", "should_raise"),
    (
        (click.Command, True),
        (click.Group, True),
        (cloup.Command, True),
        (cloup.Group, True),
        (click_extra.Command, False),
        (click_extra.Group, False),
        (str, True),
        (int, True),
    ),
)
def test_decorator_cls_parameter(klass, should_raise):
    """Decorators accept custom cls parameters."""

    class Custom(klass):
        pass

    context = pytest.raises(TypeError) if should_raise else nullcontext()

    with context:
        command(cls=Custom)


def test_help_shows_group_help(invoke):
    """``mycli help`` produces the same output as ``mycli --help``."""

    @group
    def cli():
        """My CLI."""

    @cli.command()
    @option("--name", help="Who to greet.")
    def greet(name):
        """Greet someone."""

    result_help = invoke(cli, "help", color=False)
    result_flag = invoke(cli, "--help", color=False)

    assert result_help.exit_code == 0
    assert result_flag.exit_code == 0
    assert result_help.stdout == result_flag.stdout


def test_help_shows_subcommand_help(invoke):
    """``mycli help greet`` matches ``mycli greet --help``."""

    @group
    def cli():
        pass

    @cli.command()
    @option("--name", help="Who to greet.")
    def greet(name):
        """Greet someone."""

    result_help = invoke(cli, "help", "greet", color=False)
    result_flag = invoke(cli, "greet", "--help", color=False)

    assert result_help.exit_code == 0
    assert result_flag.exit_code == 0
    assert result_help.stdout == result_flag.stdout


def test_help_nested_group(invoke):
    """``mycli help sub leaf`` resolves through nested groups."""

    @group
    def cli():
        pass

    @cli.group()
    def sub():
        """A sub-group."""

    @sub.command()
    @option("--count", type=int, help="Number of items.")
    def leaf(count):
        """A leaf command."""

    result = invoke(cli, "help", "sub", "leaf", color=False)
    assert result.exit_code == 0
    assert "A leaf command." in result.stdout
    assert "--count" in result.stdout


def test_help_nonexistent_subcommand(invoke):
    """``mycli help nosuch`` reports an error."""

    @group
    def cli():
        pass

    result = invoke(cli, "help", "nosuch", color=False)
    assert result.exit_code == 2
    assert "No such command" in result.output


def test_help_subcommand_of_non_group(invoke):
    """``mycli help leaf deeper`` errors when leaf is not a group."""

    @group
    def cli():
        pass

    @cli.command()
    def leaf():
        pass

    result = invoke(cli, "help", "leaf", "deeper", color=False)
    assert result.exit_code == 2
    assert "has no subcommands" in result.output


def test_help_disabled(invoke):
    """``help_command=False`` suppresses auto-injection."""

    @group(help_command=False)
    def cli():
        pass

    @cli.command()
    def sub():
        pass

    assert "help" not in cli.commands
    result = invoke(cli, "help", color=False)
    assert result.exit_code == 2


def test_help_user_override(invoke):
    """User-defined ``help`` subcommand replaces the auto-injected one."""

    @group
    def cli():
        pass

    @cli.command(name="help")
    def custom_help():
        """Custom help."""
        echo("Custom help output")

    assert not isinstance(cli.commands["help"], HelpCommand)
    result = invoke(cli, "help", color=False)
    assert "Custom help output" in result.stdout


def test_help_appears_in_listing(invoke):
    """The ``help`` subcommand is visible in the group's command list."""

    @group
    def cli():
        pass

    @cli.command()
    def greet():
        pass

    result = invoke(cli, "--help", color=False)
    assert "help" in result.stdout
    assert "Show help for a command." in result.stdout


def test_help_search(invoke):
    """``mycli help --search term`` finds matching subcommands."""

    @group
    def cli():
        pass

    @cli.command()
    @option("--output", help="Output file path.")
    def export(output):
        """Export data to a file."""

    @cli.command()
    @option("--format")
    def render(format):
        """Render the visualization."""

    result = invoke(cli, "help", "--search", "file", color=False)
    assert result.exit_code == 0
    assert "export" in result.stdout
    assert "render" not in result.stdout


def test_help_search_skips_hidden_subcommands(invoke):
    """A hidden subcommand stays out of the search, as it stays out of `help`."""

    @group
    def cli():
        pass

    @cli.command()
    def ripen():
        """Ripen the fruit."""

    @cli.command(hidden=True)
    def rot():
        """Rot the fruit."""

    result = invoke(cli, "help", "--search", "fruit", color=False)
    assert result.exit_code == 0
    assert "ripen: Ripen the fruit." in result.stdout
    assert "rot" not in result.stdout


def test_help_search_no_match(invoke):
    """``mycli help --search term`` with no matches."""

    @group
    def cli():
        pass

    @cli.command()
    def sub():
        pass

    result = invoke(cli, "help", "--search", "zzzzz", color=False)
    assert result.exit_code == 0
    assert "No commands matching" in result.stdout


def test_help_in_all_command_cli(invoke, all_command_cli):
    """The help subcommand works on the fixture CLI."""
    result = invoke(all_command_cli, "help", color=False)
    assert result.exit_code == 0
    assert "command-cli1" in result.stdout


def test_help_for_subcommand_in_all_command_cli(invoke, all_command_cli):
    """``help default-subcommand`` works on the fixture CLI."""
    result = invoke(all_command_cli, "help", "default-subcommand", color=False)
    assert result.exit_code == 0
    assert "default-subcommand" in result.stdout


def kitchen_group(**kwargs):
    """A group whose subcommands are declared out of alphabetical order."""

    @group(**kwargs)
    def kitchen():
        """Kitchen pipeline."""

    @kitchen.command()
    def prep():
        """Prep the ingredients."""

    @kitchen.command()
    def cook():
        """Cook the dish."""

    @kitchen.command()
    def plate():
        """Plate the dish."""

    return kitchen


def listed_subcommands(help_screen):
    """Names listed under the ``Commands:`` heading of a help screen."""
    _, _, tail = help_screen.partition("\nCommands:\n")
    return [line.split()[0] for line in tail.splitlines() if line.startswith("  ")]


subcommand_orders = pytest.mark.parametrize(
    ("group_kwargs", "expected"),
    (
        pytest.param({}, ["cook", "help", "plate", "prep"], id="default"),
        pytest.param(
            {"sort_subcommands": True},
            ["cook", "help", "plate", "prep"],
            id="alphabetical",
        ),
        pytest.param(
            {"sort_subcommands": False},
            ["prep", "cook", "plate", "help"],
            id="declaration",
        ),
        pytest.param(
            {"context_settings": {"sort_subcommands": False}},
            ["prep", "cook", "plate", "help"],
            id="declaration-from-context",
        ),
        pytest.param(
            {"subcommand_priorities": {"prep": 1, "cook": 2, "plate": 3}},
            ["prep", "cook", "plate", "help"],
            id="priorities",
        ),
        pytest.param(
            {"subcommand_priorities": {"prep": 1, "plate": 3, "cook": 1.5}},
            ["prep", "cook", "plate", "help"],
            id="fractional-wedge",
        ),
        pytest.param(
            {"subcommand_priorities": {"help": 1}},
            ["help", "cook", "plate", "prep"],
            id="promotion-leaves-the-rest-alphabetical",
        ),
        pytest.param(
            {"subcommand_priorities": {"prep": 200}},
            ["cook", "help", "plate", "prep"],
            id="demotion-past-the-default-line",
        ),
        pytest.param(
            {"sort_subcommands": False, "subcommand_priorities": {"plate": 1}},
            ["plate", "prep", "cook", "help"],
            id="priority-outranks-declaration",
        ),
    ),
)


@subcommand_orders
def test_subcommand_order_in_help_screen(invoke, group_kwargs, expected):
    """Cloup renders the help screen from sections, never from ``list_commands()``."""
    result = invoke(kitchen_group(**group_kwargs), "--help", color=False)
    assert result.exit_code == 0
    assert listed_subcommands(result.stdout) == expected


@subcommand_orders
def test_subcommand_order_in_list_commands(group_kwargs, expected):
    """The flat listing feeding ``--tree``, man pages, specs and completion."""
    cli = kitchen_group(**group_kwargs)
    ctx = make_resilient_context(cli, cli.name)
    assert cli.list_commands(ctx) == expected


def test_subcommand_order_agrees_across_renderers(invoke):
    """Every rendering of a command tree lists subcommands in the same order.

    A renderer reaching for its own accessor would let a group's help screen
    disagree with its man page or its completion spec. They all go through
    ``list_commands()``, and this pins that down for the whole population rather
    than one renderer at a time.
    """
    yaml = pytest.importorskip("yaml")

    cli = kitchen_group(sort_subcommands=False)
    expected = ["prep", "cook", "plate", "help"]

    ctx = make_resilient_context(cli, cli.name)
    renderings = {"iter_subcommands": [name for name, _ in iter_subcommands(cli, ctx)]}

    result = invoke(cli, "--help", color=False)
    renderings["--help"] = listed_subcommands(result.stdout)

    result = invoke(cli, "--tree", color=False)
    renderings["--tree"] = [
        line.split()[1]
        for line in result.stdout.splitlines()
        if line.startswith(("├", "└"))
    ]

    result = invoke(cli, "--help-format", "markdown", color=False)
    section = result.stdout.partition("\n## Commands\n")[2].partition("\n## ")[0]
    renderings["markdown"] = [
        line.split("`")[1] for line in section.splitlines() if line.startswith("- `")
    ]

    result = invoke(cli, "--help-format", "carapace", color=False)
    renderings["carapace"] = [
        sub["name"] for sub in yaml.safe_load(result.stdout)["commands"]
    ]

    diverging = {name: order for name, order in renderings.items() if order != expected}
    assert not diverging, f"renderers out of order: {diverging}"


def test_iter_subcommand_contexts_builds_a_context_per_subcommand():
    """Each subcommand comes with a context named after it, under its parent's."""
    cli = kitchen_group(sort_subcommands=False)
    ctx = make_resilient_context(cli, cli.name)
    triples = list(iter_subcommand_contexts(cli, ctx))
    assert [name for name, _, _ in triples] == ["prep", "cook", "plate", "help"]
    for name, sub, sub_ctx in triples:
        assert sub_ctx.command is sub
        assert sub_ctx.parent is ctx
        assert sub_ctx.command_path == f"kitchen {name}"


def ghost_pantry():
    """A lazy group also listing a name it cannot resolve, like a broken plugin."""

    class Pantry(LazyGroup):
        def list_commands(self, ctx):
            return [*super().list_commands(ctx), "ghost"]

    @click.group(cls=Pantry, lazy_subcommands={"apple": "apple_cmd.apple_cli"})
    def pantry():
        """Sort the pantry."""

    return pantry


def test_tree_walks_agree_on_lazy_and_unresolvable_subcommands(invoke, tmp_path):
    """Every walk of a command tree imports a lazy subcommand and skips a dead name.

    A group can list a name it cannot resolve, like a plugin whose module broke.
    The walks all go through `iter_subcommands`, so none of them crashes on that
    name, and none drops a lazy subcommand it has not imported yet. Each walk
    gets a fresh group, so no walk finds the subcommand imported by another.
    """
    pytest.importorskip("yaml")
    write_produce_modules(tmp_path)
    sys.path.insert(0, str(tmp_path))
    try:
        renderings = {
            "--help": invoke(ghost_pantry(), "--help", color=False).stdout,
            "--tree": render_command_tree(ghost_pantry()),
            "man pages": "\n".join(render_manpages(ghost_pantry())),
            "markdown-full": render_help(ghost_pantry(), "markdown-full"),
            "carapace": render_help(ghost_pantry(), "carapace"),
            "help --search": invoke(
                ghost_pantry(), "help", "--search", "apples", color=False
            ).stdout,
            "help suggestion": invoke(
                ghost_pantry(), "help", "appel", color=False
            ).stderr,
        }
    finally:
        sys.path.remove(str(tmp_path))

    dropping = [name for name, text in renderings.items() if "apple" not in text]
    haunted = [name for name, text in renderings.items() if "ghost" in text]
    assert not dropping, f"lazy subcommand dropped by: {dropping}"
    assert not haunted, f"unresolvable name listed by: {haunted}"


def context_farm():
    """A farm whose `orchard` group finds its subcommands in the current context.

    The group ignores the context it receives, and names its subcommand after the
    current one. A walk resolving it under any other context lists a subcommand that
    no run reaches.
    """

    class Orchard(click.Group):
        def list_commands(self, ctx):
            return [f"{click.get_current_context().info_name}-apple"]

        def get_command(self, ctx, cmd_name):
            if cmd_name not in self.list_commands(ctx):
                return None
            return click.Command(cmd_name, help="Pick an apple.")

    @group
    def farm():
        """Run the farm."""

    farm.add_command(Orchard("orchard", help="Tend the orchard."))
    return farm


@pytest.mark.parametrize(
    "args",
    (
        # Click's own resolution, which every walk below has to match.
        pytest.param(("orchard", "--help"), id="click"),
        ("--tree",),
        ("--params",),
        ("--help-format", "json-full"),
        ("--help-format", "markdown-full"),
        ("help", "orchard"),
        ("help", "orchard", "orchard-apple"),
        ("help", "--search", "apple"),
    ),
    ids=" ".join,
)
def test_subcommands_resolve_under_the_context_of_their_group(invoke, args):
    """A walk started by a command reads each group under the context of that group.

    Click enters that context before it resolves a subcommand. A walk that does not
    leaves the context of the running command in place, so the group lists
    subcommands that do not exist.
    """
    result = invoke(context_farm(), *args, color=False)
    assert result.exit_code == 0
    assert "orchard-apple" in result.stdout


@pytest.mark.parametrize(
    "render",
    (
        pytest.param(render_command_tree, id="tree"),
        pytest.param(render_manpages, id="man pages"),
        pytest.param(lambda cli: render_help(cli, "carapace"), id="carapace"),
        pytest.param(lambda cli: render_help(cli, "json-full"), id="json-full"),
    ),
)
def test_tree_walks_need_no_running_command(render):
    """A walk started by a script, with no current context, finds the same names."""
    pytest.importorskip("yaml")
    assert "orchard-apple" in str(render(context_farm()))


def unripe_orchard():
    """An orchard whose subcommand has a default that fails when it is computed."""

    def ripest():
        raise RuntimeError("No fruit is ripe.")

    @group
    def orchard():
        """Tend the orchard."""

    @orchard.command
    @option("--fruit", default=ripest, help="Fruit to pick.")
    def pick(fruit):
        """Pick a fruit."""

    return orchard


@pytest.mark.parametrize(
    "args",
    (
        # Click's own help screen computes no default. Each rendering below has to
        # do the same.
        pytest.param(("pick", "--help"), id="click"),
        ("--tree",),
        *(("--help-format", str(help_format)) for help_format in HelpFormat),
        ("help", "pick"),
        ("help", "--search", "fruit"),
    ),
    ids=" ".join,
)
def test_introspection_computes_no_default(invoke, args):
    """Describing a CLI still works when one of its defaults fails."""
    pytest.importorskip("yaml")
    result = invoke(unripe_orchard(), *args, color=False)
    assert result.exit_code == 0
    assert "fruit" in result.stdout


@pytest.mark.parametrize(
    "render",
    (
        pytest.param(render_command_tree, id="tree"),
        pytest.param(render_manpages, id="man pages"),
        *(
            pytest.param(partial(render_help, help_format=help_format), id=help_format)
            for help_format in HelpFormat
        ),
    ),
)
def test_exports_compute_no_default(render):
    """An export started by a script computes no default either.

    It builds the context of the command it receives, so the subcommand is rendered
    on its own too.
    """
    pytest.importorskip("yaml")
    orchard = unripe_orchard()
    assert "fruit" in str(render(orchard))
    assert "fruit" in str(render(orchard.commands["pick"]))


def test_option_order_agrees_across_renderers(invoke):
    """Every rendering of a command lists options in the same order.

    Cloup draws the ungrouped section last, and Click Extra sends its own groups
    past it, so a renderer reaching for its own accessor would let a help screen
    disagree with its man page or its completion spec. They all resolve the
    section order through ``split_option_groups()``.

    Pins the taxonomy too: each rendering is filtered down to the flags
    ``DEFAULT_OPTION_GROUPS`` declares, so the order they are declared in is the
    order a reader sees.
    """
    yaml = pytest.importorskip("yaml")

    @command
    @option("--city", help="City to forecast.")
    def forecast(city):
        """Show the weather forecast."""

    expected = ["--city", "--help"]
    for _, flags in DEFAULT_OPTION_GROUPS:
        expected.extend(flags)

    ctx = make_resilient_context(forecast, forecast.name)
    renderings = {
        "iter_params_for_display": [
            next(opt for opt in param.opts if opt.startswith("--"))
            for param in iter_params_for_display(forecast, ctx)
        ],
        "--help": re.findall(
            r"^  (?:-\w, )?(--[\w-]+)",
            invoke(forecast, "--help", color=False).stdout,
            re.MULTILINE,
        ),
        # Read as the long spelling, like the renderings above.
        "json": [
            next(name for name in opt["names"] if name.startswith("--"))
            for group in json.loads(
                invoke(forecast, "--help-format", "json", color=False).stdout
            )["option_groups"]
            for opt in group["options"]
        ],
    }

    # Carapace splits a CLI's own flags from the inherited ones, and gives each
    # spelling of a boolean pair its own entry.
    spec = yaml.safe_load(
        invoke(forecast, "--help-format", "carapace", color=False).stdout
    )
    renderings["carapace"] = [
        flag.split(", ")[-1].rstrip("=?*")
        for section in ("flags", "persistentflags")
        for flag in spec.get(section, {})
    ]

    diverging = {
        name: kept
        for name, order in renderings.items()
        if (kept := [flag for flag in order if flag in set(expected)]) != expected
    }
    assert not diverging, f"renderers out of order: {diverging}"


@pytest.mark.parametrize(
    "argument_decorator",
    (
        pytest.param(click.argument, id="click"),
        pytest.param(cloup.argument, id="cloup"),
        pytest.param(argument, id="click_extra"),
    ),
)
def test_argument_help_agrees_across_renderers(invoke, argument_decorator):
    """An argument's help reaches every rendering, whatever its `Argument` class.

    The help screen, the man page and the JSON export all resolve an operand's
    description through the same helper, so a plain `click.argument` carries the
    same text everywhere.
    """

    @command
    @argument_decorator("city", help="City to forecast.")
    def forecast(city):
        """Show the weather forecast."""

    help_screen = invoke(forecast, "--help", color=False).stdout
    assert re.search(r"^  CITY +City to forecast\.$", help_screen, re.MULTILINE)

    doc = json.loads(invoke(forecast, "--help-format", "json", color=False).stdout)
    assert doc["arguments"] == [{"metavar": "CITY", "help": "City to forecast."}]


@pytest.mark.parametrize(
    ("deprecated", "label"),
    (
        pytest.param(True, "(DEPRECATED)", id="bool"),
        pytest.param(
            "use `forecast` instead",
            "(DEPRECATED: use `forecast` instead)",
            id="reason",
        ),
    ),
)
def test_deprecated_command_label_matches_click(invoke, deprecated, label):
    """A deprecated command carries Click's own marker, reason string included.

    The marker is checked on the help screen and on
    {func}`~click_extra.param_tools.full_short_help`, which feeds `--tree`, the man
    page, the JSON export and the completion specs.
    """

    @command(params=[], deprecated=deprecated)
    def legacy():
        """Show the weather forecast."""

    @click.command(deprecated=deprecated)
    def reference():
        """Show the weather forecast."""

    expected = f"Show the weather forecast. {label}"
    assert expected in invoke(legacy, "--help", color=False).stdout
    assert expected in invoke(reference, "--help", color=False).stdout
    assert full_short_help(legacy) == expected


def test_full_short_help_drops_the_no_rewrap_marker():
    r"""A first paragraph opening on Click's `\b` loses the marker, as in Click.

    `full_short_help()` feeds `--tree`, the man page, the completion specs and
    the `click:tree` summary table: a stray `\x08` there moves the terminal
    cursor back one column, and turns the man page entry into a no-fill block.
    """

    @click.command()
    def stock():
        """\b
        Apples  3
        Pears   5
        """

    assert full_short_help(stock) == "Apples  3 Pears   5"


def test_every_default_option_lands_in_a_section():
    """No option `default_params()` returns escapes `DEFAULT_OPTION_GROUPS`.

    An option no section claims stays ungrouped, which draws it in the command's
    own `Options` block where it reads as one the CLI author declared. Nothing
    else reports that: the help screen renders, and every cross-renderer check
    still agrees, because they all read the same wrong layout.
    """
    ungrouped = [
        param.opts
        for param in default_params()
        if not isinstance(getattr(param, "group", None), ExtraOptionGroup)
    ]
    assert not ungrouped, f"default options claimed by no section: {ungrouped}"


def test_default_option_groups_name_no_stale_flag():
    """Every flag `DEFAULT_OPTION_GROUPS` declares is one `default_params()` returns.

    A renamed or dropped option otherwise leaves a dead entry behind. And a flag
    landing in two sections is silently taken by the later one, since
    `_assign_option_groups` writes them in order.
    """
    declared = [flag for _, flags in DEFAULT_OPTION_GROUPS for flag in flags]
    available = {
        opt
        for param in default_params()
        for opt in (*param.opts, *param.secondary_opts)
    }
    assert not set(declared) - available, (
        f"sections name unknown flags: {sorted(set(declared) - available)}"
    )

    duplicated = sorted({flag for flag in declared if declared.count(flag) > 1})
    assert not duplicated, f"flags claimed by more than one section: {duplicated}"


def test_option_swapped_by_a_params_hook_keeps_its_section():
    """An option a `params` hook replaces stays in the section of the original.

    `default_params` files the instances it builds, so a replacement built after
    that call carries none, and cloup draws it in the command's own `Options`
    block where it reads as one the CLI author declared. Each default option is
    swapped in turn, sections being declared one flag at a time: an option losing
    its own would pass unseen while its siblings still hold theirs.
    """
    for original in default_params():
        filed = getattr(original, "group", None)
        assert isinstance(filed, ExtraOptionGroup)

        def hook(flags=frozenset(original.opts)):
            params = default_params()
            for index, param in enumerate(params):
                if flags.issubset(param.opts):
                    params[index] = type(param)()
            return params

        @command(params=hook)
        def cli():
            pass

        swapped = next(param for param in cli.params if param.opts == original.opts)
        assert swapped is not original
        refiled = getattr(swapped, "group", None)
        assert isinstance(refiled, ExtraOptionGroup), (
            f"{swapped.opts} lost its section on the way through the hook"
        )
        assert refiled.title == filed.title


def test_params_hook_runs_once_per_decorated_command():
    """A `params` hook builds one set of options per command, and never shares it.

    A decorator built once and applied twice still gives each command its own
    option instances, the second application calling the hook again.
    """
    calls: list[None] = []

    def hook():
        calls.append(None)
        return default_params()

    @command(params=hook)
    def forecast():
        pass

    assert len(calls) == 1

    calls.clear()
    decorator = command(params=hook)

    @decorator
    def kettle():
        pass

    @decorator
    def teapot():
        pass

    assert len(calls) == 2
    assert [p.opts for p in kettle.params] == [p.opts for p in teapot.params]
    assert not {id(p) for p in kettle.params} & {id(p) for p in teapot.params}


def test_lazy_group_subcommand_order_is_stable_across_loading(tmp_path, monkeypatch):
    """A lazy subcommand holds its slot before and after it is imported.

    Importing appends the command to ``self.commands``, so registration order read
    off that dictionary alone would reshuffle mid-run.
    """
    for name in ("simmer", "chop", "roast"):
        (tmp_path / f"{name}_cmd.py").write_text(
            dedent(
                f"""\
                from click_extra import command

                @command
                def {name}_cli():
                    pass
                """
            ),
            encoding="UTF-8",
        )
    monkeypatch.syspath_prepend(str(tmp_path))

    cli = LazyGroup(
        name="kitchen",
        sort_subcommands=False,
        lazy_subcommands={
            "simmer": "simmer_cmd.simmer_cli",
            "chop": "chop_cmd.chop_cli",
            "roast": "roast_cmd.roast_cli",
        },
    )
    ctx = make_resilient_context(cli, cli.name)
    expected = ["simmer", "chop", "roast", "help"]

    assert cli.list_commands(ctx) == expected
    # Import one of them out of order, then ask again.
    assert cli.get_command(ctx, "roast") is not None
    assert cli.list_commands(ctx) == expected


def test_lazy_group_defaults_to_alphabetical_order():
    """Sorting moved from ``__init__`` to listing time, with the same result."""
    cli = LazyGroup(
        name="kitchen",
        lazy_subcommands={
            "simmer": "simmer_cmd.simmer_cli",
            "chop": "chop_cmd.chop_cli",
            "roast": "roast_cmd.roast_cli",
        },
    )
    ctx = make_resilient_context(cli, cli.name)
    assert cli.list_commands(ctx) == ["chop", "help", "roast", "simmer"]


def test_option_priorities_leave_processing_order_alone(invoke):
    """The help screen reorders while ``params`` and the callbacks do not.

    ``click.core.iter_params_for_processing`` breaks eager-option ties on
    declaration order, which is why ``--time`` measures everything and
    ``--accessible`` lowers the ``--color`` default before it resolves. Reordering
    the help screen must not disturb any of that.
    """
    fired = []

    def record(ctx, param, value):
        fired.append(param.name)

    @command(
        params=[],
        option_priorities={"--zest": 1, "--simmer": 2, "--chop": 3},
    )
    @option("--chop", is_eager=True, expose_value=False, callback=record)
    @option("--simmer", is_eager=True, expose_value=False, callback=record)
    @option("--zest", is_eager=True, expose_value=False, callback=record)
    def cli():
        """Kitchen."""

    declared = ["chop", "simmer", "zest"]
    assert [p.name for p in cli.params] == declared
    assert [p.name for p in cli.ungrouped_options] == ["zest", "simmer", "chop"]

    result = invoke(cli, "--help", color=False)
    assert result.exit_code == 0
    options = result.stdout.partition("\nOptions:\n")[2]
    assert options.index("--zest") < options.index("--simmer") < options.index("--chop")

    fired.clear()
    result = invoke(cli, color=False)
    assert result.exit_code == 0
    assert fired == declared


def test_option_priorities_match_flags_then_destination():
    """A flag pair sharing one destination stays addressable one flag at a time."""

    @command(params=[])
    @option("--sweet/--savory", default=True)
    @option("--plate")
    def cli(sweet, plate):
        """Kitchen."""

    priority = cli.param_priority
    assert priority(cli.params[0]) == DEFAULT_PRIORITY

    @command(params=[], option_priorities={"--savory": 1, "plate": 2})
    @option("--sweet/--savory", default=True)
    @option("--plate")
    def keyed(sweet, plate):
        """Kitchen."""

    # `--savory` is the secondary flag of the `sweet` destination, and `plate` is
    # matched by destination name rather than by flag.
    priority = keyed.param_priority
    assert [p.name for p in keyed.ungrouped_options] == ["sweet", "plate"]
    assert priority(keyed.params[0]) == 1
    assert priority(keyed.params[1]) == 2


def test_option_priorities_never_reorder_positional_arguments():
    """Argument order is part of the command's grammar, not of its presentation."""

    @command(params=[], option_priorities={"first": 9, "second": 1})
    @argument("first")
    @argument("second")
    def cli(first, second):
        """Kitchen."""

    arguments = cli.arguments
    priority = cli.param_priority
    assert [p.name for p in arguments] == ["first", "second"]
    assert all(priority(p) == DEFAULT_PRIORITY for p in arguments)


def _first_sentence(paragraph: str) -> str:
    """Return what a reader takes as the first sentence of `paragraph`.

    A sentence ends on a period that closes the text, or one followed by a
    capital. An abbreviation ends on a period too, and is followed by a
    lowercase word, which is what tells the two apart.
    """
    collapsed = " ".join(paragraph.split())
    match = re.search(r"\.(?:\s+(?=[A-Z])|$)", collapsed)
    return collapsed[: match.end()].strip() if match else collapsed


@pytest.mark.once
def test_command_listing_is_not_cut_by_an_abbreviation():
    """A subcommand's line in its parent's list holds its whole first sentence.

    Click ends the listing at the first word closing on a period, so an
    abbreviation mid-sentence (`vs.`, `e.g.`, `etc.`) cuts it into a fragment:
    `gradient` once read "Render 24-bit RGB gradients vs.", which says nothing.

    The guard is narrower than "the listing reads well": it only catches a cut
    landing before the first sentence ends, which is the one failure a docstring
    can cause without anyone noticing.
    """
    root_ctx = click.Context(demo, info_name="click-extra")
    offenders = []
    for path, subcommand in walk_commands(demo, root_ctx):
        if not path or not subcommand.help:
            continue
        first_paragraph = subcommand.help.split("\n\n")[0]
        # A high limit isolates the sentence-end rule from the width one.
        listing = _make_default_short_help(subcommand.help, 10_000)
        expected = _first_sentence(first_paragraph)
        if listing != expected:
            offenders.append((" ".join(path), listing, expected))

    assert not offenders, "\n".join(
        f"{name}: listed as {listing!r}, sentence is {expected!r}"
        for name, listing, expected in offenders
    )


@pytest.mark.once
def test_no_help_screen_leaks_a_no_rewrap_marker():
    r"""A ``\b`` marker never reaches the rendered help of any command.

    Click strips the marker only where it opens a paragraph, and paragraphs are
    split on blank lines. An epilog writing one between two indented blocks
    without a blank line around it therefore ships the raw backspace character:
    a terminal hides it, an HTML page does not.
    """
    root_ctx = click.Context(demo, info_name="click-extra")
    offenders = []
    for path, subcommand in walk_commands(demo, root_ctx):
        name = " ".join(("click-extra", *path))
        ctx = click.Context(subcommand, info_name=name)
        # Pushed on the stack: rendering a help screen reads the active context
        # back to resolve the theme.
        with ctx:
            if "\b" in subcommand.get_help(ctx):
                offenders.append(name)

    assert not offenders, "help screens leaking a \\b marker: " + ", ".join(offenders)
