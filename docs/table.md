# {octicon}`table` Table

Click Extra provides a way to render tables in the terminal.

```{tip}
The selected `--table-format` value and the `--sort-by` priority list are published on `ctx.meta` as `TABLE_FORMAT` and `SORT_BY`. See the [available keys](context.md#available-keys) table to read them from your own callbacks.
```

Here is how to use the standalone table rendering option decorator:

```{click:source}
:emphasize-lines: 5,14
import click
from click_extra import pass_context, table_format_option, style, Color

@click.command
@table_format_option
@pass_context
def table_command(ctx):
    headers = ("Day", "Temperature")
    data = (
        (1, 42.9),
        ("2", None),
        (style("Friday", fg=Color.blue), style("Hot 🥵", fg=Color.red, bold=True)),
    )
    ctx.print_table(data, headers)
```

The selected format feeds the ready-to-use `print_table()` method carried by the context object. The context's `meta` is shared along the command chain, so a `--table-format` declared on a group reaches `ctx.print_table` in every subcommand. On a plain `click` or `cloup` command (whose context lacks the click-extra methods), the option injects an equivalent bound `print_table` attribute instead.

The help screen names the value `FORMAT` rather than spelling out all fifty table formats, which would otherwise take over the screen:

```{click:run}
:emphasize-result-lines: 5
result = invoke(table_command, args=["--help"])
assert result.exit_code == 0
assert "--table-format FORMAT" in result.stdout
```

The formats are all listed in [the catalog below](#table-formats). A wrong one names them too, and so do `--help-format man`, `markdown` and `json`, which have room the help screen does not.

So you can use the `--table-format` option to change the table format:

```{click:run}
from textwrap import dedent

result = invoke(table_command, args=["--table-format", "fancy-outline"])
assert result.exit_code == 0
assert result.stdout == dedent("""\
    ╒════════╤═════════════╕
    │ Day    │ Temperature │
    ╞════════╪═════════════╡
    │ 1      │ 42.9        │
    │ 2      │             │
    │ \x1b[34mFriday\x1b[0m │ \x1b[31m\x1b[1mHot 🥵\x1b[0m      │
    ╘════════╧═════════════╛
    """)
```

```{click:run}
from textwrap import dedent

result = invoke(table_command, args=["--table-format", "asciidoc"])
assert result.exit_code == 0
assert result.stdout == (
    '[cols="<8,<13",options="header"]\n'
    '|====\n'
    '| Day    | Temperature \n'
    '| 1      | 42.9        \n'
    '| 2      |             \n'
    '| Friday | Hot 🥵      \n'
    '|====\n'
)
```

```{tip}
This example has been selected so you can see how `print_table()` handles:
- Mixed data types (integers, floats, `None`, strings)
- ANSI color codes (added with the `click_extra.style()` function)
- Unicode characters (like the emojis)
```

```{hint}
There's another method called `render_table()` carried by the context alongside `print_table()`.

It works the same way, but instead of printing the table to the console, it returns the rendered table as a string.
```

## Table formats

Table formats are aggregated from these sources:

- [`python-tabulate`](https://github.com/astanin/python-tabulate)
- [`cli-helpers`](https://github.com/dbcli/cli_helpers)
- Python's [`csv` module](https://docs.python.org/3/library/csv.html) from the standard library
- Python's [`json` module](https://docs.python.org/3/library/json.html) from the standard library
- [`hjson`](https://hjson.github.io) (requires the [`[hjson]` extra](install.md#extra-dependencies))
- [`tomlrt`](https://github.com/dimbleby/tomlrt) (requires the [`[toml]` extra](install.md#extra-dependencies))
- Python's [`xml`](https://docs.python.org/3/library/xml.html) package from the standard library
- [`PyYAML`](https://pyyaml.org) (requires the [`[yaml]` extra](install.md#extra-dependencies))

They're divided in 2 categories:

- Formats that produce **plain text** output (like ASCII tables, grid tables, etc.) and are often composed of Unicode box-drawing characters, to be displayed in a terminal.
- Formats that produce **markup language** output (like HTML, Markdown, LaTeX, etc.) and are expected to be rendered by a supporting viewer. This category also includes CSV, TSV, and structured serialization formats (HJSON, JSON, JSON5, JSONC, TOML, XML, YAML), which are plain text but meant to be processed by other tools.

```{tip}
The default `rounded-outline` format draws its borders with Unicode box-drawing characters (`│`, `╭`, `─`, …) and aligns columns with padding. A screen reader announces those separators and the padding gaps as noise, and the column alignment is lost entirely once whitespace is collapsed.

For a screen-reader-friendly rendering, use `--table-format plain`: it keeps the tabular layout with no borders. For output that another program will parse, use a machine-readable format like `csv`. The [`--accessible` flag](colorize.md#accessible-flag) bundles `--table-format plain` with `--no-color` in a single switch.
```

| Format ID         | Description                                                                                                                                                                                                               | Implementation                            | Markup |
| ----------------- | ------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- | ----------------------------------------- | ------ |
| `aligned`         | Compact table with single-space column separators and no borders                                                                                                                                                          | Click Extra                               | ❌     |
| `asciidoc`        | [AsciiDoc table](https://docs.asciidoctor.org/asciidoc/latest/tables/build-a-basic-table/)                                                                                                                                | `python-tabulate`                         | ✅     |
| `colon-grid`      | Grid table using colons in the header separator to mark column alignment, per [Pandoc's grid tables](https://pandoc.org/MANUAL.html#extension-grid_tables)                                                                | `python-tabulate`                         | ❌     |
| `csv`             | [Comma-separated values](https://en.wikipedia.org/wiki/Comma-separated_values)                                                                                                                                            | `csv`                                     | ✅     |
| `csv-excel`       | CSV with [Excel dialect](https://docs.python.org/3/library/csv.html#csv.excel)                                                                                                                                            | `csv`                                     | ✅     |
| `csv-excel-tab`   | CSV with [Excel tab dialect](https://docs.python.org/3/library/csv.html#csv.excel_tab)                                                                                                                                    | `csv`                                     | ✅     |
| `csv-unix`        | CSV with [Unix dialect](https://docs.python.org/3/library/csv.html#csv.unix_dialect)                                                                                                                                      | `csv`                                     | ✅     |
| `double-grid`     | Double-line grid table                                                                                                                                                                                                    | `python-tabulate`                         | ❌     |
| `double-outline`  | Double-line outline table                                                                                                                                                                                                 | `python-tabulate`                         | ❌     |
| `fancy-grid`      | Grid with Unicode box-drawing characters                                                                                                                                                                                  | `python-tabulate`                         | ❌     |
| `fancy-outline`   | Outline with Unicode box-drawing characters                                                                                                                                                                               | `python-tabulate`                         | ❌     |
| `github`          | [GitHub-flavored Markdown table](https://docs.github.com/en/get-started/writing-on-github/working-with-advanced-formatting/organizing-information-with-tables)                                                            | `python-tabulate`                         | ✅     |
| `grid`            | Grid table with ASCII characters, also supported by [Pandoc](https://pandoc.org/MANUAL.html#extension-grid_tables) and [reStructuredText](https://docutils.sourceforge.io/docs/ref/rst/restructuredtext.html#grid-tables) | `python-tabulate`                         | ❌     |
| `heavy-grid`      | Heavy-line grid table                                                                                                                                                                                                     | `python-tabulate`                         | ❌     |
| `heavy-outline`   | Heavy-line outline table                                                                                                                                                                                                  | `python-tabulate`                         | ❌     |
| `hjson`           | [HJSON](https://hjson.github.io) array of objects                                                                                                                                                                         | [`hjson`](install.md#extra-dependencies)  | ✅     |
| `html`            | [HTML table](https://developer.mozilla.org/en-US/docs/Web/HTML/Element/table)                                                                                                                                             | `python-tabulate`                         | ✅     |
| `jira`            | [Jira-style markup](https://confluence.atlassian.com/doc/confluence-wiki-markup-251003035.html#ConfluenceWikiMarkup-Tables)                                                                                               | `python-tabulate`                         | ✅     |
| `json`            | [JSON](https://www.json.org) array of objects                                                                                                                                                                             | `json`                                    | ✅     |
| `json5`           | Alias for `json` ([JSON5](https://json5.org) is a superset of JSON)                                                                                                                                                       | `json`                                    | ✅     |
| `jsonc`           | Alias for `json` ([JSONC](https://code.visualstudio.com/docs/languages/json#_json-with-comments) is JSON with comments)                                                                                                   | `json`                                    | ✅     |
| `latex`           | [LaTeX table](https://en.wikibooks.org/wiki/LaTeX/Tables)                                                                                                                                                                 | `python-tabulate`                         | ✅     |
| `latex-booktabs`  | [LaTeX table with booktabs package](https://ctan.org/pkg/booktabs)                                                                                                                                                        | `python-tabulate`                         | ✅     |
| `latex-longtable` | [LaTeX longtable environment](https://ctan.org/pkg/longtable)                                                                                                                                                             | `python-tabulate`                         | ✅     |
| `latex-raw`       | [LaTeX table](https://en.wikibooks.org/wiki/LaTeX/Tables) without escaping                                                                                                                                                | `python-tabulate`                         | ✅     |
| `mediawiki`       | [MediaWiki markup](https://en.wikipedia.org/wiki/Help:Table)                                                                                                                                                              | `python-tabulate`                         | ✅     |
| `mixed-grid`      | Mixed-line grid table                                                                                                                                                                                                     | `python-tabulate`                         | ❌     |
| `mixed-outline`   | Mixed-line outline table                                                                                                                                                                                                  | `python-tabulate`                         | ❌     |
| `moinmoin`        | [MoinMoin wiki markup](https://moinmo.in/HelpOnTables)                                                                                                                                                                    | `python-tabulate`                         | ✅     |
| `orgtbl`          | [Emacs org-mode table](https://orgmode.org/manual/Tables.html)                                                                                                                                                            | `python-tabulate`                         | ✅     |
| `outline`         | Simple outline table                                                                                                                                                                                                      | `python-tabulate`                         | ❌     |
| `pipe`            | [PHP Markdown Extra pipes](https://michelf.ca/projects/php-markdown/extra/#table), also [supported by Pandoc](https://pandoc.org/MANUAL.html#extension-pipe_tables)                                                       | `python-tabulate`                         | ✅     |
| `plain`           | Plain text, no formatting                                                                                                                                                                                                 | `python-tabulate`                         | ❌     |
| `presto`          | Presto SQL output style                                                                                                                                                                                                   | `python-tabulate`                         | ❌     |
| `pretty`          | Pretty ASCII table                                                                                                                                                                                                        | `python-tabulate`                         | ❌     |
| `psql`            | PostgreSQL output style                                                                                                                                                                                                   | `python-tabulate`                         | ❌     |
| `rounded-grid`    | Rounded grid table                                                                                                                                                                                                        | `python-tabulate`                         | ❌     |
| `rounded-outline` | Rounded outline table                                                                                                                                                                                                     | `python-tabulate`                         | ❌     |
| `rst`             | [reStructuredText simple table](https://docutils.sourceforge.io/docs/ref/rst/restructuredtext.html#simple-tables)                                                                                                         | `python-tabulate`                         | ✅     |
| `simple`          | Simple table with spaces, also [supported by Pandoc](https://pandoc.org/MANUAL.html#extension-simple_tables)                                                                                                              | `python-tabulate`                         | ❌     |
| `simple-grid`     | Simple grid table                                                                                                                                                                                                         | `python-tabulate`                         | ❌     |
| `simple-outline`  | Simple outline table                                                                                                                                                                                                      | `python-tabulate`                         | ❌     |
| `textile`         | [Textile markup](https://textile-lang.com/doc/tables)                                                                                                                                                                     | `python-tabulate`                         | ✅     |
| `toml`            | [TOML](https://toml.io) array of tables                                                                                                                                                                                   | [`tomlrt`](install.md#extra-dependencies) | ✅     |
| `tsv`             | [Tab-separated values](https://en.wikipedia.org/wiki/Tab-separated_values)                                                                                                                                                | `python-tabulate`                         | ✅     |
| `unsafehtml`      | [HTML table](https://developer.mozilla.org/en-US/docs/Web/HTML/Element/table) without escaping                                                                                                                            | `python-tabulate`                         | ✅     |
| `vertical`        | Vertical table layout                                                                                                                                                                                                     | Click Extra                               | ❌     |
| `xml`             | [XML](https://www.w3.org/XML/) document                                                                                                                                                                                   | `xml`                                     | ✅     |
| `yaml`            | [YAML](https://yaml.org) sequence of mappings                                                                                                                                                                             | [`PyYAML`](install.md#extra-dependencies) | ✅     |
| `youtrack`        | [YouTrack markup](https://www.jetbrains.com/help/youtrack/server/youtrack-markdown-syntax-issues.html#tables)                                                                                                             | `python-tabulate`                         | ✅     |

### Colors and styles

Cells and headers can carry ANSI styles, produced by `click_extra.style()` or a theme. What happens to these codes depends on the format family:

- **Plain-text formats** keep them raw. The final `echo()` call then honors the global colorization settings, so styles show on a capable terminal and are stripped when piped or under `--no-color`.
- **Markup formats able to express styles natively** translate them to the format's own styling markup. This is the default: pass `--no-color` (or set `NO_COLOR`) to get plain markup instead.
- **All other markup formats** strip them from cell values before rendering, to avoid leaking escape sequences into structured content. Force `--color` to keep the raw ANSI codes anyway.

The formats translating ANSI codes to native styling, and the markup they produce:

| Format ID                                                 | Native styling markup                                                                                                             |
| --------------------------------------------------------- | --------------------------------------------------------------------------------------------------------------------------------- |
| `html`, `unsafehtml`                                      | Inline-CSS `<span style="…">` tags, self-contained (no stylesheet needed)                                                         |
| `jira`                                                    | `{color:…}` macros, plus `*bold*`, `_italic_`, `+underline+` and `-strikethrough-` markers                                        |
| `latex`, `latex-booktabs`, `latex-longtable`, `latex-raw` | `\textcolor` / `\colorbox` (requires [`xcolor`](https://ctan.org/pkg/xcolor) in the preamble), `\textbf`, `\textit`, `\underline` |
| `mediawiki`                                               | Inline-CSS `<span style="…">` tags (MediaWiki accepts embedded HTML)                                                              |
| `textile`                                                 | `%{…}` spans carrying the style as inline CSS                                                                                     |

Every other markup format keeps stripping ANSI codes. The verdict, format by format:

| Format ID                                                | Why ANSI codes are stripped                                                                                                             |
| -------------------------------------------------------- | --------------------------------------------------------------------------------------------------------------------------------------- |
| `asciidoc`                                               | No portable inline styling: color roles need a custom stylesheet, and `+++` passthrough blocks are tied to the HTML backend             |
| `csv`, `csv-excel`, `csv-excel-tab`, `csv-unix`, `tsv`   | Data interchange formats, with no concept of styling                                                                                    |
| `github`, `pipe`                                         | GitHub sanitizes inline `style` attributes from rendered Markdown, so translated HTML spans would display no color there                |
| `hjson`, `json`, `json5`, `jsonc`, `toml`, `xml`, `yaml` | Structured serialization formats meant for programmatic consumption: styling is presentation, not data                                  |
| `moinmoin`                                               | MoinMoin wiki markup has no standard inline color syntax, and embedded HTML is disabled by default                                      |
| `orgtbl`                                                 | Org-mode has emphasis markers but no inline color markup                                                                                |
| `rst`                                                    | reStructuredText needs custom roles backed by a stylesheet for inline color; there is no standard inline syntax                         |
| `youtrack`                                               | Undocumented by JetBrains, and [scheduled for removal in python-tabulate `0.11`](https://github.com/astanin/python-tabulate/issues/375) |

Here is the translation at work: the blue `Friday` and bold red `Hot 🥵` cells of the example command come out as self-contained HTML:

```{click:run}
result = invoke(table_command, args=["--table-format", "unsafehtml"])
assert result.exit_code == 0
assert '<td><span style="color: blue">Friday</span></td>' in result.stdout
assert '<span style="color: red; font-weight: bold">Hot 🥵</span>' in result.stdout
assert "\x1b" not in result.stdout
```

While the same cells are stripped down to plain text in a format without styling support:

```{click:run}
result = invoke(table_command, args=["--table-format", "github"])
assert result.exit_code == 0
assert "| Friday | Hot 🥵      |" in result.stdout
assert "\x1b" not in result.stdout
```

```{hint}
The translation maps each ANSI attribute to its closest equivalent, and drops those the target cannot express (like `blink` in CSS, or backgrounds in Jira markup). Colors keep their terminal semantics: a `white` cell on a white page renders invisible, as it would on a white terminal. The underlying converters are also available as standalone functions: see [`ansi_to_html()` and friends](styling.md#ansi-markup-converters).
```

````{tip}
Use the built-in demo subcommands to verify how ANSI codes are handled by each format:

```shell-session
$ uvx click-extra --table-format unsafehtml styles
$ uvx click-extra --table-format json colors
```

The first command renders the whole style matrix as a colored HTML page you can redirect to a file and open in a browser.
````

```{click:run}
:emphasize-result-lines: 1
result = invoke(table_command, args=["--table-format", "aligned"])
assert result.exit_code == 0
```

```{click:run}
:emphasize-result-lines: 1
result = invoke(table_command, args=["--table-format", "asciidoc"])
assert result.exit_code == 0
```

```{click:run}
:emphasize-result-lines: 1
result = invoke(table_command, args=["--table-format", "colon-grid"])
assert result.exit_code == 0
```

```{click:run}
:emphasize-result-lines: 1
result = invoke(table_command, args=["--table-format", "csv"])
assert result.exit_code == 0
```

```{click:run}
:emphasize-result-lines: 1
result = invoke(table_command, args=["--table-format", "csv-excel"])
assert result.exit_code == 0
```

```{click:run}
:emphasize-result-lines: 1
result = invoke(table_command, args=["--table-format", "csv-excel-tab"])
assert result.exit_code == 0
```

```{click:run}
:emphasize-result-lines: 1
result = invoke(table_command, args=["--table-format", "csv-unix"])
assert result.exit_code == 0
```

```{click:run}
:emphasize-result-lines: 1
result = invoke(table_command, args=["--table-format", "double-grid"])
assert result.exit_code == 0
```

```{click:run}
:emphasize-result-lines: 1
result = invoke(table_command, args=["--table-format", "double-outline"])
assert result.exit_code == 0
```

```{click:run}
:emphasize-result-lines: 1
result = invoke(table_command, args=["--table-format", "fancy-grid"])
assert result.exit_code == 0
```

```{click:run}
:emphasize-result-lines: 1
result = invoke(table_command, args=["--table-format", "fancy-outline"])
assert result.exit_code == 0
```

```{click:run}
:emphasize-result-lines: 1
result = invoke(table_command, args=["--table-format", "github"])
assert result.exit_code == 0
```

```{click:run}
:emphasize-result-lines: 1
result = invoke(table_command, args=["--table-format", "grid"])
assert result.exit_code == 0
```

```{click:run}
:emphasize-result-lines: 1
result = invoke(table_command, args=["--table-format", "heavy-grid"])
assert result.exit_code == 0
```

```{click:run}
:emphasize-result-lines: 1
result = invoke(table_command, args=["--table-format", "heavy-outline"])
assert result.exit_code == 0
```

```{click:run}
:emphasize-result-lines: 1
result = invoke(table_command, args=["--table-format", "hjson"])
assert result.exit_code == 0
```

```{click:run}
:emphasize-result-lines: 1
result = invoke(table_command, args=["--table-format", "html"])
assert result.exit_code == 0
```

```{click:run}
:emphasize-result-lines: 1
result = invoke(table_command, args=["--table-format", "jira"])
assert result.exit_code == 0
```

```{click:run}
:emphasize-result-lines: 1
result = invoke(table_command, args=["--table-format", "json"])
assert result.exit_code == 0
```

```{click:run}
:emphasize-result-lines: 1
result = invoke(table_command, args=["--table-format", "json5"])
assert result.exit_code == 0
```

```{click:run}
:emphasize-result-lines: 1
result = invoke(table_command, args=["--table-format", "jsonc"])
assert result.exit_code == 0
```

```{click:run}
:emphasize-result-lines: 1
result = invoke(table_command, args=["--table-format", "latex"])
assert result.exit_code == 0
```

```{click:run}
:emphasize-result-lines: 1
result = invoke(table_command, args=["--table-format", "latex-booktabs"])
assert result.exit_code == 0
```

```{click:run}
:emphasize-result-lines: 1
result = invoke(table_command, args=["--table-format", "latex-longtable"])
assert result.exit_code == 0
```

```{click:run}
:emphasize-result-lines: 1
result = invoke(table_command, args=["--table-format", "latex-raw"])
assert result.exit_code == 0
```

```{click:run}
:emphasize-result-lines: 1
result = invoke(table_command, args=["--table-format", "mediawiki"])
assert result.exit_code == 0
```

```{click:run}
:emphasize-result-lines: 1
result = invoke(table_command, args=["--table-format", "mixed-grid"])
assert result.exit_code == 0
```

```{click:run}
:emphasize-result-lines: 1
result = invoke(table_command, args=["--table-format", "mixed-outline"])
assert result.exit_code == 0
```

```{click:run}
:emphasize-result-lines: 1
result = invoke(table_command, args=["--table-format", "moinmoin"])
assert result.exit_code == 0
```

```{click:run}
:emphasize-result-lines: 1
result = invoke(table_command, args=["--table-format", "orgtbl"])
assert result.exit_code == 0
```

```{click:run}
:emphasize-result-lines: 1
result = invoke(table_command, args=["--table-format", "outline"])
assert result.exit_code == 0
```

```{click:run}
:emphasize-result-lines: 1
result = invoke(table_command, args=["--table-format", "pipe"])
assert result.exit_code == 0
```

```{click:run}
:emphasize-result-lines: 1
result = invoke(table_command, args=["--table-format", "plain"])
assert result.exit_code == 0
```

```{click:run}
:emphasize-result-lines: 1
result = invoke(table_command, args=["--table-format", "presto"])
assert result.exit_code == 0
```

```{click:run}
:emphasize-result-lines: 1
result = invoke(table_command, args=["--table-format", "pretty"])
assert result.exit_code == 0
```

```{click:run}
:emphasize-result-lines: 1
result = invoke(table_command, args=["--table-format", "psql"])
assert result.exit_code == 0
```

```{click:run}
:emphasize-result-lines: 1
result = invoke(table_command, args=["--table-format", "rounded-grid"])
assert result.exit_code == 0
```

```{click:run}
:emphasize-result-lines: 1
result = invoke(table_command, args=["--table-format", "rounded-outline"])
assert result.exit_code == 0
```

```{click:run}
:emphasize-result-lines: 1
result = invoke(table_command, args=["--table-format", "rst"])
assert result.exit_code == 0
```

```{click:run}
:emphasize-result-lines: 1
result = invoke(table_command, args=["--table-format", "simple"])
assert result.exit_code == 0
```

```{click:run}
:emphasize-result-lines: 1
result = invoke(table_command, args=["--table-format", "simple-grid"])
assert result.exit_code == 0
```

```{click:run}
:emphasize-result-lines: 1
result = invoke(table_command, args=["--table-format", "simple-outline"])
assert result.exit_code == 0
```

```{click:run}
:emphasize-result-lines: 1
result = invoke(table_command, args=["--table-format", "textile"])
assert result.exit_code == 0
```

```{click:run}
:emphasize-result-lines: 1
result = invoke(table_command, args=["--table-format", "toml"])
assert result.exit_code == 0
```

```{click:run}
:emphasize-result-lines: 1
result = invoke(table_command, args=["--table-format", "tsv"])
assert result.exit_code == 0
```

```{click:run}
:emphasize-result-lines: 1
result = invoke(table_command, args=["--table-format", "unsafehtml"])
assert result.exit_code == 0
```

```{click:run}
:emphasize-result-lines: 1
result = invoke(table_command, args=["--table-format", "vertical"])
assert result.exit_code == 0
```

```{click:run}
:emphasize-result-lines: 1
result = invoke(table_command, args=["--table-format", "xml"])
assert result.exit_code == 0
```

```{click:run}
:emphasize-result-lines: 1
result = invoke(table_command, args=["--table-format", "yaml"])
assert result.exit_code == 0
```

```{click:run}
:emphasize-result-lines: 1
result = invoke(table_command, args=["--table-format", "youtrack"])
assert result.exit_code == 0
```

## Two-axis tables

When both the rows and the columns list values, like temperatures by city and month, the top-left cell can name both axes. A `CornerHeader` in first place of the headers builds that cell:

```{click:source}
from click_extra import CornerHeader, command, pass_context

@command
@pass_context
def climate(ctx):
    """Print average high temperatures, in °C."""
    headers = (CornerHeader("City", "Month"), "Jan", "Apr", "Jul", "Oct")
    data = (
        ("Paris", 7, 16, 25, 16),
        ("Oslo", 0, 10, 22, 10),
    )
    ctx.print_table(data, headers)
```

```{click:run}
result = invoke(climate)
assert result.exit_code == 0
assert "↓ City \\ Month →" in result.stdout
```

The rows read downward from `City`, and the columns rightward from `Month`. The [`matrix` directive](python-directives.md#the-matrix-directive) labels its compatibility tables the same way.

In a data format like CSV, TSV, JSON or YAML, a header names a field, so the corner keeps the name of the row axis alone:

```{click:run}
result = invoke(climate, args=["--table-format", "csv"])
assert result.exit_code == 0
assert result.stdout.splitlines()[0] == "City,Jan,Apr,Jul,Oct"
```

The `vertical` format keeps the row axis alone too. The formats that read a lone backslash as markup, like `rst` and `github`, get it escaped. `corner_header()` returns the label as a plain string, the same in every format.

In a Sphinx build, the `click_extra.sphinx` extension keeps the first column of a table with such a label on one line. On a narrow screen, the table scrolls sideways instead of wrapping its row labels. Any table gets it when its top-left cell opens on the `↓` arrow. It also highlights the row and the column under the pointer: see [Crosshair on two-axis tables](sphinx.md#crosshair-on-two-axis-tables). A cell holding ✅, ❌ or `–` alone, like those of a [compatibility matrix](python-directives.md#the-support-envelope), is tinted green, red or grey.

## Column widths

A long cell stretches its column until the table runs off the terminal. `max_column_widths` caps it, wrapping the overflow onto extra lines while keeping it a single cell. Pass one entry per column, `None` leaving a column unbounded:

```{click:source}
from click_extra import command, pass_context

@command
@pass_context
def forecast(ctx):
    """Report the weather of a few cities."""
    headers = ("City", "Forecast")
    data = (
        ("Paris", "Overcast in the morning, with a light drizzle after midday."),
        ("Oslo", "Clear, turning colder overnight."),
    )
    ctx.print_table(data, headers, max_column_widths=[None, 30])
```

```{click:run}
result = invoke(forecast)
assert result.exit_code == 0
assert "light drizzle" in result.stdout
```

A single value stands in for the whole table (`max_column_widths=30` caps every column), and a list shorter than the table leaves its trailing columns unbounded.

### Widths on column definitions

A width can also be declared on the {class}`~click_extra.columns.ColumnSpec` describing the column, which applies without passing any argument:

```{click:source}
from click_extra import command, pass_context
from click_extra.columns import ColumnSpec

COLUMNS = (
    ColumnSpec(id="city", label="City"),
    ColumnSpec(id="forecast", label="Forecast", max_width=30),
)

@command
@pass_context
def declared_forecast(ctx):
    """Cap a column from its own definition."""
    data = (
        ("Paris", "Overcast in the morning, with a light drizzle after midday."),
        ("Oslo", "Clear, turning colder overnight."),
    )
    ctx.print_table(data, COLUMNS)
```

```{click:run}
result = invoke(declared_forecast)
assert result.exit_code == 0
assert "light drizzle" in result.stdout
```

Declaring it here rather than in a positional list keeps the width attached to its column, so it survives a {py:func}`columns_option <click_extra.decorators.columns_option>` projection that drops or reorders columns, where a positional list would shift onto the wrong columns. An explicit `max_column_widths` argument overrides it.

### Auto width

`"auto"` hands a column whatever the terminal has left, once the decoration of the format and the width of the other columns are paid for. When several columns are `auto`, they share that remainder. A column whose content fits in an even share keeps its natural width, and the other `auto` columns split the width it leaves unused. No `auto` column is ever resolved below `MIN_COLUMN_WIDTH`. Here both columns are `auto`:

```{click:source}
from click_extra import command, pass_context

@command(context_settings={"terminal_width": 60})
@pass_context
def narrow_forecast(ctx):
    """Fit the forecast to a 60-column terminal."""
    headers = ("City", "Forecast")
    data = (
        ("Paris", "Overcast in the morning, with a light drizzle after midday."),
        ("Oslo", "Clear, turning colder overnight."),
    )
    ctx.print_table(data, headers, max_column_widths=["auto", "auto"])
```

```{click:run}
result = invoke(narrow_forecast)
assert result.exit_code == 0
assert max(len(line) for line in result.stdout.splitlines()) <= 60
# An even split of the terminal would wrap this phrase over two lines.
assert "Overcast in the morning, with a light drizzle" in result.stdout
```

`City` fits in an even share of the terminal, so it keeps its natural width. `Forecast` takes the width that `City` leaves unused, so its text wraps later than it would in an even split.

A table spans the whole terminal. `max_content_width` caps the help screens only, at 80 columns by default, to keep their prose readable. The `terminal_width` context setting overrides the terminal, as in the example above, and so does the 80-column width that `CliRunner` forces while a command runs.

### Formats honoring widths

Wrapping a cell over several lines only makes sense for a format laying out text. Widths are silently dropped by every other one, the same way styling degrades per format: a width forced into a CSV field or a JSON string would change the data instead of its presentation, and one forced into Markdown would turn the continuation lines into extra rows.

```{click:run}
:show-source:
from click_extra.table import TableFormat

# Text layouts wrap.
assert TableFormat.ROUNDED_OUTLINE.is_wrappable
assert TableFormat.VERTICAL.is_wrappable

# Data interchange and serialization never do.
assert not TableFormat.CSV.is_wrappable
assert not TableFormat.JSON.is_wrappable

# Nor do markups whose continuation lines would read as extra rows.
assert not TableFormat.GITHUB.is_wrappable
```

{data}`~click_extra.table.WRAPPABLE_FORMATS` holds the full registry, and documents the verdict format by format.

## Get table format

You can get the ID of the current table format from the context:

```{click:source}
:emphasize-lines: 8-9
import click
from click_extra import echo, pass_context, table_format_option

@click.command
@table_format_option
@pass_context
def vanilla_command(ctx):
    format_id = ctx.meta["click_extra.table_format"]
    echo(f"Table format: {format_id}")

    data = ((1, 87), (2, 80), (3, 79))
    headers = ("day", "temperature")
    ctx.print_table(data, headers)
```

```{click:run}
:emphasize-result-lines: 2
result = invoke(vanilla_command, args=["--table-format", "fancy-outline"])
assert result.exit_code == 0
assert "Table format: fancy-outline" in result.stdout
```

## Data serialization

`print_data()` and `serialize_data()` handle arbitrary data structures (nested dicts, lists, scalars), unlike `print_table()` which expects tabular rows and headers. They support the structured serialization formats: JSON, HJSON, YAML, TOML, and XML.

```{click:source}
from click_extra import command, pass_context, table_format_option
from click_extra.table import print_data

@command
@table_format_option
@pass_context
def data_command(ctx):
    """Serialize nested data."""
    data = {
        "city": "Paris",
        "population": 2161000,
        "landmarks": ["Eiffel Tower", "Louvre", "Notre-Dame"],
    }
    table_format = ctx.meta["click_extra.table_format"]
    print_data(data, table_format)
```

```{click:run}
result = invoke(data_command, args=["--table-format", "json"])
assert result.exit_code == 0
assert '"city": "Paris"' in result.stdout
```

```{click:run}
result = invoke(data_command, args=["--table-format", "yaml"])
assert result.exit_code == 0
assert "city: Paris" in result.stdout
```

`serialize_data()` returns the serialized string instead of printing it:

```{click:run}
from click_extra.table import serialize_data, TableFormat

output = serialize_data({"city": "Paris", "population": 2161000}, TableFormat.JSON)
assert '"city": "Paris"' in output
print(output, end="")
```

## Sorted tables

The `@sort_by_option` decorator adds a `--sort-by` CLI option whose choices are derived from column definitions. Column definitions are `ColumnSpec` instances. A column marked `sortable=False` is displayed but not offered as a sort choice.

The option can be repeated to define a multi-column sort priority: `--sort-by name --sort-by age` sorts by name first, then breaks ties by age.

When active, `SortByOption` publishes the derived sort key on the context, where `ctx.print_table` picks it up.

```{click:source}
from click_extra import command, pass_context, sort_by_option
from click_extra.columns import ColumnSpec

@command
@sort_by_option(
    ColumnSpec("fruit", "Fruit"),
    ColumnSpec("count", "Count"),
    ColumnSpec("notes", "Notes", sortable=False),
)
@pass_context
def inventory(ctx):
    """Sortable fruit inventory."""
    headers = ("Fruit", "Count", "Notes")
    data = [
        ["Cherry", "50", "seasonal"],
        ["Apple", "120", ""],
        ["Banana", "80", "organic"],
    ]
    ctx.print_table(data, headers)
```

```{click:run}
result = invoke(inventory, args=["--help"])
assert "--sort-by" in result.stdout
assert "fruit" in result.stdout
assert result.exit_code == 0
```

```{click:run}
result = invoke(inventory, args=["--table-format", "rounded-outline", "--sort-by", "fruit"])
assert result.exit_code == 0
assert result.stdout.index("Apple") < result.stdout.index("Banana")
```

```{click:run}
result = invoke(inventory, args=["--table-format", "rounded-outline", "--sort-by", "count"])
assert result.exit_code == 0
assert result.stdout.index("Apple") < result.stdout.index("Cherry")
```

Repeating `--sort-by` sets multi-column priority. Here, rows are sorted by count first, then ties broken by fruit name:

```{click:run}
result = invoke(inventory, args=["--table-format", "rounded-outline", "--sort-by", "count", "--sort-by", "fruit"])
assert result.exit_code == 0
assert result.stdout.index("Apple") < result.stdout.index("Cherry")
```

To keep `--sort-by` and `--columns` in sync, pass the same `ColumnSpec` registry to both via `columns=`. A single source of truth then drives column selection, column order and sort choices:

```{click:source}
from click_extra import columns_option, command, pass_context, sort_by_option
from click_extra.columns import ColumnSpec

COLUMNS = (
    ColumnSpec("fruit", "Fruit"),
    ColumnSpec("count", "Count"),
)

@command
@columns_option(columns=COLUMNS)
@sort_by_option(columns=COLUMNS)
@pass_context
def stock(ctx):
    """Fruit stock, sortable and column-selectable from one registry."""
    data = [["Cherry", "50"], ["Apple", "120"], ["Banana", "80"]]
    ctx.print_table(data, [col.label for col in COLUMNS])
```

```{click:run}
result = invoke(stock, args=["--help"])
assert result.exit_code == 0
assert "--sort-by" in result.stdout
assert "--columns" in result.stdout
```

```{click:run}
result = invoke(stock, args=["--table-format", "rounded-outline", "--sort-by", "fruit"])
assert result.exit_code == 0
assert result.stdout.index("Apple") < result.stdout.index("Cherry")
```

### One `--sort-by` across subcommands

A CLI whose subcommands render different tables can still share a single `--sort-by`, declared once on the group. Pass bare column IDs instead of column definitions: they declare a **field vocabulary** untied to any single table layout, so no sort key is published at declaration time.

Each table then declares which field its columns carry, by passing `ColumnSpec` instances as `print_table()` headers, and plain labels for the columns carrying no field. The selection is resolved per table: rows sort by the selected fields the table carries (in selection order, remaining columns breaking ties left to right), and keep their original order when the table carries none of them.

```{click:source}
from click_extra import group, sort_by_option
from click_extra.columns import ColumnSpec
from click_extra.table import TableFormat, print_table

@group
@sort_by_option("fruit", "price", default=())
def cli():
    """Subcommands render heterogeneous tables, sorted from one option."""

@cli.command()
def fruits():
    """Table carrying the `fruit` field."""
    print_table(
        [["Cherry", "50"], ["Apple", "120"], ["Banana", "80"]],
        [ColumnSpec("fruit", "Fruit"), "Count"],
        table_format=TableFormat.ROUNDED_OUTLINE,
    )

@cli.command()
def cities():
    """Table carrying none of the vocabulary fields."""
    print_table(
        [["Paris", "2M"], ["London", "9M"]],
        [ColumnSpec("city", "City"), "Population"],
        table_format=TableFormat.ROUNDED_OUTLINE,
    )
```

The `fruits` table carries the selected field, so its rows sort by it:

```{click:run}
result = invoke(cli, args=["--sort-by", "fruit", "fruits"])
assert result.exit_code == 0
assert result.stdout.index("Apple") < result.stdout.index("Banana") < result.stdout.index("Cherry")
```

The `cities` table carries none of the vocabulary fields, so the same selection leaves its rows untouched:

```{click:run}
result = invoke(cli, args=["--sort-by", "fruit", "cities"])
assert result.exit_code == 0
assert result.stdout.index("Paris") < result.stdout.index("London")
```

The `default=()` in the declaration above means bare invocations keep the original row order. Leave `default` unset to derive the first vocabulary field as the default sort, like the single-table mode does.

For programmatic use without a CLI option, `render_table()` accepts a `sort_key` callable:

```{click:source}
from click_extra import command, echo
from click_extra.table import render_table, TableFormat

@command
def sorted_demo():
    """Render a table sorted alphabetically."""
    data = [["Cherry", "50"], ["Apple", "120"], ["Banana", "80"]]
    output = render_table(
        data,
        headers=["Fruit", "Count"],
        table_format=TableFormat.ROUNDED_OUTLINE,
        sort_key=lambda row: row[0],
    )
    echo(output)
```

```{click:run}
result = invoke(sorted_demo)
assert result.exit_code == 0
assert result.stdout.index("Apple") < result.stdout.index("Cherry")
```
