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
import json
import tomllib
from pathlib import PurePosixPath

import hjson
import pytest
import tabulate
import yaml
from extra_platforms import is_windows
from wcwidth import list_term_programs, wcswidth
from wcwidth import width as cell_width

from click_extra import (
    BadParameter,
    Color,
    Command,
    Context,
    MissingExtraError,
    Style,
    columns_option,
    command,
    echo,
    group,
    option,
    option_group,
    pass_context,
    sort_by_option,
    strip_ansi,
    style,
    table_format_option,
)
from click_extra.columns import ColumnSpec, select_columns
from click_extra.config.formats import parse_xml
from click_extra.pytest import command_decorators
from click_extra.table import (
    CSV_FORMATS,
    SERIALIZATION_FORMATS,
    STYLED_FORMATS,
    WRAPPABLE_FORMATS,
    CornerHeader,
    TableFormat,
    _apply_default,
    _setup_tabulate,
    _strip_none,
    _visible_width,
    corner_header,
    print_data,
    print_table,
    render_table,
    serialize_data,
)
from click_extra.table_options import (
    ColumnsOption,
    ColumnsType,
    SortByOption,
    _column_sort_key,
    column_sort_key,
)


@pytest.mark.once
def test_table_formats_definition():
    """Check all table formats are accounted for and properly named."""
    # Click Extra registers its custom `aligned` format into tabulate lazily, on
    # first render. Trigger that setup so the registry below reflects the
    # fully-configured state.
    _setup_tabulate()

    # Formats from tabulate.
    tabulate_formats = [
        (f.upper(), f.replace("_", "-"))
        for f in tabulate._table_formats  # ty: ignore[missing-attribute]
    ]

    # Formats derived from CSV dialects.
    csv_dialects = [
        (f"CSV_{d.replace('-', '_').upper()}", f"csv-{d}") for d in csv.list_dialects()
    ]
    # Every format named after a dialect is rendered by the csv module.
    assert {f for f in TableFormat if f.value.startswith("csv")} == CSV_FORMATS

    # Formats re-implemented after cli-helpers.
    cli_helpers_formats = [("CSV", "csv"), ("VERTICAL", "vertical")]

    # Structured data serialization formats.
    serialization_formats = [
        ("HJSON", "hjson"),
        ("JSON", "json"),
        ("JSON5", "json5"),
        ("JSONC", "jsonc"),
        ("TOML", "toml"),
        ("XML", "xml"),
        ("YAML", "yaml"),
    ]

    table_formats = {(f.name, f.value) for f in TableFormat}

    # All tabulate formats are listed in our TableFormat enum.
    assert set(tabulate_formats) <= table_formats

    # All CSV variants are listed in our TableFormat enum.
    assert set(csv_dialects) <= table_formats

    # All cli-helpers formats are listed in our TableFormat enum.
    assert set(cli_helpers_formats) <= table_formats

    # All serialization formats are listed in our TableFormat enum.
    assert set(serialization_formats) <= table_formats

    # No duplicates.
    all_formats = (
        set(tabulate_formats)
        | set(csv_dialects)
        | set(cli_helpers_formats)
        | set(serialization_formats)
    )
    assert len(all_formats) == len(table_formats)
    assert all_formats == table_formats

    # Sorted alphabetically by format name.
    assert [f.name for f in TableFormat] == sorted(f.name for f in TableFormat)


@pytest.mark.parametrize(
    ("cmd_decorator", "cmd_type"),
    command_decorators(with_types=True),
)
def test_unrecognized_format(invoke, cmd_decorator, cmd_type):
    @cmd_decorator
    @table_format_option
    def table_cli():
        echo("It works!")

    result = invoke(table_cli, "--table-format", "random", color=False)
    assert not result.stdout

    group_help = " COMMAND [ARGS]..." if "group" in cmd_type else ""
    assert result.stderr == (
        f"Usage: table-cli [OPTIONS]{group_help}\n"
        "Try 'table-cli --help' for help.\n\n"
        "Error: Invalid value for '--table-format': 'random' is not one of "
        "'aligned', 'asciidoc', 'colon-grid', 'csv', 'csv-excel', 'csv-excel-tab', "
        "'csv-unix', 'double-grid', 'double-outline', 'fancy-grid', 'fancy-outline', 'github', "
        "'grid', 'heavy-grid', 'heavy-outline', 'hjson', 'html', 'jira', 'json', 'json5', 'jsonc', 'latex', "
        "'latex-booktabs', 'latex-longtable', 'latex-raw', 'mediawiki', 'mixed-grid', "
        "'mixed-outline', 'moinmoin', 'orgtbl', 'outline', 'pipe', 'plain', 'presto', "
        "'pretty', 'psql', 'rounded-grid', 'rounded-outline', 'rst', 'simple', "
        "'simple-grid', 'simple-outline', 'textile', 'toml', 'tsv', 'unsafehtml', 'vertical', 'xml', 'yaml', "
        "'youtrack'.\n"
    )

    assert result.exit_code == 2


def test_corner_header():
    assert corner_header("City", "Month") == "↓ City \\ Month →"


@pytest.mark.parametrize(
    ("table_format", "expected"),
    (
        # Most formats show the label of corner_header().
        (TableFormat.ROUNDED_OUTLINE, "│ ↓ City \\ Month → │ Jan │"),
        (TableFormat.HTML, "<th>↓ City \\ Month →</th>"),
        # A backslash the format reads as markup is escaped.
        (TableFormat.GITHUB, "| ↓ City \\\\ Month → | Jan |"),
        (TableFormat.PIPE, "| ↓ City \\\\ Month → | Jan |"),
        (TableFormat.RST, "↓ City \\\\ Month →  Jan"),
        (TableFormat.LATEX_RAW, "↓ City \\textbackslash{} Month → & Jan"),
        # A field name, or a label without columns to its right, keeps the rows.
        (TableFormat.CSV, "City,Jan\r\n"),
        (TableFormat.TSV, "City \tJan\n"),
        (TableFormat.JSON, '"City": "Paris"'),
        (TableFormat.YAML, "- City: Paris\n"),
        (TableFormat.TOML, 'City = "Paris"\n'),
        (TableFormat.XML, "<City>Paris</City>"),
        (TableFormat.VERTICAL, "City | Paris\n"),
    ),
)
def test_corner_header_label_per_format(table_format, expected):
    output = render_table(
        [["Paris", "7"]],
        [CornerHeader("City", "Month"), "Jan"],
        table_format=table_format,
    )
    assert expected in output


def test_corner_header_keeps_its_backslash_in_rst():
    """reST drops a backslash followed by a space, so the corner escapes its own."""
    publish_doctree = pytest.importorskip("docutils.core").publish_doctree
    source = render_table(
        [["Paris", "7"]],
        [CornerHeader("City", "Month"), "Jan"],
        table_format=TableFormat.RST,
    )
    assert "↓ City \\ Month →" in publish_doctree(source).astext()


def test_print_table_corner_header(capsys):
    print_table(
        [["Paris", "7"]],
        [CornerHeader("City", "Month"), "Jan"],
        table_format=TableFormat.CSV,
    )
    assert capsys.readouterr().out == "City,Jan\r\nParis,7\r\n"


aligned_table = """\
Day    Temperature
1      42.9
2
Friday Hot 🥵
"""

asciidoc_table = (
    '[cols="<8,<13",options="header"]\n'
    "|====\n"
    "| Day    | Temperature \n"
    "| 1      | 42.9        \n"
    "| 2      |             \n"
    "| Friday | Hot 🥵      \n"
    "|====\n"
)

colon_grid_table = """\
+--------+-------------+
| Day    | Temperature |
+:=======+:============+
| 1      | 42.9        |
+--------+-------------+
| 2      |             |
+--------+-------------+
| Friday | Hot 🥵      |
+--------+-------------+
"""

csv_table = """\
Day,Temperature\r
1,42.9\r
2,\r
Friday,Hot 🥵\r
"""

csv_excel_table = csv_table

csv_excel_tab_table = """\
Day\tTemperature\r
1\t42.9\r
2\t\r
Friday\tHot 🥵\r
"""

csv_unix_table = """\
"Day","Temperature"
"1","42.9"
"2",""
"Friday","Hot 🥵"
"""

double_grid_table = """\
╔════════╦═════════════╗
║ Day    ║ Temperature ║
╠════════╬═════════════╣
║ 1      ║ 42.9        ║
╠════════╬═════════════╣
║ 2      ║             ║
╠════════╬═════════════╣
║ Friday ║ Hot 🥵      ║
╚════════╩═════════════╝
"""

double_outline_table = """\
╔════════╦═════════════╗
║ Day    ║ Temperature ║
╠════════╬═════════════╣
║ 1      ║ 42.9        ║
║ 2      ║             ║
║ Friday ║ Hot 🥵      ║
╚════════╩═════════════╝
"""

fancy_grid_table = """\
╒════════╤═════════════╕
│ Day    │ Temperature │
╞════════╪═════════════╡
│ 1      │ 42.9        │
├────────┼─────────────┤
│ 2      │             │
├────────┼─────────────┤
│ Friday │ Hot 🥵      │
╘════════╧═════════════╛
"""

fancy_outline_table = """\
╒════════╤═════════════╕
│ Day    │ Temperature │
╞════════╪═════════════╡
│ 1      │ 42.9        │
│ 2      │             │
│ Friday │ Hot 🥵      │
╘════════╧═════════════╛
"""

github_table = """\
| Day    | Temperature |
| :----- | :---------- |
| 1      | 42.9        |
| 2      |             |
| Friday | Hot 🥵      |
"""

grid_table = """\
+--------+-------------+
| Day    | Temperature |
+========+=============+
| 1      | 42.9        |
+--------+-------------+
| 2      |             |
+--------+-------------+
| Friday | Hot 🥵      |
+--------+-------------+
"""

heavy_grid_table = """\
┏━━━━━━━━┳━━━━━━━━━━━━━┓
┃ Day    ┃ Temperature ┃
┣━━━━━━━━╋━━━━━━━━━━━━━┫
┃ 1      ┃ 42.9        ┃
┣━━━━━━━━╋━━━━━━━━━━━━━┫
┃ 2      ┃             ┃
┣━━━━━━━━╋━━━━━━━━━━━━━┫
┃ Friday ┃ Hot 🥵      ┃
┗━━━━━━━━┻━━━━━━━━━━━━━┛
"""

heavy_outline_table = """\
┏━━━━━━━━┳━━━━━━━━━━━━━┓
┃ Day    ┃ Temperature ┃
┣━━━━━━━━╋━━━━━━━━━━━━━┫
┃ 1      ┃ 42.9        ┃
┃ 2      ┃             ┃
┃ Friday ┃ Hot 🥵      ┃
┗━━━━━━━━┻━━━━━━━━━━━━━┛
"""

hjson_table = """\
[
  {
    Day: 1
    Temperature: 42.9
  }
  {
    Day: 2
    Temperature: null
  }
  {
    Day: Friday
    Temperature: Hot 🥵
  }
]
"""

html_table = """\
<table>
<thead>
<tr><th>Day   </th><th>Temperature</th></tr>
</thead>
<tbody>
<tr><td>1     </td><td>42.9       </td></tr>
<tr><td>2     </td><td>           </td></tr>
<tr><td><span style="color: blue">Friday</span></td>\
<td><span style="color: red; font-weight: bold">Hot 🥵</span>     </td></tr>
</tbody>
</table>
"""

json_table = """\
[
  {
    "Day": 1,
    "Temperature": 42.9
  },
  {
    "Day": 2,
    "Temperature": null
  },
  {
    "Day": "Friday",
    "Temperature": "Hot 🥵"
  }
]
"""

json5_table = json_table

jsonc_table = json_table

jira_table = """\
|| Day    || Temperature ||
| 1      | 42.9        |
| 2      |             |
| {color:blue}Friday{color} | {color:red}*Hot 🥵*{color}      |
"""

latex_table = """\
\\begin{tabular}{ll}
\\hline
 Day    & Temperature \\\\
\\hline
 1      & 42.9        \\\\
 2      &             \\\\
 \\textcolor{blue}{Friday} & \\textcolor{red}{\\textbf{Hot 🥵}}      \\\\
\\hline
\\end{tabular}
"""

latex_booktabs_table = """\
\\begin{tabular}{ll}
\\toprule
 Day    & Temperature \\\\
\\midrule
 1      & 42.9        \\\\
 2      &             \\\\
 \\textcolor{blue}{Friday} & \\textcolor{red}{\\textbf{Hot 🥵}}      \\\\
\\bottomrule
\\end{tabular}
"""

latex_longtable_table = """\
\\begin{longtable}{ll}
\\hline
 Day    & Temperature \\\\
\\hline
\\endhead
 1      & 42.9        \\\\
 2      &             \\\\
 \\textcolor{blue}{Friday} & \\textcolor{red}{\\textbf{Hot 🥵}}      \\\\
\\hline
\\end{longtable}
"""

latex_raw_table = """\
\\begin{tabular}{ll}
\\hline
 Day    & Temperature \\\\
\\hline
 1      & 42.9        \\\\
 2      &             \\\\
 \\textcolor{blue}{Friday} & \\textcolor{red}{\\textbf{Hot 🥵}}      \\\\
\\hline
\\end{tabular}
"""

mediawiki_table = """\
{| class="wikitable" style="text-align: left;"
|+ <!-- caption -->
|-
! Day    !! Temperature
|-
| 1      || 42.9
|-
| 2      ||
|-
| <span style="color: blue">Friday</span> || \
<span style="color: red; font-weight: bold">Hot 🥵</span>
|}
"""

mixed_grid_table = """\
┍━━━━━━━━┯━━━━━━━━━━━━━┑
│ Day    │ Temperature │
┝━━━━━━━━┿━━━━━━━━━━━━━┥
│ 1      │ 42.9        │
├────────┼─────────────┤
│ 2      │             │
├────────┼─────────────┤
│ Friday │ Hot 🥵      │
┕━━━━━━━━┷━━━━━━━━━━━━━┙
"""

mixed_outline_table = """\
┍━━━━━━━━┯━━━━━━━━━━━━━┑
│ Day    │ Temperature │
┝━━━━━━━━┿━━━━━━━━━━━━━┥
│ 1      │ 42.9        │
│ 2      │             │
│ Friday │ Hot 🥵      │
┕━━━━━━━━┷━━━━━━━━━━━━━┙
"""

moinmoin_table = """\
|| ''' Day    ''' || ''' Temperature ''' ||
||  1       ||  42.9         ||
||  2       ||               ||
||  Friday  ||  Hot 🥵       ||
"""

orgtbl_table = """\
| Day    | Temperature |
|--------+-------------|
| 1      | 42.9        |
| 2      |             |
| Friday | Hot 🥵      |
"""

outline_table = """\
+--------+-------------+
| Day    | Temperature |
+========+=============+
| 1      | 42.9        |
| 2      |             |
| Friday | Hot 🥵      |
+--------+-------------+
"""

pipe_table = """\
| Day    | Temperature |
| :----- | :---------- |
| 1      | 42.9        |
| 2      |             |
| Friday | Hot 🥵      |
"""

plain_table = """\
Day     Temperature
1       42.9
2
Friday  Hot 🥵
"""

presto_table = """\
 Day    | Temperature
--------+-------------
 1      | 42.9
 2      |
 Friday | Hot 🥵
"""

pretty_table = """\
+--------+-------------+
|  Day   | Temperature |
+--------+-------------+
|   1    |    42.9     |
|   2    |             |
| Friday |   Hot 🥵    |
+--------+-------------+
"""

psql_table = """\
+--------+-------------+
| Day    | Temperature |
|--------+-------------|
| 1      | 42.9        |
| 2      |             |
| Friday | Hot 🥵      |
+--------+-------------+
"""

rounded_grid_table = """\
╭────────┬─────────────╮
│ Day    │ Temperature │
├────────┼─────────────┤
│ 1      │ 42.9        │
├────────┼─────────────┤
│ 2      │             │
├────────┼─────────────┤
│ Friday │ Hot 🥵      │
╰────────┴─────────────╯
"""

rounded_outline_table = """\
╭────────┬─────────────╮
│ Day    │ Temperature │
├────────┼─────────────┤
│ 1      │ 42.9        │
│ 2      │             │
│ Friday │ Hot 🥵      │
╰────────┴─────────────╯
"""

rst_table = """\
======  ===========
Day     Temperature
======  ===========
1       42.9
2
Friday  Hot 🥵
======  ===========
"""

simple_table = """\
Day     Temperature
------  -----------
1       42.9
2
Friday  Hot 🥵
"""

simple_grid_table = """\
┌────────┬─────────────┐
│ Day    │ Temperature │
├────────┼─────────────┤
│ 1      │ 42.9        │
├────────┼─────────────┤
│ 2      │             │
├────────┼─────────────┤
│ Friday │ Hot 🥵      │
└────────┴─────────────┘
"""

simple_outline_table = """\
┌────────┬─────────────┐
│ Day    │ Temperature │
├────────┼─────────────┤
│ 1      │ 42.9        │
│ 2      │             │
│ Friday │ Hot 🥵      │
└────────┴─────────────┘
"""

textile_table = """\
|_.  Day    |_. Temperature |
|<. 1       |<. 42.9        |
|<. 2       |<.             |
|<. %{color: blue}Friday%  |<. %{color: red; font-weight: bold}Hot 🥵%      |
"""

toml_table = """\
[[record]]
Day = 1
Temperature = 42.9

[[record]]
Day = 2

[[record]]
Day = "Friday"
Temperature = "Hot 🥵"
"""

tsv_table = "Day   \tTemperature\n1     \t42.9\n2\nFriday\tHot 🥵\n"

unsafehtml_table = """\
<table>
<thead>
<tr><th>Day   </th><th>Temperature</th></tr>
</thead>
<tbody>
<tr><td>1     </td><td>42.9       </td></tr>
<tr><td>2     </td><td>           </td></tr>
<tr><td><span style="color: blue">Friday</span></td>\
<td><span style="color: red; font-weight: bold">Hot 🥵</span>     </td></tr>
</tbody>
</table>
"""

vertical_table = (
    "***************************[ 1. row ]***************************\n"
    "Day         | 1\n"
    "Temperature | 42.9\n"
    "***************************[ 2. row ]***************************\n"
    "Day         | 2\n"
    "Temperature | \n"
    "***************************[ 3. row ]***************************\n"
    "Day         | Friday\n"
    "Temperature | Hot 🥵\n"
)

xml_table = """\
<records>
\t<record>
\t\t<Day>1</Day>
\t\t<Temperature>42.9</Temperature>
\t</record>
\t<record>
\t\t<Day>2</Day>
\t</record>
\t<record>
\t\t<Day>Friday</Day>
\t\t<Temperature>Hot 🥵</Temperature>
\t</record>
</records>
"""

yaml_table = """\
- Day: 1
  Temperature: 42.9
- Day: 2
  Temperature: null
- Day: Friday
  Temperature: Hot 🥵
"""

youtrack_table = """\
||  Day     ||  Temperature  ||
|  1       |  42.9         |
|  2       |               |
|  Friday  |  Hot 🥵       |
"""

expected_renderings = {
    TableFormat.ALIGNED: aligned_table,
    TableFormat.ASCIIDOC: asciidoc_table,
    TableFormat.COLON_GRID: colon_grid_table,
    TableFormat.CSV: csv_table,
    TableFormat.CSV_EXCEL: csv_excel_table,
    TableFormat.CSV_EXCEL_TAB: csv_excel_tab_table,
    TableFormat.CSV_UNIX: csv_unix_table,
    TableFormat.DOUBLE_GRID: double_grid_table,
    TableFormat.DOUBLE_OUTLINE: double_outline_table,
    TableFormat.FANCY_GRID: fancy_grid_table,
    TableFormat.FANCY_OUTLINE: fancy_outline_table,
    TableFormat.GITHUB: github_table,
    TableFormat.GRID: grid_table,
    TableFormat.HEAVY_GRID: heavy_grid_table,
    TableFormat.HEAVY_OUTLINE: heavy_outline_table,
    TableFormat.HJSON: hjson_table,
    TableFormat.HTML: html_table,
    TableFormat.JIRA: jira_table,
    TableFormat.JSON: json_table,
    TableFormat.JSON5: json5_table,
    TableFormat.JSONC: jsonc_table,
    TableFormat.LATEX: latex_table,
    TableFormat.LATEX_BOOKTABS: latex_booktabs_table,
    TableFormat.LATEX_LONGTABLE: latex_longtable_table,
    TableFormat.LATEX_RAW: latex_raw_table,
    TableFormat.MEDIAWIKI: mediawiki_table,
    TableFormat.MIXED_GRID: mixed_grid_table,
    TableFormat.MIXED_OUTLINE: mixed_outline_table,
    TableFormat.MOINMOIN: moinmoin_table,
    TableFormat.ORGTBL: orgtbl_table,
    TableFormat.OUTLINE: outline_table,
    TableFormat.PIPE: pipe_table,
    TableFormat.PLAIN: plain_table,
    TableFormat.PRESTO: presto_table,
    TableFormat.PRETTY: pretty_table,
    TableFormat.PSQL: psql_table,
    TableFormat.ROUNDED_GRID: rounded_grid_table,
    TableFormat.ROUNDED_OUTLINE: rounded_outline_table,
    TableFormat.RST: rst_table,
    TableFormat.SIMPLE: simple_table,
    TableFormat.SIMPLE_GRID: simple_grid_table,
    TableFormat.SIMPLE_OUTLINE: simple_outline_table,
    TableFormat.TEXTILE: textile_table,
    TableFormat.TOML: toml_table,
    TableFormat.TSV: tsv_table,
    TableFormat.UNSAFEHTML: unsafehtml_table,
    TableFormat.VERTICAL: vertical_table,
    TableFormat.XML: xml_table,
    TableFormat.YAML: yaml_table,
    TableFormat.YOUTRACK: youtrack_table,
}


def test_all_table_formats_have_test_rendering():
    """Check all table formats have a rendering test fixture defined."""
    # Nothing missing or extra.
    assert len(TableFormat) == len(expected_renderings.keys())
    # Same order.
    assert list(TableFormat) == list(expected_renderings.keys())
    # Same content.
    assert set(TableFormat) == set(expected_renderings.keys())


@pytest.mark.parametrize("cmd_decorator", command_decorators(no_groups=True))
@pytest.mark.parametrize(
    "option_decorator", (table_format_option, table_format_option())
)
@pytest.mark.parametrize(
    ("format_name", "expected"),
    [pytest.param(k, v, id=str(k)) for k, v in expected_renderings.items()],
)
def test_all_table_rendering(
    invoke, cmd_decorator, option_decorator, format_name, expected
):
    @cmd_decorator
    @option_decorator
    @pass_context
    def table_cli(ctx):
        format_id = ctx.meta["click_extra.table_format"]
        echo(f"Table format: {format_id}")

        headers = ("Day", "Temperature")
        data = (
            (1, 42.9),
            (2, None),
            (style("Friday", fg=Color.blue), style("Hot 🥵", fg=Color.red, bold=True)),
        )

        ctx.print_table(data, headers)

    result = invoke(table_cli, "--table-format", format_name, color=False)
    if not is_windows():
        expected = expected.replace("\r\n", "\n")
    assert result.stdout == f"Table format: {format_name}\n{expected}"
    assert not result.stderr
    assert result.exit_code == 0


@pytest.mark.parametrize(
    ("term_program", "expected"),
    [("Ghostty", 2), ("", 2), ("Apple_Terminal", 1)],
)
def test_emoji_presentation_width_follows_the_terminal(
    monkeypatch, term_program, expected
):
    """An emoji-presentation sequence measures as its terminal advances it."""
    monkeypatch.setenv("TERM_PROGRAM", term_program)
    assert _visible_width("⁉️") == expected
    # A character wide in its own right carries no selector and never varies.
    assert _visible_width("✅") == 2


def test_emoji_presentation_gains_the_column_it_paints_into(monkeypatch):
    """A terminal painting the glyph wider than it advances gets a column for it."""
    monkeypatch.setenv("TERM_PROGRAM", "Apple_Terminal")
    padded = render_table((("⁉️ ripe",),), ("state",), table_format=TableFormat.PLAIN)
    assert "⁉️  ripe" in padded
    # A terminal advancing the two columns it paints needs no compensation.
    monkeypatch.setenv("TERM_PROGRAM", "Ghostty")
    bare = render_table((("⁉️ ripe",),), ("state",), table_format=TableFormat.PLAIN)
    assert "⁉️ ripe" in bare


def test_emoji_presentation_padding_stays_out_of_markup(monkeypatch):
    """A markup rendering outlives this terminal, so its cells keep their text."""
    monkeypatch.setenv("TERM_PROGRAM", "Apple_Terminal")
    markup = render_table((("⁉️ ripe",),), ("state",), table_format=TableFormat.GITHUB)
    assert "⁉️ ripe" in markup


def test_markup_pads_emoji_presentation_by_unicode_width(monkeypatch):
    """A markup table pads an emoji-presentation sequence by the Unicode tables.

    Whatever terminal renders it: a Markdown table is read by a formatter and a
    browser that never see that terminal, and `mdformat` pads it with
    `wcswidth`.
    """
    rows = (("⁉️ ripe",), ("✅ ripe",))
    monkeypatch.setenv("TERM_PROGRAM", "Ghostty")
    reference = render_table(rows, ("state",), table_format=TableFormat.GITHUB)
    monkeypatch.setenv("TERM_PROGRAM", "Apple_Terminal")
    assert render_table(rows, ("state",), table_format=TableFormat.GITHUB) == reference
    assert len({wcswidth(line) for line in reference.splitlines()}) == 1


def test_print_table_pads_markup_by_unicode_width(monkeypatch, capsys):
    """`print_table` measures a markup table like `render_table` does.

    A narrow-emoji terminal must not leak into a Markdown table that a
    subcommand prints with `ctx.print_table`.
    """
    rows = (("⁉️ ripe",), ("✅ ripe",))
    monkeypatch.setenv("TERM_PROGRAM", "Apple_Terminal")
    reference = render_table(rows, ("state",), table_format=TableFormat.GITHUB)
    print_table(rows, ("state",), table_format=TableFormat.GITHUB)
    printed = capsys.readouterr().out
    assert printed == f"{reference}\n"
    assert len({wcswidth(line) for line in printed.splitlines()}) == 1


@pytest.mark.parametrize("term_program", sorted(list_term_programs()))
def test_table_rows_line_up_on_every_terminal_wcwidth_knows(monkeypatch, term_program):
    """Rows advance the same width on each terminal, not just the default one.

    Measured with `wcwidth`'s own per-terminal tables rather than with the
    measure the layout used, so a terminal whose correction Click Extra misses
    shows up as a ragged table instead of agreeing with itself.
    """
    monkeypatch.setenv("TERM_PROGRAM", term_program)
    table = render_table(
        (("papaya", "\u2049\ufe0f ripe"), ("cherry", "\u2705 ripe")),
        ("fruit", "state"),
        table_format=TableFormat.ROUNDED_OUTLINE,
    )
    widths = {
        cell_width(line, term_program=term_program) for line in table.splitlines()
    }
    assert len(widths) == 1


def test_table_rows_are_uniform_under_a_narrow_emoji_terminal(monkeypatch):
    """Every row of a rendered table advances the same width in that terminal.

    Measured with the terminal's own rule, which is the one deciding whether
    the table's vertical rules line up on screen.
    """
    monkeypatch.setenv("TERM_PROGRAM", "Apple_Terminal")
    table = render_table(
        (("papaya", "⁉️ ripe"), ("cherry", "✅ ripe")),
        ("fruit", "state"),
        table_format=TableFormat.ROUNDED_OUTLINE,
    )
    assert len({_visible_width(line) for line in table.splitlines()}) == 1


@pytest.mark.parametrize(
    "format_id",
    [
        pytest.param(f, id=str(f))
        for f in TableFormat
        if f.is_markup and not f.supports_styling
    ],
)
def test_markup_strips_ansi_by_default(invoke, format_id):
    """Markup formats without native styling strip ANSI codes by default."""

    @command
    @table_format_option
    @pass_context
    def table_cli(ctx):
        data = ((style("hello", fg=Color.red),),)
        ctx.print_table(data, headers=("greeting",))

    # color=True tells the CliRunner to preserve ANSI in captured output so we
    # can inspect what print_table actually wrote.
    result = invoke(table_cli, "--table-format", format_id, color=True)
    assert result.exit_code == 0
    assert result.stdout == strip_ansi(result.stdout)


@pytest.mark.parametrize(
    "format_id",
    [
        pytest.param(f, id=str(f))
        for f in TableFormat
        if f.is_markup and not f.supports_styling and f not in SERIALIZATION_FORMATS
    ],
)
def test_markup_preserves_ansi_with_color_flag(invoke, format_id):
    """``--color`` overrides ANSI stripping for non-styled markup formats."""

    @command
    @table_format_option
    @pass_context
    def table_cli(ctx):
        data = ((style("hello", fg=Color.red),),)
        ctx.print_table(data, headers=("greeting",))

    result = invoke(table_cli, "--color", "--table-format", format_id, color=True)
    assert result.exit_code == 0
    assert result.stdout != strip_ansi(result.stdout)


def test_color_flag_from_parent_group_preserves_ansi(invoke):
    """A ``--color`` forced on a parent group reaches the subcommand's table.

    Mirrors the layout of the ``click-extra`` demo CLI: the color and table
    options live on the group, while the table is printed from a subcommand
    whose context does not own those parameters.
    """

    @group
    def cli():
        pass

    @cli.command()
    @pass_context
    def sub(ctx):
        data = ((style("hello", fg=Color.red),),)
        assert ctx.parent is not None
        ctx.parent.print_table(data, headers=("greeting",))

    result = invoke(cli, "--color", "--table-format", "github", "sub", color=True)
    assert result.exit_code == 0
    assert result.stdout != strip_ansi(result.stdout)


STYLED_MARKUP_SAMPLES = {
    TableFormat.HTML: '<span style="color: red">hello</span>',
    TableFormat.JIRA: "{color:red}hello{color}",
    TableFormat.LATEX: "\\textcolor{red}{hello}",
    TableFormat.LATEX_BOOKTABS: "\\textcolor{red}{hello}",
    TableFormat.LATEX_LONGTABLE: "\\textcolor{red}{hello}",
    TableFormat.LATEX_RAW: "\\textcolor{red}{hello}",
    TableFormat.MEDIAWIKI: '<span style="color: red">hello</span>',
    TableFormat.TEXTILE: "%{color: red}hello%",
    TableFormat.UNSAFEHTML: '<span style="color: red">hello</span>',
}
"""Expected native styling of a red ``hello`` cell, per styled format."""


def test_styled_formats_all_have_samples():
    assert set(STYLED_MARKUP_SAMPLES) == set(STYLED_FORMATS)


@pytest.mark.parametrize("flags", ((), ("--color",)), ids=("default", "forced-color"))
@pytest.mark.parametrize(
    ("format_id", "styled_cell"),
    [pytest.param(k, v, id=str(k)) for k, v in STYLED_MARKUP_SAMPLES.items()],
)
def test_styled_formats_translate_ansi(invoke, format_id, styled_cell, flags):
    """Styled formats translate ANSI codes to native markup, by default and
    under a forced ``--color`` alike."""

    @command
    @table_format_option
    @pass_context
    def table_cli(ctx):
        data = ((style("hello", fg=Color.red),),)
        ctx.print_table(data, headers=("greeting",))

    result = invoke(table_cli, *flags, "--table-format", format_id, color=True)
    assert result.exit_code == 0
    assert styled_cell in result.stdout
    # Raw ANSI codes never leak into the translated markup.
    assert "\x1b" not in result.stdout


@pytest.mark.parametrize(
    "format_id",
    [pytest.param(f, id=str(f)) for f in STYLED_FORMATS],
)
def test_styled_formats_strip_ansi_with_no_color(invoke, format_id):
    """Disabling colors renders styled formats plain, with no translation."""

    @command
    @table_format_option
    @pass_context
    def table_cli(ctx):
        data = ((style("hello", fg=Color.red),),)
        ctx.print_table(data, headers=("greeting",))

    result = invoke(table_cli, "--no-color", "--table-format", format_id, color=True)
    assert result.exit_code == 0
    assert "hello" in result.stdout
    assert "\x1b" not in result.stdout
    for marker in ("<span", "{color:", "\\textcolor", "%{"):
        assert marker not in result.stdout


@pytest.mark.parametrize(
    ("table_format", "data"),
    (
        pytest.param(TableFormat.JSON, {"a": {"b": [1, 2, 3]}}, id="json"),
        pytest.param(TableFormat.JSON5, {"key": "value"}, id="json5"),
        pytest.param(TableFormat.JSONC, [1, 2, 3], id="jsonc"),
    ),
)
def test_serialize_json_compatible(table_format, data):
    result = serialize_data(data, table_format)
    assert json.loads(result) == data


@pytest.mark.parametrize(
    ("table_format", "data", "loader"),
    (
        pytest.param(
            TableFormat.HJSON,
            {"name": "test", "count": 42},
            hjson.loads,
            id="hjson",
        ),
        pytest.param(
            TableFormat.TOML,
            {"section": {"key": "value"}},
            tomllib.loads,
            id="toml",
        ),
        pytest.param(
            TableFormat.YAML,
            {"managers": {"brew": {"version": "4.0"}}},
            yaml.safe_load,
            id="yaml",
        ),
    ),
)
def test_serialize_roundtrip(table_format, data, loader):
    result = serialize_data(data, table_format)
    assert loader(result) == data


def test_serialize_toml_list_wrapping():
    """Top-level lists are wrapped under a ``record`` key for TOML."""
    data = [{"id": "a"}, {"id": "b"}]
    result = serialize_data(data, TableFormat.TOML)
    parsed = tomllib.loads(result)
    assert parsed == {"record": data}


@pytest.mark.parametrize(
    "table_format",
    (
        pytest.param(TableFormat.TOML, id="toml"),
        pytest.param(TableFormat.XML, id="xml"),
    ),
)
def test_serialize_strips_none(table_format):
    """TOML and XML have no null type. ``None`` values are omitted."""
    data = {"present": "yes", "absent": None}
    result = serialize_data(data, table_format)
    assert "absent" not in result


def test_serialize_xml():
    data = {"item": {"name": "test"}}
    result = serialize_data(data, TableFormat.XML)
    parsed = parse_xml(f"<root>{result}</root>")
    assert parsed["root"]["records"]["item"]["name"] == "test"


def test_serialize_xml_list_wrapping():
    """Top-level lists are wrapped under a ``record`` key for XML."""
    data = [{"id": "a"}, {"id": "b"}]
    result = serialize_data(data, TableFormat.XML)
    parsed = parse_xml(f"<root>{result}</root>")
    records = parsed["root"]["records"]["record"]
    assert len(records) == 2
    assert records[0]["id"] == "a"


def test_serialize_xml_custom_root_element():
    data = {"key": "value"}
    result = serialize_data(data, TableFormat.XML, root_element="mpm")
    assert "<mpm>" in result


def test_serialize_xml_respells_invalid_names():
    """Keys XML does not accept as element names still give a well-formed document."""
    data = {"apple pie": "1", "0": "pear"}
    result = serialize_data(data, TableFormat.XML)
    assert parse_xml(result) == {"records": {"apple_pie": "1", "_0": "pear"}}


def test_serialize_default_callback():
    """Custom types are converted via the ``default`` callback."""
    data = {"path": PurePosixPath("/usr/bin"), "name": "test"}
    result = serialize_data(
        data,
        TableFormat.JSON,
        default=lambda obj: str(obj) if isinstance(obj, PurePosixPath) else obj,
    )
    parsed = json.loads(result)
    assert parsed == {"path": "/usr/bin", "name": "test"}


def test_serialize_unsupported_format_raises():
    with pytest.raises(ValueError, match="Unsupported"):
        serialize_data({"a": 1}, TableFormat.PLAIN)


@pytest.mark.parametrize(
    ("data", "expected"),
    (
        pytest.param({"a": 1, "b": None}, {"a": 1}, id="flat-dict"),
        pytest.param(
            {"a": {"b": None, "c": 2}, "d": [{"e": None, "f": 3}]},
            {"a": {"c": 2}, "d": [{"f": 3}]},
            id="nested",
        ),
        pytest.param("hello", "hello", id="passthrough-string"),
        pytest.param(42, 42, id="passthrough-int"),
    ),
)
def test_strip_none(data, expected):
    assert _strip_none(data) == expected


def test_apply_default_native_types_unchanged():
    data = {"s": "a", "i": 1, "f": 1.5, "b": True, "n": None}
    assert _apply_default(data, lambda x: x) == data


@pytest.mark.parametrize(
    ("data", "expected"),
    (
        pytest.param({"p": PurePosixPath("/tmp")}, {"p": "/tmp"}, id="dict"),
        pytest.param(
            [PurePosixPath("/a"), [PurePosixPath("/b")]],
            ["/a", ["/b"]],
            id="nested-lists",
        ),
    ),
)
def test_apply_default_custom_type_converted(data, expected):
    result = _apply_default(data, str)
    assert result == expected


@pytest.mark.parametrize(
    ("func", "args", "kwargs", "message"),
    (
        pytest.param(
            print_data,
            ({"a": 1}, TableFormat.YAML),
            {},
            "yaml output requires an optional dependency. "
            "Install it with: uv pip install 'click-extra[yaml]'",
            id="print-data-default-package",
        ),
        pytest.param(
            print_data,
            ({"a": 1}, TableFormat.YAML),
            {"package": "my-project"},
            "yaml output requires an optional dependency. "
            "Install it with: uv pip install 'my-project[yaml]'",
            id="print-data-custom-package",
        ),
        pytest.param(
            print_table,
            ([["a"]], ["col"], TableFormat.YAML),
            {},
            "yaml output requires an optional dependency. "
            "Install it with: uv pip install 'click-extra[yaml]'",
            id="print-table",
        ),
    ),
)
def test_missing_dependency_clean_error(monkeypatch, func, args, kwargs, message):
    """Missing optional dependency produces a clean error, no traceback."""
    monkeypatch.setitem(__import__("sys").modules, "yaml", None)
    with pytest.raises(MissingExtraError) as excinfo:
        func(*args, **kwargs)
    assert excinfo.value.message == message
    # Click prints it after `Error:` and exits with the status a failed run gets.
    assert excinfo.value.exit_code == 1


def test_missing_dependency_error_keeps_its_cause(monkeypatch):
    """The import error stays on the exception as its cause.

    A module that is present but broken raises the same {exc}`ImportError` as a
    missing extra. The cause tells the two apart for a caller that catches the
    error, since Click prints the message alone.
    """
    monkeypatch.setitem(__import__("sys").modules, "yaml", None)
    with pytest.raises(MissingExtraError) as excinfo:
        print_data({"a": 1}, TableFormat.YAML)
    assert isinstance(excinfo.value.__cause__, ImportError)


@pytest.mark.parametrize(
    ("data", "headers", "sort_key", "expected_fruits"),
    (
        pytest.param(
            [["banana", "3"], ["apple", "1"], ["cherry", "2"]],
            ["Fruit", "Count"],
            lambda row: row[0],
            ["apple", "banana", "cherry"],
            id="with-sort-key",
        ),
        pytest.param(
            [["banana"], ["apple"]],
            ["Fruit"],
            None,
            ["banana", "apple"],
            id="preserves-original-order",
        ),
    ),
)
def test_render_table_sort(data, headers, sort_key, expected_fruits):
    result = render_table(
        data,
        headers=headers,
        table_format=TableFormat.JSON,
        sort_key=sort_key,
    )
    parsed = json.loads(result)
    assert [r["Fruit"] for r in parsed] == expected_fruits


@pytest.mark.parametrize(
    ("headers", "data", "expected"),
    (
        pytest.param(
            ["Name", "Name"],
            [["Alice", "Bob"]],
            [{"Name": "Bob"}],
            id="duplicate-header-names-last-wins",
        ),
        pytest.param(
            ["", "Value"],
            [["key", "val"]],
            [{"": "key", "Value": "val"}],
            id="empty-header-name",
        ),
        pytest.param(
            ["\x1b[31mRed\x1b[0m", "Plain"],
            [["\x1b[32mgreen\x1b[0m", "text"]],
            [{"\x1b[31mRed\x1b[0m": "\x1b[32mgreen\x1b[0m", "Plain": "text"}],
            id="ansi-in-headers-and-cells",
        ),
        pytest.param(
            ["🎯 Target", "📊 Score"],
            [["alpha", "100"]],
            [{"🎯 Target": "alpha", "📊 Score": "100"}],
            id="emoji-in-headers",
        ),
    ),
)
def test_render_table_header_edge_cases(headers, data, expected):
    """Edge cases for header handling in structured format rendering."""
    result = render_table(data, headers=headers, table_format=TableFormat.JSON)
    assert json.loads(result) == expected


@pytest.mark.parametrize(
    ("headers", "expected"),
    (
        pytest.param(
            ("Fruit", "Origin", "Color"),
            {"Fruit": "apple", "Color": "red"},
            id="headers",
        ),
        pytest.param(None, {"_0": "apple", "_2": "red"}, id="no-headers"),
        pytest.param(
            ("2023", "2024", "2025"),
            {"_2023": "apple", "_2025": "red"},
            id="numeric-headers",
        ),
    ),
)
def test_render_table_xml_element_names(headers, expected):
    """An XML table parses back with one element per cell, whatever its headers.

    An element name cannot start with a digit, so a cell position or a numeric
    header gets a leading underscore and keeps its digits. A `None` cell is left
    out without shifting the position of the cells after it.
    """
    result = render_table(
        [["apple", None, "red"]], headers=headers, table_format=TableFormat.XML
    )
    assert parse_xml(result) == {"records": {"record": expected}}


WRAP_HEADERS = ("City", "Notes")
WRAP_LONG_CELL = "A very long note about the weather that will certainly need wrapping."
WRAP_DATA = (("Paris", WRAP_LONG_CELL), ("Oslo", "Short."))


@pytest.mark.once
def test_wrappable_formats_definition():
    """Wrapping is claimed by text layouts only, never by a data interchange."""
    assert WRAPPABLE_FORMATS <= set(TableFormat)

    # A line break inside a field would change the record, not its presentation.
    assert not WRAPPABLE_FORMATS & SERIALIZATION_FORMATS
    assert not {f for f in WRAPPABLE_FORMATS if f.value.startswith("csv")}
    assert TableFormat.TSV not in WRAPPABLE_FORMATS

    # The registry and the property agree.
    for table_format in TableFormat:
        assert table_format.is_wrappable == (table_format in WRAPPABLE_FORMATS)


@pytest.mark.parametrize("format_id", [pytest.param(f, id=str(f)) for f in TableFormat])
def test_max_column_widths_never_breaks_a_format(format_id):
    """Every format accepts a width: it either wraps on it or drops it.

    Locks the invariant across the whole enum, so a format added later cannot
    silently raise or corrupt its output when handed a width.
    """
    output = render_table(
        WRAP_DATA, WRAP_HEADERS, table_format=format_id, max_column_widths=[None, 30]
    )
    # A wrapped cell no longer carries its text on a single line.
    wrapped = WRAP_LONG_CELL not in output
    assert wrapped == format_id.is_wrappable


@pytest.mark.parametrize(
    "format_id",
    [
        pytest.param(f, id=str(f))
        for f in (*SERIALIZATION_FORMATS, TableFormat.CSV, TableFormat.TSV)
    ],
)
def test_max_column_widths_keeps_data_formats_intact(format_id):
    """A width never leaks a line break into a serialized cell."""
    output = render_table(
        WRAP_DATA, WRAP_HEADERS, table_format=format_id, max_column_widths=[None, 20]
    )
    assert WRAP_LONG_CELL in output


def test_max_column_widths_scalar_applies_to_every_column():
    """A single value stands in for a per-column list."""
    output = render_table(WRAP_DATA, WRAP_HEADERS, max_column_widths=4)
    assert "Pari" in output
    assert "Paris" not in output


def test_max_column_widths_shorter_than_the_table():
    """A list shorter than the table leaves the trailing columns unlimited."""
    output = render_table(WRAP_DATA, WRAP_HEADERS, max_column_widths=[4])
    assert "Pari" in output
    assert WRAP_LONG_CELL in output


def test_column_spec_max_width_is_the_default_source():
    """A width declared on a ColumnSpec applies without any argument."""
    headers = (
        ColumnSpec(id="city", label="City"),
        ColumnSpec(id="notes", label="Notes", max_width=30),
    )
    output = render_table(WRAP_DATA, headers)
    assert WRAP_LONG_CELL not in output
    assert "need wrapping." in output


def test_max_column_widths_overrides_column_spec():
    """An explicit argument wins over the ColumnSpec declaration."""
    headers = (
        ColumnSpec(id="city", label="City"),
        ColumnSpec(id="notes", label="Notes", max_width=30),
    )
    output = render_table(WRAP_DATA, headers, max_column_widths=[None, None])
    assert WRAP_LONG_CELL in output


def test_column_spec_max_width_follows_a_projection():
    """A ColumnSpec width stays on its column when others are dropped."""
    columns = (
        ColumnSpec(id="city", label="City"),
        ColumnSpec(id="country", label="Country"),
        ColumnSpec(id="notes", label="Notes", max_width=30),
    )
    data = (("Paris", "France", WRAP_LONG_CELL),)

    # Dropping the middle column shifts `notes` from index 2 to index 1. A
    # positional list would now cap `city` instead.
    projected = select_columns(columns, ("city", "notes"))
    output = render_table((("Paris", WRAP_LONG_CELL),), projected)
    assert "Paris" in output
    assert WRAP_LONG_CELL not in output

    # Same table, unprojected, for contrast.
    assert WRAP_LONG_CELL not in render_table(data, columns)


def test_auto_width_fits_the_terminal(monkeypatch):
    """An `auto` column absorbs the width left by the others."""
    monkeypatch.setenv("COLUMNS", "50")
    output = render_table(WRAP_DATA, WRAP_HEADERS, max_column_widths=[None, "auto"])
    assert max(len(line) for line in output.splitlines()) <= 50
    assert WRAP_LONG_CELL not in output


def test_auto_width_shares_the_remainder(monkeypatch):
    """A narrow `auto` column leaves the rest of its share to a wide one."""
    monkeypatch.setenv("COLUMNS", "60")
    output = render_table(WRAP_DATA, WRAP_HEADERS, max_column_widths="auto")
    assert max(len(line) for line in output.splitlines()) <= 60
    # An even split would wrap the note after "about the", at 26 columns.
    assert "A very long note about the weather that will" in output


def test_auto_width_spans_a_wide_terminal(monkeypatch):
    """`auto` fills a terminal wider than the 80 columns of a help screen."""
    monkeypatch.setenv("COLUMNS", "200")
    long_note = f"{WRAP_LONG_CELL} {WRAP_LONG_CELL}"
    with Context(Command("weather")):
        output = render_table(
            (("Paris", long_note),), WRAP_HEADERS, max_column_widths=[None, "auto"]
        )
    assert max(len(line) for line in output.splitlines()) > 80
    assert long_note in output


def test_auto_width_floors_at_min_column_width(monkeypatch):
    """A terminal too narrow to fit the table still renders a usable column."""
    monkeypatch.setenv("COLUMNS", "1")
    output = render_table(WRAP_DATA, WRAP_HEADERS, max_column_widths=[None, "auto"])
    # Wrapped on MIN_COLUMN_WIDTH rather than collapsed to nothing.
    assert "weather" in output
    assert WRAP_LONG_CELL not in output


def test_auto_width_honors_context_width(invoke):
    """`auto` reads the `terminal_width` context setting over the terminal."""

    @command(context_settings={"terminal_width": 40})
    @pass_context
    def weather(ctx):
        ctx.print_table(WRAP_DATA, WRAP_HEADERS, max_column_widths=[None, "auto"])

    result = invoke(weather, color=False)
    assert result.exit_code == 0
    assert not result.stderr
    assert max(len(line) for line in result.stdout.splitlines()) <= 40


def test_vertical_wrapping_keeps_the_label_gutter():
    """Continuation lines of a wrapped cell align under the first one."""
    output = render_table(
        WRAP_DATA,
        WRAP_HEADERS,
        table_format=TableFormat.VERTICAL,
        max_column_widths=[None, 30],
    )
    assert output.splitlines()[1:4] == [
        "City  | Paris",
        "Notes | A very long note about the",
        "      | weather that will certainly",
    ]


@pytest.mark.parametrize(
    "headers",
    (
        pytest.param(
            (Style(bold=True)("City"), Style(bold=True)("Notes")), id="styled"
        ),
        pytest.param((Style(bold=True)("City"), "Notes"), id="partly-styled"),
        pytest.param(("都市", "Notes"), id="double-width"),
        pytest.param((None, "Notes"), id="missing"),
    ),
)
def test_vertical_labels_align_on_their_visible_width(headers):
    """Labels are padded to the columns they occupy, not to their length.

    Escape codes take no column and a double-width character takes two, so the
    separators and the continuation lines of a wrapped cell stay in one column.
    """
    output = strip_ansi(
        render_table(
            WRAP_DATA,
            headers,
            table_format=TableFormat.VERTICAL,
            max_column_widths=[None, 30],
        )
    )
    lines = [line for line in output.splitlines() if " | " in line]
    assert len(lines) > len(WRAP_DATA) * len(headers)
    assert len({cell_width(line.split(" | ", 1)[0]) for line in lines}) == 1


@pytest.mark.parametrize(
    ("header_defs", "rows", "sort_columns", "cell_key", "expected_first_col"),
    (
        pytest.param(
            [("Name", "name"), ("Age", "age"), ("City", None)],
            [["Bob", "30", "NYC"], ["Alice", "25", "LA"], ["Charlie", "25", "SF"]],
            ("age",),
            None,
            ["Alice", "Charlie", "Bob"],
            id="primary-sort",
        ),
        pytest.param(
            [("Name", "name"), ("Age", "age")],
            [["Bob", "25"], ["Alice", "30"]],
            None,
            None,
            ["Alice", "Bob"],
            id="default-order",
        ),
        pytest.param(
            [("Name", "name"), ("Count", "count")],
            [["a", "10"], ["b", "2"], ["c", "1"]],
            ("count",),
            lambda v: (0, int(v)) if v and v.isdigit() else (1, v or ""),
            ["c", "b", "a"],
            id="custom-cell-key",
        ),
        pytest.param(
            [("First", "name"), ("Last", "name")],
            [["Bob", "Smith"], ["Alice", "Jones"]],
            ("name",),
            None,
            ["Alice", "Bob"],
            id="duplicate-keys-last-index-wins",
        ),
        pytest.param(
            [("Name", ""), ("Age", "age")],
            [["Bob", "25"], ["Alice", "30"]],
            ("",),
            None,
            ["Alice", "Bob"],
            id="empty-key-falls-back-to-default",
        ),
        pytest.param(
            [("Name", "name")],
            [["\x1b[31mBob\x1b[0m"], ["\x1b[32mAlice\x1b[0m"]],
            ("name",),
            None,
            ["\x1b[32mAlice\x1b[0m", "\x1b[31mBob\x1b[0m"],
            id="ansi-stripped-for-sort",
        ),
        pytest.param(
            [("Fruit", "fruit")],
            [["🍒 cherry"], ["🍌 banana"], ["🍎 apple"]],
            ("fruit",),
            None,
            ["🍌 banana", "🍎 apple", "🍒 cherry"],
            id="emoji-in-cells",
        ),
        pytest.param(
            [("City", "city"), ("Name", "name"), ("Age", "age")],
            [
                ["NYC", "Alice", "30"],
                ["LA", "Bob", "25"],
                ["SF", "Alice", "25"],
            ],
            ("name", "age"),
            None,
            ["SF", "NYC", "LA"],
            id="multi-column-priority",
        ),
    ),
)
def test_column_sort_key(header_defs, rows, sort_columns, cell_key, expected_first_col):
    key = _column_sort_key(header_defs, sort_columns, cell_key)
    result = sorted(rows, key=key)
    assert [r[0] for r in result] == expected_first_col


@pytest.mark.parametrize(
    ("header_defs", "expected_choices", "expected_default"),
    (
        pytest.param(
            (
                ColumnSpec("name", "Name"),
                ColumnSpec("age", "Age"),
                ColumnSpec("notes", "Notes", sortable=False),
            ),
            ["name", "age"],
            ("name",),
            id="unsortable-excluded",
        ),
        pytest.param(
            (ColumnSpec("id", "ID"), ColumnSpec("label", "Label")),
            ["id", "label"],
            ("id",),
            id="first-sortable-as-default",
        ),
        pytest.param(
            (
                ColumnSpec("name", "First"),
                ColumnSpec("name", "Last"),
                ColumnSpec("age", "Age"),
            ),
            ["name", "name", "age"],
            ("name",),
            id="duplicate-keys",
        ),
        pytest.param(
            (ColumnSpec("", "Notes"), ColumnSpec("name", "Name")),
            ["name"],
            ("name",),
            id="empty-key-excluded",
        ),
    ),
)
def test_sort_by_option_choices_and_default(
    header_defs, expected_choices, expected_default
):
    """SortByOption choices and default are derived from column definitions."""
    opt = SortByOption(*header_defs)
    assert list(opt.type.choices) == expected_choices  # ty: ignore[missing-attribute]
    assert opt.default == expected_default


def test_sort_by_option_wires_context(invoke):
    """SortByOption publishes the sort key that ctx.print_table applies."""
    sort_opt = SortByOption(ColumnSpec("fruit", "Fruit"), ColumnSpec("count", "Count"))

    @command(params=[sort_opt])
    @table_format_option
    @pass_context
    def cli(ctx):
        headers = ("Fruit", "Count")
        data = [["banana", "3"], ["apple", "1"], ["cherry", "2"]]
        ctx.print_table(data, headers)

    result = invoke(cli, "--table-format", "json", "--sort-by", "fruit", color=False)
    assert result.exit_code == 0
    parsed = json.loads(result.stdout)
    assert [r["Fruit"] for r in parsed] == ["apple", "banana", "cherry"]


def test_print_table_from_subcommand_context(invoke):
    """A group-level --table-format reaches ctx.print_table in subcommands.

    ``ctx.meta`` is shared along the context chain, so the ``print_table``
    context method works from a subcommand without reaching for the root
    context.
    """

    @group
    @table_format_option
    def cli():
        pass

    @cli.command()
    @pass_context
    def sub(ctx):
        ctx.print_table([["a", "1"]], ("Letter", "Number"))

    result = invoke(cli, "--table-format", "json", "sub", color=False)
    assert result.exit_code == 0
    assert json.loads(result.stdout) == [{"Letter": "a", "Number": "1"}]


def test_print_table_without_table_option(invoke):
    """ctx.print_table works with no --table-format in the chain.

    Falls back to the default rendering format, like the module-level
    :func:`~click_extra.table.print_table` invoked without an explicit format.
    """

    @command
    @pass_context
    def cli(ctx):
        ctx.print_table([["a", "1"]], ("Letter", "Number"))

    result = invoke(cli, color=False)
    assert result.exit_code == 0
    assert "Letter" in result.stdout
    assert "a" in result.stdout


def test_render_table_context_method_honors_sort_by(invoke):
    """ctx.render_table applies the --sort-by selection, like ctx.print_table."""
    sort_opt = SortByOption(ColumnSpec("fruit", "Fruit"), ColumnSpec("count", "Count"))

    @command(params=[sort_opt])
    @table_format_option
    @pass_context
    def cli(ctx):
        rendered = ctx.render_table(
            [["banana", "3"], ["apple", "1"]], ("Fruit", "Count")
        )
        echo(rendered)

    result = invoke(cli, "--table-format", "json", "--sort-by", "fruit", color=False)
    assert result.exit_code == 0
    parsed = json.loads(result.stdout)
    assert [r["Fruit"] for r in parsed] == ["apple", "banana"]


def test_sort_by_option_multi_column(invoke):
    """Multiple --sort-by options define sort priority."""
    sort_opt = SortByOption(
        ColumnSpec("city", "City"),
        ColumnSpec("name", "Name"),
        ColumnSpec("age", "Age"),
    )

    @command(params=[sort_opt])
    @table_format_option
    @pass_context
    def cli(ctx):
        headers = ("City", "Name", "Age")
        data = [
            ["NYC", "Alice", "30"],
            ["LA", "Bob", "25"],
            ["SF", "Alice", "25"],
        ]
        ctx.print_table(data, headers)

    result = invoke(
        cli,
        "--table-format",
        "json",
        "--sort-by",
        "name",
        "--sort-by",
        "age",
        color=False,
    )
    assert result.exit_code == 0
    parsed = json.loads(result.stdout)
    assert [r["City"] for r in parsed] == ["SF", "NYC", "LA"]


def test_sort_by_option_decorator(invoke):
    """The sort_by_option decorator wires sorting like a direct SortByOption."""

    @command
    @sort_by_option(ColumnSpec("fruit", "Fruit"), ColumnSpec("count", "Count"))
    @pass_context
    def cli(ctx):
        headers = ("Fruit", "Count")
        data = [["banana", "3"], ["apple", "1"], ["cherry", "2"]]
        ctx.print_table(data, headers)

    sort_opts = [p for p in cli.params if isinstance(p, SortByOption)]
    assert len(sort_opts) == 1
    assert sort_opts[0].opts == ["--sort-by"]

    result = invoke(cli, "--table-format", "json", "--sort-by", "fruit", color=False)
    assert result.exit_code == 0
    parsed = json.loads(result.stdout)
    assert [r["Fruit"] for r in parsed] == ["apple", "banana", "cherry"]


def test_sort_by_option_decorator_in_option_group(invoke):
    """The sort_by_option decorator composes with @option_group."""

    @command
    @option_group(
        "Sorting",
        sort_by_option(ColumnSpec("fruit", "Fruit"), ColumnSpec("count", "Count")),
        option("--reverse", is_flag=True),
    )
    @pass_context
    def cli(ctx, reverse):
        echo("ok")

    sort_opt = next(p for p in cli.params if isinstance(p, SortByOption))
    group = sort_opt.group
    assert group is not None
    assert group.title == "Sorting"

    result = invoke(cli, "--help", color=False)
    assert result.exit_code == 0
    assert "Sorting" in result.stdout
    assert "--sort-by" in result.stdout


def test_sort_by_option_columns_registry(invoke):
    """A ColumnSpec registry passed via columns= drives choices and ordering."""
    cols = (ColumnSpec("fruit", "Fruit"), ColumnSpec("count", "Count"))
    sort_opt = SortByOption(columns=cols)
    assert list(
        sort_opt.type.choices  # ty: ignore[missing-attribute]
    ) == ["fruit", "count"]
    assert sort_opt.header_defs == (("Fruit", "fruit"), ("Count", "count"))

    @command(params=[sort_opt])
    @table_format_option
    @pass_context
    def cli(ctx):
        ctx.print_table([["banana", "3"], ["apple", "1"]], ("Fruit", "Count"))

    result = invoke(cli, "--table-format", "json", "--sort-by", "fruit", color=False)
    assert result.exit_code == 0
    assert [r["Fruit"] for r in json.loads(result.stdout)] == ["apple", "banana"]


def test_sort_by_option_accepts_column_spec_varargs():
    """ColumnSpec instances also work positionally, normalized to (label, id)."""
    cols = (ColumnSpec("fruit", "Fruit"), ColumnSpec("count", "Count"))
    assert SortByOption(*cols).header_defs == (("Fruit", "fruit"), ("Count", "count"))


def test_sort_by_option_rejects_positional_and_columns():
    """Column definitions cannot be passed both positionally and via columns=."""
    with pytest.raises(TypeError, match="positionally or via columns="):
        SortByOption(
            ColumnSpec("fruit", "Fruit"), columns=[ColumnSpec("fruit", "Fruit")]
        )


def test_columns_type_matches_ids_exactly():
    """Column IDs are identifiers: a comma list, matched with their case."""
    columns_type = ColumnsType(choices=("city", "country"))
    assert columns_type.convert("country,city", None, None) == ("country", "city")
    with pytest.raises(BadParameter, match=r"Unknown value\(s\): 'City'"):
        columns_type.convert("City", None, None)


def test_sort_by_and_columns_share_registry():
    """The same ColumnSpec registry configures both --columns and --sort-by."""
    cols = (ColumnSpec("fruit", "Fruit"), ColumnSpec("count", "Count"))

    @command
    @columns_option(columns=cols)
    @sort_by_option(columns=cols)
    @pass_context
    def cli(ctx):
        ctx.print_table([["banana", "3"]], [c.label for c in cols])

    sort_opt = next(p for p in cli.params if isinstance(p, SortByOption))
    cols_opt = next(p for p in cli.params if isinstance(p, ColumnsOption))
    assert list(sort_opt.type.choices) == ["fruit", "count"]
    assert [c.id for c in cols_opt.columns] == list(sort_opt.type.choices)


@pytest.mark.parametrize(
    ("header_defs", "sort_columns", "rows", "expected_first_col"),
    (
        pytest.param(
            [ColumnSpec("name", "Name"), ColumnSpec("age", "Age")],
            ("age", "name", "age"),
            [["Bob", "30"], ["Alice", "25"], ["Charlie", "25"]],
            ["Alice", "Charlie", "Bob"],
            id="duplicate-requests-deduplicated",
        ),
        pytest.param(
            [ColumnSpec("name", "Name"), "age"],
            ("name",),
            [["Bob", "30"], ["Alice", "25"]],
            ["Alice", "Bob"],
            id="column-spec-and-bare-id-defs",
        ),
        pytest.param(
            [ColumnSpec("name", "Name"), ColumnSpec("notes", "Notes", sortable=False)],
            ("version", "name"),
            [["Bob", "x"], ["Alice", "y"]],
            ["Alice", "Bob"],
            id="fields-not-carried-skipped",
        ),
    ),
)
def test_column_sort_key_field_mapping(
    header_defs, sort_columns, rows, expected_first_col
):
    """The public key builder maps requested fields onto the carried columns."""
    key = column_sort_key(header_defs, sort_columns)
    assert key is not None
    assert [r[0] for r in sorted(rows, key=key)] == expected_first_col


@pytest.mark.parametrize(
    "sort_columns",
    (
        pytest.param((), id="empty-selection"),
        pytest.param(None, id="no-selection"),
        pytest.param(("version", "manager_id"), id="fields-not-carried"),
    ),
)
def test_column_sort_key_none_when_not_carried(sort_columns):
    """No requested field carried by the table: rows must keep their order."""
    defs = [ColumnSpec("name", "Name"), ColumnSpec("notes", "Notes", sortable=False)]
    assert column_sort_key(defs, sort_columns) is None


def test_render_table_rich_headers_render_labels():
    """ColumnSpec and plain label header entries render their labels."""
    result = render_table(
        [["a", "1"]],
        [ColumnSpec("fruit", "Fruit"), "Count"],
        table_format=TableFormat.JSON,
    )
    assert json.loads(result) == [{"Fruit": "a", "Count": "1"}]


def test_unsortable_column_keeps_its_place():
    """`sortable=False` keeps a column in the layout, out of the sort choices."""
    notes = ColumnSpec("notes", "Notes", sortable=False)
    opt = SortByOption(ColumnSpec("fruit", "Fruit"), notes)
    assert opt.header_defs == (("Fruit", "fruit"), ("Notes", None))
    assert list(opt.type.choices) == ["fruit"]  # ty: ignore[missing-attribute]
    # A header selection naming the unsortable column matches nothing.
    assert column_sort_key([notes, ColumnSpec("fruit", "Fruit")], ("notes",)) is None


def test_sort_by_option_field_vocabulary():
    """Bare column IDs declare a table-less field vocabulary."""
    opt = SortByOption("fruit", "count")
    assert opt.field_vocabulary is True
    assert opt.header_defs == ((None, "fruit"), (None, "count"))
    assert list(opt.type.choices) == ["fruit", "count"]  # ty: ignore[missing-attribute]
    assert opt.default == ("fruit",)

    # An explicit empty default declares no default sort, unlike None which
    # derives the first sortable ID.
    assert SortByOption("fruit", "count", default=()).default == ()


def test_sort_by_option_labeled_defs_not_vocabulary():
    """Labeled definitions keep the declaration-time baked-sort behavior."""
    assert SortByOption(ColumnSpec("fruit", "Fruit")).field_vocabulary is False
    assert SortByOption(columns=(ColumnSpec("fruit", "Fruit"),)).field_vocabulary is (
        False
    )


def test_sort_by_option_rejects_mixed_defs():
    """Bare IDs and labeled definitions cannot be mixed."""
    with pytest.raises(
        TypeError, match="bare column IDs or labeled column definitions"
    ):
        SortByOption("fruit", ColumnSpec("count", "Count"))


def test_sort_by_group_heterogeneous_tables(invoke):
    """A group-level field vocabulary sorts each subcommand's table independently.

    Each table sorts by the selected fields it carries; a table carrying none
    of them keeps its original row order.
    """

    @group
    @sort_by_option("fruit", "price", default=())
    def cli():
        pass

    @cli.command()
    def fruits():
        print_table(
            [["banana", "3"], ["apple", "1"]],
            [ColumnSpec("fruit", "Fruit"), "Count"],
            table_format=TableFormat.JSON,
        )

    @cli.command()
    def cities():
        print_table(
            [["NYC", "8M"], ["LA", "4M"]],
            [ColumnSpec("city", "City"), "Population"],
            table_format=TableFormat.JSON,
        )

    # The fruits table carries the selected field: rows sort by it.
    result = invoke(cli, "--sort-by", "fruit", "fruits", color=False)
    assert result.exit_code == 0
    assert [r["Fruit"] for r in json.loads(result.stdout)] == ["apple", "banana"]

    # The cities table carries none of the vocabulary: original order kept.
    result = invoke(cli, "--sort-by", "fruit", "cities", color=False)
    assert result.exit_code == 0
    assert [r["City"] for r in json.loads(result.stdout)] == ["NYC", "LA"]

    # No selection at all: original order kept everywhere.
    result = invoke(cli, "fruits", color=False)
    assert result.exit_code == 0
    assert [r["Fruit"] for r in json.loads(result.stdout)] == ["banana", "apple"]


def test_print_table_explicit_sort_key_wins(invoke):
    """An explicit sort_key bypasses the context ``--sort-by`` resolution."""

    @command
    @sort_by_option("fruit")
    def cli():
        print_table(
            [["banana"], ["apple"], ["cherry"]],
            [ColumnSpec("fruit", "Fruit")],
            table_format=TableFormat.JSON,
            # Sort by reversed name: ananab < elppa < yrrehc.
            sort_key=lambda row: (row[0] or "")[::-1],
        )

    result = invoke(cli, "--sort-by", "fruit", color=False)
    assert result.exit_code == 0
    parsed = json.loads(result.stdout)
    assert [r["Fruit"] for r in parsed] == ["banana", "apple", "cherry"]
