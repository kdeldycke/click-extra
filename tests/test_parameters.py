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

from __future__ import annotations

import csv
import gc
import importlib.metadata
import inspect
import json
import logging
import re
from collections.abc import Sequence
from itertools import permutations
from os.path import sep
from pathlib import Path
from textwrap import dedent
from unittest.mock import patch

import click
import pytest
from extra_platforms import is_windows

from click_extra import (
    BOOL,
    FLOAT,
    INT,
    STRING,
    UNPROCESSED,
    UUID,
    Choice,
    ConfigFormat,
    ConfigOption,
    DateTime,
    File,
    FloatRange,
    IntRange,
    ParamType,
    ShowParamsOption,
    Style,
    TableFormat,
    Tuple,
    argument,
    color_option,
    columns_option,
    command,
    echo,
    get_app_dir,
    group,
    last_param,
    option,
    option_group,
    render_table,
    search_params,
    show_params_option,
    strip_ansi,
    table_format_option,
)
from click_extra._utils import flatten
from click_extra.commands import default_params
from click_extra.config import NO_CONFIG
from click_extra.logging import StreamHandler
from click_extra.param_tools import (
    _CLICK_HAS_MAKE_PARSER,
    _split_opt,
    canonical_param_name,
    iter_params_for_display,
    iter_subcommands,
    make_resilient_context,
    option_value_kind,
)
from click_extra.pytest import command_decorators
from click_extra.table import CSV_FORMATS, SERIALIZATION_FORMATS, STYLED_FORMATS
from click_extra.theme import get_current_theme

from .test_highlight import HashType


def _detect_click_help_param_name() -> str:
    """Probe Click's internal parameter name for its built-in help option."""
    probe_cmd = click.Command("probe")
    probe_ctx = probe_cmd.make_context("probe", [])
    help_option = probe_cmd.get_help_option(probe_ctx)
    assert help_option is not None
    assert help_option.name is not None
    return help_option.name


CLICK_HELP_PARAM_NAME = _detect_click_help_param_name()
"""Click's internal ``.name`` for its built-in ``--help`` option.

Detected at runtime instead of hard-coded: ``_click_default_help`` is an internal
identifier of Click, which Click Extra does not control.
"""


class Custom(ParamType):
    """A dummy custom type."""

    name = "Custom"

    def convert(self, value, param, ctx):
        return value


@pytest.mark.parametrize(
    "decl",
    (
        # Plain spellings, and the case variants folding onto them.
        "--foo-bar",
        "--Foo-Bar",
        "--FOO-BAR",
        "-f",
        # Underscores survive, and a dash past the prefix becomes one.
        "--foo__bar",
        "--foo--bar",
        "--_foo",
        "--__foo",
        "---foo",
        "--foo-0",
        # The fold reaches every script, and is not length-preserving.
        "--Ω",
        "--İ",
        "--ΟΔΟΣ",
        "--ẞ",
        "--\N{KELVIN SIGN}",
        "--ﬁ",
        "--foo-٣",
    ),
)
def test_canonical_param_name_matches_click(decl):
    """The fold answers what Click names a parameter declared that way.

    Click derives the name in `Option._parse_decls`, which splits the prefix
    then applies this same fold. Pinning the two together is what keeps the
    helper honest when Click moves.
    """
    assert canonical_param_name(_split_opt(decl)[1]) == click.Option([decl]).name


def test_canonical_param_name_is_many_to_one():
    """The fold identifies a name, and cannot reconstruct a spelling."""
    assert (
        canonical_param_name("foo-bar")
        == canonical_param_name("Foo_Bar")
        == canonical_param_name("FOO-BAR")
        == "foo_bar"
    )
    # The Kelvin sign is its own code point, and folds onto a plain ASCII k.
    assert canonical_param_name("\N{KELVIN SIGN}") == canonical_param_name("k") == "k"


def test_canonical_param_name_never_answers_an_identifier_decl():
    """Click takes an identifier declaration verbatim, so no fold produces it.

    This is why a resolved spelling has to come back from the names a CLI
    declares, rather than from what the fold returns.
    """
    param = click.Option(["--foo-bar", "Explicit_Name"])
    assert param.name == "Explicit_Name"
    assert canonical_param_name("Explicit_Name") != param.name


class FruitOption(click.Option):
    """An option class to search for."""


class AppleOption(FruitOption):
    """A subclass of it, to tell subclass matching apart."""


def test_search_params_returns_the_one_match():
    """A single match comes back as itself, a subclass matching by default."""
    fruit = FruitOption(["--fruit"])
    apple = AppleOption(["--apple"])
    city = click.Option(["--city"])
    assert search_params([city, apple], AppleOption) is apple
    assert search_params([city, apple], FruitOption) is apple
    assert search_params([city, apple], FruitOption, include_subclasses=False) is None
    assert search_params([city, fruit], FruitOption, include_subclasses=False) is fruit
    assert search_params([city], FruitOption) is None
    with pytest.raises(RuntimeError, match="More than one FruitOption"):
        search_params([fruit, apple], FruitOption)


def test_last_param_keeps_the_last_exact_match():
    """Duplicates resolve to the last one, and a subclass never matches."""
    first = FruitOption(["--fruit"])
    second = FruitOption(["--berry"])
    apple = AppleOption(["--apple"])
    assert last_param([first, apple, second], FruitOption) is second
    assert last_param([apple], FruitOption) is None


def test_factory_decorators_expose_option_signature():
    """Factory-built option decorators expose their option class's real signature.

    Guards the signature propagation in
    :func:`click_extra.decorators.decorator_factory`, which lets editors,
    ``help()`` and Sphinx see the actual parameters instead of an opaque
    ``(*args, **kwargs)``.
    """
    table_params = inspect.signature(table_format_option).parameters
    assert "param_decls" in table_params
    assert "default" in table_params
    assert set(table_params) != {"args", "kwargs"}

    # The columns registry argument is surfaced too.
    assert "columns" in inspect.signature(columns_option).parameters

    # Command/group are not parameter decorators, so they stay generic.
    assert set(inspect.signature(command).parameters) == {"args", "kwargs"}


@pytest.mark.parametrize("option_decorator", (show_params_option, show_params_option()))
def test_params_auto_types(invoke, option_decorator):
    """Check parameters types and structure are properly derived from CLI."""

    @click.command
    @option("--flag1/--no-flag1")
    @option("--flag2", is_flag=True)
    @option("--str-param1", type=str)
    @option("--str-param2", type=STRING)
    @option("--int-param1", type=int)
    @option("--int-param2", type=INT)
    @option("--float-param1", type=float)
    @option("--float-param2", type=FLOAT)
    @option("--bool-param1", type=bool)
    @option("--bool-param2", type=BOOL)
    @option("--uuid-param", type=UUID)
    @option("--unprocessed-param", type=UNPROCESSED)
    @option("--file-param", type=File())
    @option("--path-param", type=click.Path())
    @option("--choice-param", type=Choice(("a", "b", "c")))
    @option("--number-choice", type=Choice([1, 2, 3]))
    @option("--hash-type", type=Choice(HashType))
    @option("--int-range-param", type=IntRange())
    @option("--count-param", count=True)  # See issue #170.
    @option("--float-range-param", type=FloatRange())
    @option("--datetime-param", type=DateTime())
    @option("--custom-param", type=Custom())  # See issue #721.
    @option("--tuple1", nargs=2, type=Tuple([str, int]))
    @option("--list1", multiple=True)
    @option("--hidden-param", hidden=True)  # See issue #689.
    @argument("file_arg1", type=File("w"))
    @argument("file_arg2", type=File("w"), nargs=-1)
    @option_decorator
    def params_introspection(
        flag1,
        flag2,
        str_param1,
        str_param2,
        int_param1,
        int_param2,
        float_param1,
        float_param2,
        bool_param1,
        bool_param2,
        uuid_param,
        unprocessed_param,
        file_param,
        path_param,
        choice_param,
        number_choice,
        hash_type,
        int_range_param,
        count_param,
        float_range_param,
        datetime_param,
        custom_param,
        tuple1,
        list1,
        hidden_param,
        file_arg1,
        file_arg2,
    ):
        echo("Works!")

    # Invoke the --params option to trigger the introspection.
    result = invoke(
        params_introspection,
        "--params",
        "random_file1",
        "random_file2",
        color=False,
    )

    assert result.stdout != "Works!\n"
    assert result.exit_code == 0

    show_param_option = search_params(params_introspection.params, ShowParamsOption)
    assert isinstance(show_param_option, ShowParamsOption)
    # ``params_template`` walks the command tree from the active context, so
    # build it inside a (resilient, callback-free) context rather than relying
    # on a leftover cache from the invocation above.
    with params_introspection.make_context(
        "params-introspection",
        ["random_file1", "random_file2"],
        resilient_parsing=True,
    ):
        assert show_param_option.params_template == {
            "params-introspection": {
                "flag1": None,
                "flag2": None,
                "str_param1": None,
                "str_param2": None,
                "int_param1": None,
                "int_param2": None,
                "float_param1": None,
                "float_param2": None,
                "bool_param1": None,
                "bool_param2": None,
                "uuid_param": None,
                "unprocessed_param": None,
                "file_param": None,
                "path_param": None,
                "params": None,
                "choice_param": None,
                "number_choice": None,
                "hash_type": None,
                "int_range_param": None,
                "count_param": None,
                "float_range_param": None,
                "datetime_param": None,
                "custom_param": None,
                "tuple1": None,
                "list1": None,
                "hidden_param": None,
                "file_arg1": None,
                "file_arg2": None,
                CLICK_HELP_PARAM_NAME: None,
            },
        }


def _sort_params_table(table: Sequence[Sequence]) -> list[Sequence]:
    """Sort rows like render_params_table() does: depth first, then alphabetically
    by path. Lets tests declare and mutate rows in any convenient order while still
    matching the CLI's actual output order, which follows the name Click gives its
    help option.
    """
    return sorted(table, key=lambda row: (len(str(row[0]).split(".")), row[0]))


def assert_table_content(
    output: str,
    expected_table: Sequence[Sequence],
    table_format: TableFormat | None = None,
) -> None:
    """Helper to assert the content of a rendered table in the output."""
    expected_table = _sort_params_table(expected_table)

    # Crudly parse the rendered table from the output, as if produced with the
    # default style.
    extracted_table = []
    for line in output.strip().splitlines()[3:-1]:
        columns = [col.strip() for col in re.split(r"\s*\│\s*", line[1:-1])]
        assert len(columns) == len(ShowParamsOption.default_columns())
        extracted_table.append(tuple(columns))

    # Compare tables row by row to get cleaner assertion errors.
    for index in range(len(expected_table)):
        expected_strings = tuple(map(str, expected_table[index]))
        assert len(expected_strings) == len(ShowParamsOption.default_columns())
        assert extracted_table[index] == expected_strings

    # Check the rendering style of the table.
    rendered_table = render_table(
        expected_table,
        headers=ShowParamsOption.default_column_labels(),
        table_format=table_format,
    )
    assert output == f"{rendered_table}\n"


# Skip click extra's commands, as show_params option is already part of the default.
@pytest.mark.parametrize("cmd_decorator", command_decorators(no_extra=True))
@pytest.mark.parametrize("option_decorator", (show_params_option, show_params_option()))
def test_standalone_show_params_option(
    invoke, cmd_decorator, option_decorator, assert_output_regex
):
    @cmd_decorator
    @option_decorator
    def show_params():
        echo("It works!")

    result = invoke(show_params, "--params")

    expected_table: list = [
        (
            f"show-params.{CLICK_HELP_PARAM_NAME}",
            "--help",
            "click.core.Option",
            "click.types.BoolParamType",
            "bool",
            "✘",
            "✘",
            "",
            "",
            False,
            "✓",
            True,
            "✓",
            "✘",
            1,
            "",
            "✘",
            "None",
            "",
        ),
        (
            "show-params.params",
            "--params",
            "click_extra.show_params.ShowParamsOption",
            "click.types.BoolParamType",
            "bool",
            "✘",
            "✘",
            "",
            "",
            False,
            "✓",
            True,
            "✓",
            "✘",
            1,
            "",
            "✘",
            "None",
            "COMMANDLINE",
        ),
    ]

    assert_table_content(result.stdout, expected_table)

    if result.stderr:
        assert_output_regex(
            result.stderr,
            r"warning: Cannot extract parameter values: "
            r"<(Group|Command) show-params> does not inherit from Command\.\n",
        )

    assert result.exit_code == 0


def test_integrated_show_params_option(invoke, create_config):
    @command
    @option("--int-param1", type=int, default=10)
    @option("--int-param2", type=int, default=555)
    @option("--hidden-param", hidden=True)  # See issue #689.
    @option("--custom-param", type=Custom())  # See issue #721.
    def show_params_cli(int_param1, int_param2, hidden_param, custom_param):
        echo(f"int_param1 is {int_param1!r}")
        echo(f"int_param2 is {int_param2!r}")
        echo(f"hidden_param is {hidden_param!r}")
        echo(f"custom_param is {custom_param!r}")

    conf_file = dedent(
        """
        [show-params-cli]
        int_param1 = 3
        extra_value = "unallowed"
        """,
    )
    conf_path = create_config("show-params-cli.toml", conf_file)

    raw_args = [
        "--verbosity",
        "DeBuG",
        "--config",
        str(conf_path),
        "--int-param1",
        "9999",
        "--params",
        "--help",
    ]
    result = invoke(show_params_cli, *raw_args, color=False)

    expected_table: list = [
        (
            "show-params-cli.accessible",
            "--accessible",
            "click_extra.accessibility.AccessibleOption",
            "click.types.BoolParamType",
            "bool",
            "✘",
            "✘",
            "✓",
            "SHOW_PARAMS_CLI_ACCESSIBLE",
            False,
            "✓",
            True,
            "✓",
            "✘",
            1,
            "",
            "✘",
            False,
            "DEFAULT",
        ),
        (
            "show-params-cli.color",
            "--color [auto|always|never]",
            "click_extra.color.ColorOption",
            "click_extra.color.ColorWhenChoice",
            "str",
            "✘",
            "✘",
            "✓",
            "SHOW_PARAMS_CLI_COLOR",
            "'auto'",
            "✘",
            "'always'",
            "✘",
            "✘",
            1,
            "",
            "✘",
            "'auto'",
            "DEFAULT",
        ),
        (
            "show-params-cli.config",
            "--config LOCATION",
            "click_extra.config.option.ConfigOption",
            "click.types.UnprocessedParamType",
            "str",
            "✘",
            "✘",
            "✘",
            "SHOW_PARAMS_CLI_CONFIG",
            # On Windows, backslashes are double-escaped in Path string repr.
            (
                f"'{Path(get_app_dir('show-params-cli')).resolve()}{sep}"
                f"{{{','.join(dict.fromkeys(flatten(f.patterns for f in ConfigFormat if f.enabled)))}}}'"
            ).replace("\\", "\\\\")
            if is_windows()
            else (
                f"'{Path(get_app_dir('show-params-cli')).resolve()}{sep}"
                f"{{{','.join(dict.fromkeys(flatten(f.patterns for f in ConfigFormat if f.enabled)))}}}'"
            ),
            "✘",
            "",
            "✘",
            "✘",
            1,
            "",
            "✘",
            repr(str(conf_path)),
            "COMMANDLINE",
        ),
        (
            "show-params-cli.config",
            "--no-config",
            "click_extra.config.option.NoConfigOption",
            "click.types.UnprocessedParamType",
            "str",
            "✘",
            "✘",
            "✘",
            "SHOW_PARAMS_CLI_CONFIG",
            "None",
            "✓",
            NO_CONFIG,
            "✘",
            "✘",
            1,
            "",
            "✘",
            repr(str(conf_path)),
            "COMMANDLINE",
        ),
        (
            "show-params-cli.custom_param",
            "--custom-param CUSTOM",
            "click_extra.parameters.Option",
            "tests.test_parameters.Custom",
            "str",
            "✘",
            "✓",
            "✓",
            "SHOW_PARAMS_CLI_CUSTOM_PARAM",
            "None",
            "✘",
            "",
            "✘",
            "✘",
            1,
            "",
            "✘",
            "None",
            "DEFAULT",
        ),
        (
            "show-params-cli.debug",
            "--debug",
            "click_extra.logging.DebugOption",
            "click.types.BoolParamType",
            "bool",
            "✘",
            "✘",
            "✓",
            "SHOW_PARAMS_CLI_DEBUG",
            "False",
            "✓",
            "True",
            "✓",
            "✘",
            1,
            "",
            "✘",
            "False",
            "DEFAULT",
        ),
        (
            "show-params-cli.export_config",
            "--export-config FORMAT",
            "click_extra.config.export.ExportConfigOption",
            "click.types.Choice",
            "str",
            "✘",
            "✘",
            "✘",
            "SHOW_PARAMS_CLI_EXPORT_CONFIG",
            "None",
            "✘",
            "",
            "✘",
            "✘",
            1,
            "",
            "✘",
            "None",
            "DEFAULT",
        ),
        (
            f"show-params-cli.{CLICK_HELP_PARAM_NAME}",
            "-h, --help",
            "click.core.Option",
            "click.types.BoolParamType",
            "bool",
            "✘",
            "✘",
            "✘",
            f"SHOW_PARAMS_CLI_{CLICK_HELP_PARAM_NAME.upper()}",
            False,
            "✓",
            True,
            "✓",
            "✘",
            1,
            "",
            "✘",
            True,
            "COMMANDLINE",
        ),
        (
            "show-params-cli.help_format",
            "--help-format [carapace|json|json-full|man|markdown|markdown-full]",
            "click_extra.command_doc.HelpFormatOption",
            "click_extra.types.EnumChoice",
            "str",
            "✘",
            "✘",
            "✓",
            "SHOW_PARAMS_CLI_HELP_FORMAT",
            "None",
            "✘",
            "",
            "✘",
            "✘",
            1,
            "",
            "✘",
            "None",
            "DEFAULT",
        ),
        (
            "show-params-cli.hidden_param",
            "--hidden-param TEXT",
            "click_extra.parameters.Option",
            "click.types.StringParamType",
            "str",
            "✓",
            "✓",
            "✓",
            "SHOW_PARAMS_CLI_HIDDEN_PARAM",
            "None",
            "✘",
            "",
            "✘",
            "✘",
            1,
            "",
            "✘",
            "None",
            "DEFAULT",
        ),
        (
            "show-params-cli.int_param1",
            "--int-param1 INTEGER",
            "click_extra.parameters.Option",
            "click.types.IntParamType",
            "int",
            "✘",
            "✓",
            "✓",
            "SHOW_PARAMS_CLI_INT_PARAM1",
            3,
            "✘",
            "",
            "✘",
            "✘",
            1,
            "",
            "✘",
            "'9999'",
            "COMMANDLINE",
        ),
        (
            "show-params-cli.int_param2",
            "--int-param2 INTEGER",
            "click_extra.parameters.Option",
            "click.types.IntParamType",
            "int",
            "✘",
            "✓",
            "✓",
            "SHOW_PARAMS_CLI_INT_PARAM2",
            555,
            "✘",
            "",
            "✘",
            "✘",
            1,
            "",
            "✘",
            555,
            "DEFAULT",
        ),
        (
            "show-params-cli.man",
            "--man",
            "click_extra.command_doc.ManOption",
            "click.types.BoolParamType",
            "bool",
            "✘",
            "✘",
            "✓",
            "SHOW_PARAMS_CLI_MAN",
            False,
            "✓",
            True,
            "✓",
            "✘",
            1,
            "",
            "✘",
            False,
            "DEFAULT",
        ),
        (
            "show-params-cli.no_color",
            "--no-color",
            "click_extra.color.NoColorOption",
            "click.types.BoolParamType",
            "bool",
            "✘",
            "✘",
            "✓",
            "SHOW_PARAMS_CLI_NO_COLOR",
            False,
            "✓",
            True,
            "✓",
            "✘",
            1,
            "",
            "✘",
            False,
            "DEFAULT",
        ),
        (
            "show-params-cli.progress",
            "--progress / --no-progress",
            "click_extra.spinner.ProgressOption",
            "click.types.BoolParamType",
            "bool",
            "✘",
            "✘",
            "✓",
            "SHOW_PARAMS_CLI_PROGRESS",
            True,
            "✓",
            True,
            "✓",
            "✘",
            1,
            "",
            "✘",
            True,
            "DEFAULT",
        ),
        (
            "show-params-cli.quiet",
            "-q, --quiet",
            "click_extra.logging.QuietOption",
            "click.types.IntRange",
            "int",
            "✘",
            "✘",
            "✓",
            "SHOW_PARAMS_CLI_QUIET",
            0,
            "✘",
            "",
            "✘",
            "✘",
            1,
            "",
            "✘",
            0,
            "DEFAULT",
        ),
        (
            "show-params-cli.params",
            "--params",
            "click_extra.show_params.ShowParamsOption",
            "click.types.BoolParamType",
            "bool",
            "✘",
            "✘",
            "✘",
            "SHOW_PARAMS_CLI_PARAMS",
            False,
            "✓",
            True,
            "✓",
            "✘",
            1,
            "",
            "✘",
            True,
            "COMMANDLINE",
        ),
        (
            "show-params-cli.table_format",
            "--table-format FORMAT",
            "click_extra.table_options.TableFormatOption",
            "click_extra.types.EnumChoice",
            "str",
            "✘",
            "✘",
            "✓",
            "SHOW_PARAMS_CLI_TABLE_FORMAT",
            "'rounded-outline'",
            "✘",
            "",
            "✘",
            "✘",
            1,
            "",
            "✘",
            "'rounded-outline'",
            "DEFAULT",
        ),
        (
            "show-params-cli.theme",
            "--theme [auto|dark|dracula|light|manpage|monokai|nord|solarized-dark]",
            "click_extra.theme.ThemeOption",
            "click_extra.theme.ThemeChoice",
            "str",
            "✘",
            "✘",
            "✓",
            "SHOW_PARAMS_CLI_THEME",
            "'dark'",
            "✘",
            "",
            "✘",
            "✘",
            1,
            "",
            "✘",
            "'dark'",
            "DEFAULT",
        ),
        (
            "show-params-cli.time",
            "--time / --no-time",
            "click_extra.execution.TimerOption",
            "click.types.BoolParamType",
            "bool",
            "✘",
            "✘",
            "✓",
            "SHOW_PARAMS_CLI_TIME",
            False,
            "✓",
            True,
            "✓",
            "✘",
            1,
            "",
            "✘",
            False,
            "DEFAULT",
        ),
        (
            "show-params-cli.tree",
            "--tree",
            "click_extra.tree.TreeOption",
            "click.types.BoolParamType",
            "bool",
            "✘",
            "✘",
            "✓",
            "SHOW_PARAMS_CLI_TREE",
            False,
            "✓",
            True,
            "✓",
            "✘",
            1,
            "",
            "✘",
            False,
            "DEFAULT",
        ),
        (
            "show-params-cli.validate_config",
            "--validate-config LOCATION",
            "click_extra.config.option.ValidateConfigOption",
            "click.types.UnprocessedParamType",
            "str",
            "✘",
            "✘",
            "✘",
            "SHOW_PARAMS_CLI_VALIDATE_CONFIG",
            "None",
            "✘",
            "",
            "✘",
            "✘",
            1,
            "",
            "✘",
            "None",
            "DEFAULT",
        ),
        (
            "show-params-cli.verbose",
            "-v, --verbose",
            "click_extra.logging.VerboseOption",
            "click.types.IntRange",
            "int",
            "✘",
            "✘",
            "✓",
            "SHOW_PARAMS_CLI_VERBOSE",
            0,
            "✘",
            "",
            "✘",
            "✘",
            1,
            "",
            "✘",
            0,
            "DEFAULT",
        ),
        (
            "show-params-cli.verbosity",
            "--verbosity LEVEL",
            "click_extra.logging.VerbosityOption",
            "click_extra.types.EnumChoice",
            "str",
            "✘",
            "✘",
            "✓",
            "SHOW_PARAMS_CLI_VERBOSITY",
            "'WARNING'",
            "✘",
            "",
            "✘",
            "✘",
            1,
            "",
            "✘",
            "'DeBuG'",
            "COMMANDLINE",
        ),
        (
            "show-params-cli.version",
            "--version",
            "click_extra.version.VersionOption",
            "click.types.BoolParamType",
            "bool",
            "✘",
            "✘",
            "✘",
            "SHOW_PARAMS_CLI_VERSION",
            False,
            "✓",
            True,
            "✓",
            "✘",
            1,
            "",
            "✘",
            False,
            "DEFAULT",
        ),
    ]

    assert_table_content(result.stdout, expected_table)

    assert f"debug: click_extra.raw_args: {raw_args!r}\n" in result.stderr
    assert result.exit_code == 0


@pytest.mark.parametrize(
    "args_order",
    tuple(permutations(("--params", "--table-format=csv", "--no-color"))),
    ids=" ".join,
)
def test_show_params_table_format_ordering(invoke, args_order):
    """``--params`` respects ``--table-format`` regardless of CLI order."""

    @command
    @option("--name", default="world")
    def ordering_cli(name):
        echo(f"Hello, {name}!")

    result = invoke(ordering_cli, *args_order, color=False)

    assert result.exit_code == 0
    # CSV format: first line is the header row, comma-separated.
    lines = result.stdout.strip().splitlines()
    assert lines[0] == ",".join(ShowParamsOption.default_column_labels())
    # All data rows must have the same number of columns as the header.
    for line in lines[1:]:
        assert line.count(",") >= len(ShowParamsOption.default_columns()) - 1


@pytest.mark.parametrize(
    "table_format",
    ("json", "yaml", "toml", "hjson"),
)
def test_show_params_native_types(invoke, table_format):
    """Serialization formats emit native types instead of styled glyphs."""

    @command
    @option("--flag/--no-flag", default=True)
    def typed_cli(flag):
        echo(f"flag is {flag!r}")

    result = invoke(
        typed_cli,
        "--params",
        f"--table-format={table_format}",
        color=False,
    )

    assert result.exit_code == 0
    output = result.stdout

    # Glyphs must not appear in structured output.
    assert "✓" not in output
    assert "✘" not in output

    # Boolean values must be native, not stringified repr().
    assert "'True'" not in output
    assert "'False'" not in output

    # Check format-specific native boolean representations.
    if table_format == "json":
        assert '"Hidden": false' in output
        assert '"Exposed": false' in output
    elif table_format in ("yaml", "hjson"):
        assert "Hidden: false" in output
        assert "Exposed: false" in output
    elif table_format == "toml":
        assert "Hidden = false" in output
        assert "Exposed = false" in output


def test_show_params_no_default_renders_none(invoke):
    """A parameter with no default renders as None, not the UNSET sentinel.

    Regression guard for Click's ``UNSET`` sentinel leaking into the value and
    default columns through the ``--params`` re-parse path. See the RAW_ARGS
    notes in ``click_extra.context``.
    """

    @command
    @option("--fruit")  # No default.
    @argument("baskets", nargs=-1)  # No default.
    def grocery_cli(fruit, baskets):
        echo(f"fruit is {fruit!r}")

    result = invoke(grocery_cli, "--params", "--table-format=json", color=False)

    assert result.exit_code == 0
    output = result.stdout

    # The UNSET sentinel must never reach the rendered table. (Sentinel.NO_CONFIG
    # legitimately appears as the --no-config flag value, so guard the exact one.)
    assert "Sentinel.UNSET" not in output

    rows = {row["ID"]: row for row in json.loads(output)}
    for param_id in ("grocery-cli.fruit", "grocery-cli.baskets"):
        assert rows[param_id]["Default"] is None
        assert rows[param_id]["Value"] is None
        assert rows[param_id]["Source"] == "DEFAULT"


def test_show_params_config_file_cascade(invoke, tmp_path, monkeypatch):
    """The config_file column names the cascade layer a value resolved from.

    The local file wins the root-level parameter; the parent file owns the
    `[sub]` section the local file does not define. A parameter overridden on
    the command line keeps an empty column: the file did not supply the
    effective value.
    """
    app_dir = tmp_path / "appdir"
    app_dir.mkdir()
    monkeypatch.setattr(
        "click_extra.config.option.get_app_dir", lambda *a, **k: str(app_dir)
    )

    local_conf = app_dir / "config.toml"
    local_conf.write_text(
        dedent(
            """
            [provenance-cli]
            int_param = 1
            """
        ),
        encoding="UTF-8",
    )
    parent_conf = tmp_path / "config.toml"
    parent_conf.write_text(
        dedent(
            """
            [provenance-cli]
            int_param = 99

            [provenance-cli.sub]
            sub_param = "from_parent"
            """
        ),
        encoding="UTF-8",
    )

    @group
    @columns_option(columns=ShowParamsOption.TABLE_HEADERS)
    @option("--int-param", type=int, default=10)
    def provenance_cli(int_param):
        echo(f"int_param = {int_param!r}")

    @provenance_cli.command()
    @option("--sub-param", default="nothing")
    def sub(sub_param):
        echo(f"sub_param = {sub_param!r}")

    config_opt = search_params(provenance_cli.params, ConfigOption)
    assert isinstance(config_opt, ConfigOption)
    config_opt.search_parents = True
    config_opt.stop_at = tmp_path
    config_opt.cascade = True

    result = invoke(
        provenance_cli,
        # --int-param on the command line outranks both files.
        "--int-param",
        "5",
        "--params",
        "--table-format",
        "json",
        "--columns",
        "id,value,source,config_file",
        color=False,
    )
    assert result.exit_code == 0
    rows = {row["ID"]: row for row in json.loads(result.stdout)}

    # Command-line value: no file supplied the effective value. The replay
    # path reports CLI tokens before type conversion, so compare as text.
    int_row = rows["provenance-cli.int_param"]
    assert str(int_row["Value"]) == "5"
    assert int_row["Source"] == "COMMANDLINE"
    assert int_row["Config file"] is None

    # Subcommand section owned by the parent file: local defines none.
    sub_row = rows["provenance-cli.sub.sub_param"]
    assert sub_row["Value"] == "from_parent"
    assert sub_row["Source"] == "DEFAULT_MAP"
    assert sub_row["Config file"] == str(parent_conf.resolve())

    # Drop the command-line override: the same parameter now resolves from
    # the most local layer.
    result = invoke(
        provenance_cli,
        "--params",
        "--table-format",
        "json",
        "--columns",
        "id,value,source,config_file",
        color=False,
    )
    assert result.exit_code == 0
    rows = {row["ID"]: row for row in json.loads(result.stdout)}
    int_row = rows["provenance-cli.int_param"]
    assert int_row["Value"] == 1
    assert int_row["Source"] == "DEFAULT_MAP"
    assert int_row["Config file"] == str(local_conf.resolve())


def test_show_params_config_file_cascade_shared_sections(invoke, tmp_path, monkeypatch):
    """The config_file column names the file of each key of a shared section.

    Both files define the `[sub]` section and its `[sub.leaf]` sub-section: at
    each depth, the local file is named for the key both set, and the parent file
    for the key only it sets.
    """
    app_dir = tmp_path / "appdir"
    app_dir.mkdir()
    monkeypatch.setattr(
        "click_extra.config.option.get_app_dir", lambda *a, **k: str(app_dir)
    )

    local_conf = app_dir / "config.toml"
    local_conf.write_text(
        dedent(
            """
            [provenance-cli.sub]
            sub_param = "from_local"

            [provenance-cli.sub.leaf]
            leaf_param = "from_local"
            """
        ),
        encoding="UTF-8",
    )
    parent_conf = tmp_path / "config.toml"
    parent_conf.write_text(
        dedent(
            """
            [provenance-cli.sub]
            sub_param = "from_parent"
            other_param = "from_parent"

            [provenance-cli.sub.leaf]
            leaf_param = "from_parent"
            deep_param = "from_parent"
            """
        ),
        encoding="UTF-8",
    )

    @group
    @columns_option(columns=ShowParamsOption.TABLE_HEADERS)
    def provenance_cli():
        pass

    @provenance_cli.group()
    @option("--sub-param")
    @option("--other-param")
    def sub(sub_param, other_param):
        pass

    @sub.command()
    @option("--leaf-param")
    @option("--deep-param")
    def leaf(leaf_param, deep_param):
        pass

    config_opt = search_params(provenance_cli.params, ConfigOption)
    assert isinstance(config_opt, ConfigOption)
    config_opt.search_parents = True
    config_opt.stop_at = tmp_path
    config_opt.cascade = True

    result = invoke(
        provenance_cli,
        "--params",
        "--table-format",
        "json",
        "--columns",
        "id,value,source,config_file",
        color=False,
    )
    assert result.exit_code == 0
    rows = {row["ID"]: row for row in json.loads(result.stdout)}

    expected = {
        "provenance-cli.sub.sub_param": ("from_local", local_conf),
        "provenance-cli.sub.other_param": ("from_parent", parent_conf),
        "provenance-cli.sub.leaf.leaf_param": ("from_local", local_conf),
        "provenance-cli.sub.leaf.deep_param": ("from_parent", parent_conf),
    }
    for param_id, (value, conf_path) in expected.items():
        row = rows[param_id]
        assert row["Value"] == value
        assert row["Source"] == "DEFAULT_MAP"
        assert row["Config file"] == str(conf_path.resolve())


def test_show_params_config_file_single_file(invoke, create_config):
    """A single loaded file is attributed to every config-sourced parameter."""

    @command
    @columns_option(columns=ShowParamsOption.TABLE_HEADERS)
    @option("--int-param", type=int, default=10)
    def provenance_cli(int_param):
        echo(f"int_param = {int_param!r}")

    conf_path = create_config(
        "provenance.toml",
        dedent(
            """\
            [provenance-cli]
            int_param = 42
            """
        ),
    )

    result = invoke(
        provenance_cli,
        "--params",
        "--table-format",
        "json",
        "--columns",
        "id,source,config_file",
        "--config",
        str(conf_path),
        color=False,
    )
    assert result.exit_code == 0
    rows = {row["ID"]: row for row in json.loads(result.stdout)}

    int_row = rows["provenance-cli.int_param"]
    assert int_row["Source"] == "DEFAULT_MAP"
    assert int_row["Config file"] == str(conf_path.resolve())

    # Params untouched by the file keep an empty column.
    assert rows["provenance-cli.params"]["Config file"] is None


@pytest.mark.parametrize(
    ("table_format", "load_rows"),
    (
        pytest.param(
            "csv", lambda text: list(csv.DictReader(text.splitlines())), id="csv"
        ),
        pytest.param("json", json.loads, id="json"),
    ),
)
def test_show_params_config_file_url(invoke, httpserver, table_format, load_rows):
    """A remote configuration is named by its exact URL, in text and JSON tables.

    A text table shrinks a local path to `~`, but a URL is not a path: normalized
    as one, it loses a slash after its scheme. The JSON table, which never
    shrinks, is the control.
    """

    @command
    @columns_option(columns=ShowParamsOption.TABLE_HEADERS)
    @option("--basket-size", type=int, default=10)
    def orchard(basket_size):
        echo(f"basket_size = {basket_size!r}")

    httpserver.expect_request("/basket.toml").respond_with_data(
        "[orchard]\nbasket_size = 12\n"
    )
    conf_url = httpserver.url_for("/basket.toml")

    result = invoke(
        orchard,
        "--config",
        conf_url,
        "--params",
        "--table-format",
        table_format,
        "--columns",
        "id,source,config_file",
        color=False,
    )
    assert result.exit_code == 0
    rows = {row["ID"]: row for row in load_rows(result.stdout)}
    assert rows["orchard.basket_size"]["Source"] == "DEFAULT_MAP"
    assert rows["orchard.basket_size"]["Config file"] == conf_url


def test_show_params_config_file_column_is_opt_in(invoke):
    """config_file is addressable by ID but stays out of the default table."""
    assert "config_file" in ShowParamsOption.column_ids()
    assert "config_file" not in ShowParamsOption.default_column_ids()

    @command
    @option("--int-param", type=int, default=10)
    def provenance_cli(int_param):
        echo(f"int_param = {int_param!r}")

    result = invoke(provenance_cli, "--params", "--table-format", "csv", color=False)
    assert result.exit_code == 0
    assert "Config file" not in result.stdout


def test_show_params_config_file_column_drawn_when_cascading(invoke):
    """A cascading `--config` draws the `config_file` column without being asked.

    Several files can then take part, so `Source` alone no longer tells which one
    a value came from.
    """

    @command(config_cascade=True)
    @option("--int-param", type=int, default=10)
    def provenance_cli(int_param):
        echo(f"int_param = {int_param!r}")

    result = invoke(provenance_cli, "--params", "--table-format", "csv", color=False)
    assert result.exit_code == 0
    header = result.stdout.splitlines()[0].split(",")
    assert header[-1] == "Config file"
    assert "Help" not in header


def test_show_params_projection_overrides_the_cascade_column(invoke):
    """An explicit `--columns` projection is honored as given, cascade or not."""

    @command(config_cascade=True)
    @columns_option(columns=ShowParamsOption.TABLE_HEADERS)
    @option("--int-param", type=int, default=10)
    def provenance_cli(int_param):
        echo(f"int_param = {int_param!r}")

    result = invoke(
        provenance_cli,
        "--params",
        "--table-format",
        "csv",
        "--columns",
        "id,value",
        color=False,
    )
    assert result.exit_code == 0
    assert result.stdout.splitlines()[0] == "ID,Value"


def test_show_params_subclass_widens_the_default_columns(invoke):
    """A subclass widening `default_columns()` draws the column it added.

    That hook is the only way to reach an opt-in column on a CLI exposing no
    `--columns` option of its own, or one whose `--columns` belongs to its
    subcommands and carries a different vocabulary.
    """

    class SourcedParams(ShowParamsOption):
        @classmethod
        def default_columns(cls):
            return tuple(
                col
                for col in cls.TABLE_HEADERS
                if not col.optional or col.id == "config_file"
            )

    # Swap the instance in place rather than handing `params` a list of its own,
    # which would drop every other default option, `--table-format` included.
    swapped = [
        SourcedParams() if isinstance(p, ShowParamsOption) else p
        for p in default_params()
    ]

    @command(params=swapped)
    @option("--int-param", type=int, default=10)
    def provenance_cli(int_param):
        echo(f"int_param = {int_param!r}")

    result = invoke(provenance_cli, "--params", "--table-format", "csv", color=False)
    assert result.exit_code == 0
    assert "Config file" in result.stdout.splitlines()[0]


def test_column_registry_is_consistent():
    """TABLE_HEADERS exposes parallel ``column_labels()`` / ``column_ids()``."""
    headers = ShowParamsOption.TABLE_HEADERS
    labels = ShowParamsOption.column_labels()
    ids = ShowParamsOption.column_ids()

    # All three views agree in length and order.
    assert len(headers) == len(labels) == len(ids)
    assert tuple(c.label for c in headers) == labels
    assert tuple(c.id for c in headers) == ids

    # Column IDs are unique and snake_case-style identifiers.
    assert len(set(ids)) == len(ids)
    for col_id in ids:
        assert col_id.replace("_", "").isalnum()
        assert col_id.islower()

    # Every column carries a non-empty description for doc auto-gen.
    for col in headers:
        assert col.description


def test_find_column_known_and_unknown():
    spec = ShowParamsOption.find_column("is_flag")
    assert spec.id == "is_flag"
    assert spec.label == "Is flag"

    with pytest.raises(KeyError, match="Unknown column ID 'made_up'"):
        ShowParamsOption.find_column("made_up")


def test_render_doc_table_emits_markdown():
    """``render_doc_table`` returns a 2-column Markdown table covering every column."""
    md = ShowParamsOption.render_doc_table()
    lines = md.splitlines()
    # Header + separator + one row per column.
    assert lines[0] == "| Column | Description |"
    assert lines[1] == "| :--- | :--- |"
    assert len(lines) == 2 + len(ShowParamsOption.TABLE_HEADERS)

    # Every label appears exactly once, in canonical order.
    for col, line in zip(ShowParamsOption.TABLE_HEADERS, lines[2:], strict=True):
        assert line.startswith(f"| `{col.label}` | ")


def test_columns_option_projects_and_orders(invoke):
    """`--columns` keeps only selected columns and preserves the user order."""

    @command
    @columns_option
    @option("--int-param", type=int, default=42)
    def project_cli(int_param):
        echo(f"int_param is {int_param!r}")

    # Selection order id, value, is_flag is preserved (different from canonical).
    result = invoke(
        project_cli,
        "--no-color",
        "--columns",
        "id,value,is_flag",
        "--params",
    )
    assert result.exit_code == 0
    lines = result.stdout.strip().splitlines()
    # First non-border line is the header row.
    header_line = next(ln for ln in lines if "ID" in ln and "Value" in ln)
    id_pos = header_line.index("ID")
    val_pos = header_line.index("Value")
    flag_pos = header_line.index("Is flag")
    # Headers appear in the order requested.
    assert id_pos < val_pos < flag_pos
    # Unselected headers do not appear.
    assert "Spec." not in header_line
    assert "Hidden" not in header_line


def test_columns_option_rejects_unknown_id(invoke):
    """An unknown column ID raises a UsageError with available IDs listed."""

    @command
    @columns_option
    def reject_cli():
        echo("ok")

    result = invoke(
        reject_cli,
        "--no-color",
        "--columns",
        "id,nope,spec",
        "--params",
    )
    assert result.exit_code != 0
    assert "Unknown --columns ID(s): 'nope'" in result.stderr
    assert "Accepted:" in result.stderr


@pytest.mark.parametrize("columns", ("id,spec", "spec,id"))
def test_params_rows_keep_path_order_under_projection(invoke, columns):
    """Rows follow their parameter path, whichever column comes first.

    `--zulu` is declared under the `alpha` name: ordered by its spec, its row
    would follow the one of `--beta`.
    """

    @command
    @columns_option
    @option("--zulu", "alpha")
    @option("--beta")
    def orchard(alpha, beta):
        echo("ok")

    result = invoke(
        orchard,
        "--table-format",
        "json",
        "--columns",
        columns,
        "--params",
        color=False,
    )
    assert result.exit_code == 0
    ids = [row["ID"] for row in json.loads(result.stdout)]
    assert ids.index("orchard.alpha") < ids.index("orchard.beta")
    assert ids == sorted(ids)


def test_params_never_prompts(invoke):
    """Introspecting an option that declares a prompt does not ask for its value.

    The value of a parameter is replayed from the command line, which leaves the
    one a user would type at the prompt missing.
    """

    @command
    @columns_option
    @option("--secret", prompt=True)
    def vault(secret):
        echo("ok")

    result = invoke(
        vault, "--table-format", "json", "--columns", "id,value,source", "--params"
    )
    assert result.exit_code == 0
    assert "Secret" not in result.output
    rows = {row["ID"]: row for row in json.loads(result.stdout)}
    assert rows["vault.secret"]["Value"] is None
    assert rows["vault.secret"]["Source"] == "DEFAULT"


def test_params_confirmation_prompt_string_reads_as_set(invoke):
    """A custom confirmation prompt asks for confirmation, like `True` does."""

    @command
    @columns_option
    @option("--secret", prompt=True, confirmation_prompt="Repeat the secret:")
    def vault(secret):
        echo("ok")

    result = invoke(
        vault, "--no-color", "--columns", "id,confirmation_prompt", "--params"
    )
    assert result.exit_code == 0
    (row,) = [line for line in result.stdout.splitlines() if "vault.secret" in line]
    assert "✓" in row
    assert "✘" not in row


def test_recurse_subcommands(invoke):
    # ``help_command=False``: the auto-injected ``help`` subcommand is unrelated to
    # what this test covers (recursive parameter introspection) and is tested on its
    # own in test_commands.py. Keeping it out avoids coupling this fixture's row
    # count to Click's internal naming of its own ``--help`` option, which collides
    # with the ``help`` subcommand's name on some Click versions but not others.
    @group(params=[ShowParamsOption()], help_command=False)
    def show_params_cli_main():
        echo("main cmd")

    @show_params_cli_main.group(params=[], help_command=False)
    def show_params_sub_cmd():
        echo("subcommand")

    @show_params_sub_cmd.command()
    @option("--int-param", type=int, default=10)
    def show_params_sub_sub_cmd(int_param):
        echo(f"subsubcommand int_param is {int_param!r}")

    result = invoke(show_params_cli_main, "--params", color=False)

    expected_table: list[list] = [
        [
            f"show-params-cli-main.{CLICK_HELP_PARAM_NAME}",
            "-h, --help",
            "click.core.Option",
            "click.types.BoolParamType",
            "bool",
            "✘",
            "✘",
            "",
            f"SHOW_PARAMS_CLI_MAIN_{CLICK_HELP_PARAM_NAME.upper()}",
            False,
            "✓",
            True,
            "✓",
            "✘",
            1,
            "",
            "✘",
            False,
            "DEFAULT",
        ],
        [
            "show-params-cli-main.params",
            "--params",
            "click_extra.show_params.ShowParamsOption",
            "click.types.BoolParamType",
            "bool",
            "✘",
            "✘",
            "",
            "SHOW_PARAMS_CLI_MAIN_PARAMS",
            False,
            "✓",
            True,
            "✓",
            "✘",
            1,
            "",
            "✘",
            True,
            "COMMANDLINE",
        ],
        [
            f"show-params-cli-main.show-params-sub.{CLICK_HELP_PARAM_NAME}",
            "-h, --help",
            "click.core.Option",
            "click.types.BoolParamType",
            "bool",
            "✘",
            "✘",
            "",
            f"SHOW_PARAMS_SUB_{CLICK_HELP_PARAM_NAME.upper()}",
            False,
            "✓",
            True,
            "✓",
            "✘",
            1,
            "",
            "✘",
            False,
            "DEFAULT",
        ],
        [
            f"show-params-cli-main.show-params-sub.show-params-sub-sub.{CLICK_HELP_PARAM_NAME}",
            "-h, --help",
            "click.core.Option",
            "click.types.BoolParamType",
            "bool",
            "✘",
            "✘",
            "",
            f"SHOW_PARAMS_SUB_SUB_{CLICK_HELP_PARAM_NAME.upper()}",
            False,
            "✓",
            True,
            "✓",
            "✘",
            1,
            "",
            "✘",
            False,
            "DEFAULT",
        ],
        [
            "show-params-cli-main.show-params-sub.show-params-sub-sub.int_param",
            "--int-param INTEGER",
            "click_extra.parameters.Option",
            "click.types.IntParamType",
            "int",
            "✘",
            "✓",
            "",
            "SHOW_PARAMS_SUB_SUB_INT_PARAM",
            10,
            "✘",
            "",
            "✘",
            "✘",
            1,
            "",
            "✘",
            10,
            "DEFAULT",
        ],
    ]

    assert_table_content(result.stdout, expected_table)

    assert result.exit_code == 0


def test_subcommand_conflicts_with_parent_param(invoke):
    """A subcommand whose name matches its direct parent's param is skipped in the
    parameter tree (the config key would be ambiguous), but does not crash the CLI.

    .. code-block:: toml

        [root.alpha]
        # "foo" is ambiguous: is it the --foo param or the [root.alpha.foo] subcommand?
        foo = "apple"

    See: https://github.com/kdeldycke/click-extra/pull/1286
    """

    @click.group(params=[ShowParamsOption()])
    def root():
        pass

    @root.group()
    @option("--foo")
    def alpha(foo):
        pass

    @alpha.command("foo")
    def alpha_foo_cmd():
        """Subcommand named 'foo', same as alpha's --foo param."""

    result = invoke(root, "--params", color=False)
    # The CLI succeeds; the conflicting subcommand is excluded from the tree.
    assert result.exit_code == 0
    # The --foo option of alpha IS in the tree.
    assert "root.alpha.foo" in result.stdout
    # The foo subcommand's own --help param is NOT in the tree.
    assert "root.alpha.foo.help" not in result.stdout


def test_nested_subcommand_no_false_conflict_with_root_param(invoke):
    """A nested subcommand can share a name with a root-level param without conflict.

    The config paths are distinct (``root.verbose`` vs ``root.alpha.verbose``), so there
    is no ambiguity.

    See: https://github.com/kdeldycke/click-extra/pull/1286
    """

    @click.group(params=[ShowParamsOption()])
    @option("--verbose", is_flag=True)
    def root(verbose):
        pass

    @root.group()
    def alpha():
        pass

    @alpha.command("verbose")
    def alpha_verbose_cmd():
        """Subcommand named 'verbose', same as root's --verbose param."""

    result = invoke(root, "--params", color=False)
    assert result.exit_code == 0


# Shuffle the order of declaration to ensure behavior stability.
@pytest.mark.parametrize(
    ("opt1", "opt2"),
    tuple(permutations((show_params_option, table_format_option))),
)
@pytest.mark.parametrize("table_format", TableFormat)
def test_standalone_table_rendering(invoke, opt1, opt2, table_format):
    """Check all rendering styles of the table with standalone ``--params`` and
    ``--table-format`` option.
    """

    @click.command
    @opt1
    @opt2
    def show_params():
        echo("It works!")

    expected_table: list[list] = [
        [
            f"show-params.{CLICK_HELP_PARAM_NAME}",
            "--help",
            "click.core.Option",
            "click.types.BoolParamType",
            "bool",
            "✘",
            "✘",
            "",
            "",
            False,
            "✓",
            True,
            "✓",
            "✘",
            1,
            "",
            "✘",
            "None",
            "",
        ],
        [
            "show-params.params",
            "--params",
            "click_extra.show_params.ShowParamsOption",
            "click.types.BoolParamType",
            "bool",
            "✘",
            "✘",
            "",
            "",
            False,
            "✓",
            True,
            "✓",
            "✘",
            1,
            "",
            "✘",
            "None",
            "COMMANDLINE",
        ],
        [
            "show-params.table_format",
            "--table-format FORMAT",
            "click_extra.table_options.TableFormatOption",
            "click_extra.types.EnumChoice",
            "str",
            "✘",
            "✘",
            "",
            "",
            "'rounded-outline'",
            "✘",
            "",
            "✘",
            "✘",
            1,
            "",
            "✘",
            "None",
            "",
        ],
    ]

    # Check the default rendering style.
    for args in (
        # There is no impact with just the presence of @table_format_option decorator.
        ("--params",),
        # Both options are eager, so passing --table-format after --params makes
        # it too late to have an effect.
        ("--params", "--table-format", table_format),
    ):
        result = invoke(show_params, args)
        assert_table_content(result.stdout, expected_table)
        assert result.exit_code == 0

    # --table-format is explicitly set from now on, so its source is COMMANDLINE.
    expected_table[2][18] = "COMMANDLINE"

    # Serialization formats emit native types instead of styled glyphs.
    if table_format in SERIALIZATION_FORMATS:
        for row in expected_table:
            for i, cell in enumerate(row):
                if cell == "✘":
                    row[i] = False
                elif cell == "✓":
                    row[i] = True
            if row[5] == "":
                row[5] = None
            if row[7] == "":
                row[7] = None
            row[8] = [row[8]] if row[8] else []
            if (
                isinstance(row[9], str)
                and row[9].startswith("'")
                and row[9].endswith("'")
            ):
                row[9] = row[9][1:-1]
            # Flag value: empty cell means the attribute is absent (None); a quoted
            # string flag value (like --color's 'always') renders as a native string.
            if row[11] == "":
                row[11] = None
            elif (
                isinstance(row[11], str)
                and row[11].startswith("'")
                and row[11].endswith("'")
            ):
                row[11] = row[11][1:-1]
            # Prompt: empty cell means no prompt configured (None).
            if row[15] == "":
                row[15] = None
            if row[17] == "None":
                row[17] = None
            if row[18] == "":
                row[18] = None

    # Check the explicit rendering style of the table. Ignore colors, they'll be
    # checked in the next test.
    result = invoke(
        show_params, "--table-format", table_format, "--params", color=False
    )

    styler = STYLED_FORMATS.get(table_format)
    if styler is None:
        render_data = expected_table
        headers: tuple[str, ...] = ShowParamsOption.default_column_labels()
    else:
        # Styled formats translate the theme styling of cells and headers to
        # native markup instead of stripping it: reproduce the styling applied
        # by _format_param_row() and render_params_table() on the expected data.
        theme = get_current_theme()
        glyphs = {"✓": theme.success("✓"), "✘": theme.error("✘")}
        column_styles = {
            0: theme.invoked_command,  # ID.
            1: theme.option,  # Spec.
            4: theme.metavar,  # Python type.
            9: theme.default,  # Default.
            11: theme.default,  # Flag value.
        }
        render_data = []
        for row in expected_table:
            styled_row = []
            for i, cell in enumerate(row):
                text = str(cell)
                if text in glyphs:
                    styled_row.append(glyphs[text])
                elif text and i in column_styles:
                    styled_row.append(column_styles[i](text))
                else:
                    styled_row.append(cell)
            render_data.append(styled_row)
        bold = Style(bold=True)
        headers = tuple(
            bold(label) for label in ShowParamsOption.default_column_labels()
        )

    rendered = render_table(
        _sort_params_table(render_data),
        headers=headers,
        table_format=table_format,
    )
    if styler is not None:
        rendered = styler(rendered)
    rendered_table = rendered if rendered.endswith("\n") else rendered + "\n"

    # Compare content line by line to simplify reporting of differences.
    output_lines = result.stdout.strip().splitlines()
    expected_lines = rendered_table.strip().splitlines()
    assert len(output_lines) == len(expected_lines)
    for index in range(len(expected_lines)):
        assert output_lines[index] == expected_lines[index]

    # XXX Click.testing.Result always uses \n line endings, even on Windows.
    # "\r\n" are replaced by "\n" since the beginning of time:
    # https://github.com/pallets/click/commit/7360097ec25e89730f46b840aa050467c5a80e9e#diff-e52e4ddd58b7ef887ab03c04116e676f6280b824ab7469d5d3080e5cba4f2128R120
    # So we can't test the CSV dialects properly.
    if table_format not in CSV_FORMATS:
        assert result.stdout == rendered_table

    assert result.exit_code == 0


# Shuffle the order of declaration to ensure behavior stability.
@pytest.mark.parametrize(
    ("opt1", "opt2", "opt3"),
    tuple(permutations((show_params_option, table_format_option, color_option))),
)
@pytest.mark.parametrize("table_format", TableFormat)
def test_standalone_no_color_rendering(invoke, opt1, opt2, opt3, table_format):
    """Check that all rendering styles are responding to the ``--color`` option."""

    @click.command
    @opt1
    @opt2
    @opt3
    def show_params():
        echo("It works!")

    expected_table: list[list] = [
        [
            "show-params.color",
            "--color [auto|always|never]",
            "click_extra.color.ColorOption",
            "click_extra.color.ColorWhenChoice",
            "str",
            "✘",
            "✘",
            "",
            "",
            "'auto'",
            "✘",
            "'always'",
            "✘",
            "✘",
            1,
            "",
            "✘",
            "None",
            "",
        ],
        [
            f"show-params.{CLICK_HELP_PARAM_NAME}",
            "--help",
            "click.core.Option",
            "click.types.BoolParamType",
            "bool",
            "✘",
            "✘",
            "",
            "",
            False,
            "✓",
            True,
            "✓",
            "✘",
            1,
            "",
            "✘",
            "None",
            "",
        ],
        [
            "show-params.params",
            "--params",
            "click_extra.show_params.ShowParamsOption",
            "click.types.BoolParamType",
            "bool",
            "✘",
            "✘",
            "",
            "",
            False,
            "✓",
            True,
            "✓",
            "✘",
            1,
            "",
            "✘",
            "None",
            "COMMANDLINE",
        ],
        [
            "show-params.table_format",
            "--table-format FORMAT",
            "click_extra.table_options.TableFormatOption",
            "click_extra.types.EnumChoice",
            "str",
            "✘",
            "✘",
            "",
            "",
            "'rounded-outline'",
            "✘",
            "",
            "✘",
            "✘",
            1,
            "",
            "✘",
            "None",
            "",
        ],
    ]

    # Check the default rendering style.
    for args in (
        # There is no impact with just the presence of @color_option decorator.
        ("--params",),
        # Both options are eager, so passing --color after --params makes it too
        # late to have an effect.
        ("--params", "--color"),
        ("--params", "--color=never"),
    ):
        result = invoke(show_params, args)
        assert_table_content(result.stdout, expected_table)
        assert result.exit_code == 0

    # --color/--no-color is explicitly set from now on, so its source is COMMANDLINE.
    expected_table[0][18] = "COMMANDLINE"

    # Force --color.
    result = invoke(show_params, "--color", "--params")
    # --color is forced, so the table is colorized and doesn't match expected_table, unless we
    # strip all ANSI escape sequences.
    with pytest.raises(AssertionError):
        assert_table_content(result.stdout, expected_table)
    assert_table_content(strip_ansi(result.stdout), expected_table)
    assert result.exit_code == 0

    # Force --color=never.
    result = invoke(show_params, "--color=never", "--params")
    assert_table_content(result.stdout, expected_table)
    assert result.exit_code == 0

    # --table-format is explicitly set from now on, so its source is COMMANDLINE.
    expected_table[3][18] = "COMMANDLINE"

    # Serialization formats emit native types instead of styled glyphs.
    if table_format in SERIALIZATION_FORMATS:
        for row in expected_table:
            # Replace glyph strings with native booleans.
            for i, cell in enumerate(row):
                if cell == "✘":
                    row[i] = False
                elif cell == "✓":
                    row[i] = True
            # Hidden: empty string means None (Arguments have no hidden attr).
            if row[5] == "":
                row[5] = None
            # Allowed in conf?: empty string means no config option (None).
            if row[7] == "":
                row[7] = None
            # Env. vars. become a list (index 8).
            row[8] = [row[8]] if row[8] else []
            # Default value: strip repr quotes (index 9).
            if (
                isinstance(row[9], str)
                and row[9].startswith("'")
                and row[9].endswith("'")
            ):
                row[9] = row[9][1:-1]
            # Flag value: empty cell means the attribute is absent (None); a quoted
            # string flag value (like --color's 'always') renders as a native string.
            if row[11] == "":
                row[11] = None
            elif (
                isinstance(row[11], str)
                and row[11].startswith("'")
                and row[11].endswith("'")
            ):
                row[11] = row[11][1:-1]
            # Prompt: empty cell means no prompt configured (None).
            if row[15] == "":
                row[15] = None
            # Value: "None" string becomes None (index 17).
            if row[17] == "None":
                row[17] = None
            # Source: empty string means None (index 18).
            if row[18] == "":
                row[18] = None

    # Check the explicit rendering style of the table.
    result = invoke(
        show_params, "--color=never", "--table-format", table_format, "--params"
    )

    rendered = render_table(
        _sort_params_table(expected_table),
        headers=ShowParamsOption.default_column_labels(),
        table_format=table_format,
    )
    # Tabulate-based formats don't end with a newline; echo() adds one.
    # Serialization/CSV/vertical formats already include a trailing newline.
    rendered_table = rendered if rendered.endswith("\n") else rendered + "\n"

    # Compare content line by line to simplify reporting of differences.
    output_lines = result.stdout.strip().splitlines()
    expected_lines = rendered_table.strip().splitlines()
    assert len(output_lines) == len(expected_lines)
    for index in range(len(expected_lines)):
        line = output_lines[index]
        # XXX CSV dialects are not rendered with echo but with print and are not
        # sensitive to Click colorization settings.
        if table_format in CSV_FORMATS:
            line = strip_ansi(line)
        assert line == expected_lines[index]

    # XXX Click.testing.Result always uses \n line endings, even on Windows.
    # "\r\n" are replaced by "\n" since the beginning of time:
    # https://github.com/pallets/click/commit/7360097ec25e89730f46b840aa050467c5a80e9e#diff-e52e4ddd58b7ef887ab03c04116e676f6280b824ab7469d5d3080e5cba4f2128R120
    # So we can't test the CSV dialects properly.
    if table_format not in CSV_FORMATS:
        assert result.stdout == rendered_table
    assert result.exit_code == 0


@pytest.mark.parametrize(
    ("opt", "expected"),
    [
        (click.Option(["--foo"]), "required"),
        (click.Option(["--inc"], multiple=True), "required"),
        (click.Option(["--flag"], is_flag=True), "flag"),
        (click.Option(["--shout/--no-shout"]), "flag"),
        (click.Option(["-v", "--verbose"], count=True), "flag"),
        # A flag with a non-bool flag_value (like NoConfigOption) reports
        # is_bool_flag=False yet still takes no value: it must stay "flag". This is
        # why the classifier keys off is_flag rather than is_bool_flag.
        (
            click.Option(["--no-cfg"], is_flag=True, flag_value="x", default=None),
            "flag",
        ),
        # is_flag=False carrying a flag_value is Click's optional-value option.
        (
            click.Option(["--color"], is_flag=False, flag_value="always", default=None),
            "optional",
        ),
    ],
)
def test_option_value_kind(opt, expected):
    assert option_value_kind(opt) == expected


def test_resilient_context_computes_no_callable_default():
    """An introspection context reads a command, and computes none of its defaults."""
    computed = []

    def ripest():
        computed.append("pear")
        return "pear"

    pick = click.Command(
        "pick",
        params=[
            click.Option(["--fruit"], default=ripest),
            click.Option(["--crates"], default=3),
            click.Argument(["basket"], default=ripest),
        ],
    )
    ctx = make_resilient_context(pick)
    assert not computed
    # A static default still reaches the context.
    assert ctx.params == {"fruit": None, "crates": 3, "basket": None}
    # The command keeps its defaults, for the run that comes next.
    assert [param.default for param in pick.params] == [ripest, 3, ripest]


def test_resilient_context_keeps_the_hook_of_the_command():
    """A group that fills its context in `make_context()` still lists its subcommands.

    Flask's `FlaskGroup` stores there the loader of the application whose commands it
    lists.
    """

    class Orchard(click.Group):
        def make_context(self, info_name, args, parent=None, **extra):
            extra["obj"] = ["apple", "pear"]
            return super().make_context(info_name, args, parent, **extra)

        def list_commands(self, ctx):
            return ctx.obj

        def get_command(self, ctx, cmd_name):
            return click.Command(cmd_name)

    orchard = Orchard("orchard")
    ctx = make_resilient_context(orchard)
    assert [name for name, _ in iter_subcommands(orchard, ctx)] == ["apple", "pear"]


def test_iter_subcommands_hidden_handling():
    cli = click.Group("cli")
    cli.add_command(click.Command("visible"))
    cli.add_command(click.Command("secret", hidden=True))
    ctx = make_resilient_context(cli, "cli")
    # Hidden subcommands are skipped by default, kept when asked.
    assert [name for name, _ in iter_subcommands(cli, ctx)] == ["visible"]
    assert [name for name, _ in iter_subcommands(cli, ctx, skip_hidden=False)] == [
        "secret",
        "visible",
    ]


def test_iter_subcommands_empty_for_non_group():
    leaf = click.Command("leaf")
    ctx = make_resilient_context(leaf, "leaf")
    assert list(iter_subcommands(leaf, ctx)) == []


def test_iter_params_for_display_follows_the_help_screen():
    """Presentation order, not the processing order carried by ``params``."""

    # `--zest` is promoted above the DEFAULT_PRIORITY line, `--chop` demoted below
    # it, and `--simmer` is left where it was declared.
    @command(params=[], option_priorities={"--zest": 1, "--chop": 200})
    @option("--chop")
    @option("--simmer")
    @option("--zest")
    @argument("bowl")
    def cli(chop, simmer, zest, bowl):
        """Kitchen."""

    ctx = make_resilient_context(cli, "cli")
    assert [p.name for p in cli.params] == ["chop", "simmer", "zest", "bowl"]
    assert [p.name for p in iter_params_for_display(cli, ctx)] == [
        "bowl",
        "zest",
        "simmer",
        "chop",
        CLICK_HELP_PARAM_NAME,
    ]


def test_iter_params_for_display_keeps_option_groups_together():
    """Options declared in a Cloup group are yielded under that group."""

    @command(params=[])
    @option_group("Seasoning", option("--salt"), option("--pepper"))
    @option("--bowl")
    def cli(salt, pepper, bowl):
        """Kitchen."""

    ctx = make_resilient_context(cli, "cli")
    assert [p.name for p in iter_params_for_display(cli, ctx)] == [
        "salt",
        "pepper",
        "bowl",
        CLICK_HELP_PARAM_NAME,
    ]


def test_iter_params_for_display_falls_back_to_get_params():
    """A plain Click command holds a single order, and it is the one to yield."""
    cli = click.Command(
        "cli",
        params=[click.Option(["--chop"]), click.Argument(["bowl"])],
    )
    ctx = make_resilient_context(cli, "cli")
    assert [p.name for p in iter_params_for_display(cli, ctx)] == [
        "chop",
        "bowl",
        CLICK_HELP_PARAM_NAME,
    ]


def test_iter_params_for_display_yields_late_additions_last():
    """A parameter attached after construction is missing from the cached groups."""

    @command(params=[])
    @option("--chop")
    def cli(chop, simmer):
        """Kitchen."""

    cli.params.append(click.Option(["--simmer"]))
    ctx = make_resilient_context(cli, "cli")
    assert [p.name for p in iter_params_for_display(cli, ctx)] == [
        "chop",
        CLICK_HELP_PARAM_NAME,
        "simmer",
    ]


def test_help_column_is_opt_in(invoke):
    """The Help column exists, stays out of the way, and answers to its ID."""

    # --columns is not a default option: a CLI that wants column projection
    # opts into it, exactly like the wrapper does for foreign CLIs.
    @command
    @columns_option
    @option("--city", default="Oslo", help="Where to look up the forecast.")
    def weather(city):
        echo(city)

    assert "help" in ShowParamsOption.column_ids()
    assert "help" not in ShowParamsOption.default_column_ids()

    default = invoke(weather, "--table-format", "json", "--params", color=False)
    assert default.exit_code == 0
    assert all("Help" not in row for row in json.loads(default.stdout))

    selected = invoke(
        weather,
        "--table-format",
        "json",
        "--params",
        "--columns",
        "id,help",
        color=False,
    )
    assert selected.exit_code == 0
    rows = {row["ID"]: row["Help"] for row in json.loads(selected.stdout)}
    assert rows["weather.city"] == "Where to look up the forecast."
    # Dynamically-computed help resolves here too, not just in the man page.
    assert rows["weather.verbose"].startswith("Increase the default")


def test_help_column_paints_the_deprecation_marker(invoke):
    """The marker takes the slot the help screen paints it with.

    Every other column of the rendered table is themed, and the marker is the
    one part of this one Click Extra writes rather than the CLI author.
    """
    theme = get_current_theme()

    @command
    @columns_option
    @option("--city", help="Where to look up.", deprecated=True)
    def weather(city):
        echo(city)

    result = invoke(weather, "--columns", "id,help", "--params", color=True)
    assert result.exit_code == 0
    assert theme.deprecated("(DEPRECATED)") in result.stdout
    # A structured render stays clean: escapes there would corrupt the value.
    structured = invoke(
        weather,
        "--table-format",
        "json",
        "--columns",
        "id,help",
        "--params",
        color=True,
    )
    assert structured.exit_code == 0
    rows = {row["ID"]: row["Help"] for row in json.loads(structured.stdout)}
    assert rows["weather.city"] == "Where to look up. (DEPRECATED)"


PARAMETER_SPEC_CLICK_VERSION = (8, 6)
"""Click release naming a parameter by `Parameter.spec` in a deprecation notice.

From that release on, Click prints the flag with the longest prefix: `--apt-cyg`
for `--apt-cyg/--no-apt-cyg`. Below it Click prints the `apt_cyg` identifier,
which Click Extra replaces with every spelling.
"""

DEPRECATED_FLAG_NAME = (
    "--apt-cyg"
    if tuple(int(p) for p in importlib.metadata.version("click").split(".")[:2])
    >= PARAMETER_SPEC_CLICK_VERSION
    else "--apt-cyg / --no-apt-cyg"
)
"""How a notice names `--apt-cyg/--no-apt-cyg` on the installed Click."""


def test_option_deprecation_notice_names_its_flags(invoke):
    """The notice names a flag a user types, not the identifier Click derived.

    Below `PARAMETER_SPEC_CLICK_VERSION`, Click reports `human_readable_name`,
    which for an option is `self.name`: the one spelling that appears nowhere
    on the command line.
    """

    @command
    @option("--apt-cyg/--no-apt-cyg", default=False, deprecated="upstream is gone")
    def weather(apt_cyg):
        echo(apt_cyg)

    result = invoke(weather, "--apt-cyg", color=False)
    assert result.exit_code == 0
    assert (
        f"DeprecationWarning: The option {DEPRECATED_FLAG_NAME!r} is deprecated."
        " upstream is gone" in result.stderr
    )


@pytest.mark.parametrize(
    ("envvar", "hint"),
    (
        (None, "(env var: 'WEATHER_UNITS')"),
        ("TEMPERATURE_SCALE", "(env var: 'TEMPERATURE_SCALE', 'WEATHER_UNITS')"),
    ),
)
def test_option_error_hint_names_each_environment_variable(invoke, envvar, hint):
    """The hint of a failing option quotes each variable that feeds it.

    Click Extra stores every `envvar` as a tuple, which the hint must not print
    as its `repr`.
    """

    @command(context_settings={"show_envvar": True})
    @option("--units", type=Choice(["celsius", "fahrenheit"]), envvar=envvar)
    def weather(units):
        echo(units)

    result = invoke(weather, "--units", "kelvin", color=False)
    assert result.exit_code == 2
    assert f"Invalid value for '--units' {hint}: 'kelvin'" in result.stderr


def test_deprecation_notice_reaches_a_configuration_file(invoke, create_config):
    """A file switching a deprecated parameter on gets the notice too.

    Click stops one rank short of the configuration, so the one place a
    selection outlives the project it names said nothing.
    """

    @command
    @option("--apt-cyg/--no-apt-cyg", default=False, deprecated="upstream is gone")
    def weather(apt_cyg):
        echo(apt_cyg)

    conf = create_config("weather.toml", "[weather]\napt-cyg = true\n")

    result = invoke(weather, "--config", str(conf), color=False)
    assert result.exit_code == 0
    assert result.stdout.endswith("True\n")
    assert result.stderr.count("DeprecationWarning") == 1
    assert (
        f"DeprecationWarning: The option {DEPRECATED_FLAG_NAME!r} is deprecated."
        " upstream is gone" in result.stderr
    )


def test_deprecation_notice_stays_silent_on_the_default(invoke):
    """Nobody asked for the parameter, so nothing announces it."""

    @command
    @option("--apt-cyg/--no-apt-cyg", default=False, deprecated="upstream is gone")
    def weather(apt_cyg):
        echo(apt_cyg)

    result = invoke(weather, "--no-config", color=False)
    assert result.exit_code == 0
    assert "DeprecationWarning" not in result.stderr


def test_deprecation_notice_is_emitted_once(invoke, create_config):
    """A parameter named on both the command line and in a file warns once."""

    @command
    @option("--apt-cyg/--no-apt-cyg", default=False, deprecated="upstream is gone")
    def weather(apt_cyg):
        echo(apt_cyg)

    conf = create_config("weather.toml", "[weather]\napt-cyg = true\n")

    result = invoke(weather, "--config", str(conf), "--apt-cyg", color=False)
    assert result.exit_code == 0
    assert result.stderr.count("DeprecationWarning") == 1


def test_help_column_is_documented():
    """The auto-generated column reference covers the opt-in column too."""
    md = ShowParamsOption.render_doc_table()
    assert "| `Help` | " in md


def _option_classes() -> list[type[click.Option]]:
    """Every option class click-extra defines with a constructor of its own."""

    def walk(cls: type[click.Option]) -> list[type[click.Option]]:
        subclasses: list[type[click.Option]] = cls.__subclasses__()
        return [c for sub in subclasses for c in (sub, *walk(sub))]

    return sorted(
        {
            cls
            for cls in walk(click.Option)
            if cls.__module__.startswith("click_extra.") and "__init__" in vars(cls)
        },
        key=lambda cls: f"{cls.__module__}.{cls.__qualname__}",
    )


POSITIONAL_DEFINITIONS = frozenset({"SortByOption"})
"""Option classes taking positional definitions ahead of `param_decls`.

`SortByOption` reads its column definitions positionally, which is why its
`param_decls` is keyword-only (see `click_extra.decorators.sort_by_option`).
"""


@pytest.mark.parametrize(
    "option_class", _option_classes(), ids=lambda cls: cls.__qualname__
)
def test_option_constructors_share_one_shape(option_class):
    """`param_decls` first, then annotated keyword-only arguments, then `**kwargs`.

    One shape across every option class: a caller never has to look up the
    positional order of a passthrough, and an unannotated one cannot slip in.
    """
    parameters = list(inspect.signature(option_class.__init__).parameters.values())
    assert parameters[0].name == "self"
    named = parameters[1:-1]
    if option_class.__name__ in POSITIONAL_DEFINITIONS:
        assert named[0].kind is inspect.Parameter.VAR_POSITIONAL
        named = named[1:]
    decls, *rest = named
    assert decls.name == "param_decls"
    assert decls.annotation == "Sequence[str] | None"
    assert decls.default is None
    if option_class.__name__ not in POSITIONAL_DEFINITIONS:
        assert decls.kind is inspect.Parameter.POSITIONAL_OR_KEYWORD
    for parameter in rest:
        assert parameter.kind is inspect.Parameter.KEYWORD_ONLY, parameter.name
        assert parameter.annotation is not inspect.Parameter.empty, parameter.name
    assert parameters[-1].kind is inspect.Parameter.VAR_KEYWORD
    assert parameters[-1].annotation == "Any"


@pytest.mark.parametrize(
    "option_class", _option_classes(), ids=lambda cls: cls.__qualname__
)
def test_option_constructors_leave_the_root_logger_alone(option_class):
    """Building an option changes neither the handlers nor the level of ``root``.

    An option is built when its command is decorated, so when the module of the
    command is imported. The root logger belongs to the whole process by then: an
    application importing the CLI, or pytest collecting it, has its handlers there.
    """
    # A run of a plain Click command that failed while parsing, in an earlier
    # test, holds a handler until its context is collected. Collect first: a
    # handler released in the middle of the test must not be put back after it.
    gc.collect()
    root = logging.getLogger()
    handlers, level = root.handlers[:], root.level
    try:
        option_class()
        assert root.handlers == handlers
        assert root.level == level
    finally:
        root.handlers[:] = handlers
        root.setLevel(level)


@pytest.mark.parametrize(
    "option_class", _option_classes(), ids=lambda cls: cls.__qualname__
)
def test_options_lend_the_root_logger_a_handler_for_the_run(option_class):
    """Each option gives ``root`` the handler of Click Extra when Click prepares
    to parse a command line, and takes it back when the context closes.

    Any of these options may report through log records: none may count on
    another option of the command to bring the handler that prints them.

    Click 9 builds no parser: the option lends the handler when Click processes it,
    so the test calls the option's ``handle_parse_result`` with the processing of
    Click itself left out.
    """
    # A run of a plain Click command that failed while parsing, in an earlier
    # test, holds that handler until its context is collected.
    gc.collect()
    root = logging.getLogger()
    handlers = root.handlers[:]
    option = option_class()
    cli = click.Command("orchard", params=[option])
    ctx = click.Context(cli, info_name="orchard")
    try:
        if _CLICK_HAS_MAKE_PARSER:
            # Click registers every parameter on the parser before it processes any.
            cli.make_parser(ctx)
        else:
            with patch.object(
                click.Parameter,
                "handle_parse_result",
                lambda self, ctx, opts, args: (None, args),
            ):
                option.handle_parse_result(ctx, {}, [])
        (lent,) = [h for h in root.handlers if h not in handlers]
        assert isinstance(lent, StreamHandler)
    finally:
        ctx.close()
    assert root.handlers == handlers


def test_params_lists_the_envvars_a_subcommand_reads(invoke):
    """A subcommand setting its own `auto_envvar_prefix` is listed under it.

    The walk behind `--params` builds each subcommand's context the way Click
    does for a real invocation, context settings included. A prefix derived from
    the parent's would list `GARDEN_PLANT_CROP`, a variable the CLI never reads.
    """

    @group(help_command=False)
    def garden():
        pass

    @garden.command(context_settings={"auto_envvar_prefix": "SOW"})
    @option("--crop")
    def plant(crop):
        echo(f"Planting {crop}")

    result = invoke(garden, "plant", env={"SOW_CROP": "beans"})
    assert result.output == "Planting beans\n"

    result = invoke(garden, "--params", "--table-format", "json", color=False)
    assert result.exit_code == 0, result.stderr
    rows = {row["ID"]: row for row in json.loads(result.stdout)}
    assert rows["garden.plant.crop"]["Env. vars."] == ["SOW_CROP"]
