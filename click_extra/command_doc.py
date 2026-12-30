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
r"""Extract a Click command into a structured document and render it.

{func}`extract_command_doc` walks a command (and, through
{func}`iter_command_contexts`, its whole tree) into a {class}`CommandDoc`: one
extraction carrying the man-pages(7) sections documented in {doc}`/man-page`
(NAME, SYNOPSIS, DESCRIPTION, OPTIONS, COMMANDS, ENVIRONMENT, FILES and EXIT
STATUS). The model then renders to any of the {class}`HelpFormat` backends:
roff ({meth}`CommandDoc.to_roff`), Markdown ({meth}`CommandDoc.to_markdown`)
and JSON ({meth}`CommandDoc.to_dict` / {meth}`CommandDoc.to_json`), with the
Carapace completion spec delegated to {mod}`click_extra.carapace`.

The roff backend is Click Extra's answer to the unmaintained [click-man](https://github.com/click-contrib/click-man) package. It improves on it by:

- working on a command *object* via {meth}`click.Command.make_context`, so it
  needs no `console_scripts` entry point;
- discovering subcommands dynamically through
  {meth}`click.Group.list_commands` / {meth}`click.Group.get_command` with a
  live context;
- honoring Click's `\b` no-rewrap marker (rendered as roff `.nf` / `.fi`);
- rendering boolean flags (`--foo` / `--no-foo`) and skipping hidden
  commands and options;
- mirroring Cloup option groups as `.SS` subsections of OPTIONS (ungrouped
  options fall under an `Other options` heading), matching the help screen;
- emitting ENVIRONMENT (from auto-generated env vars), FILES (from the
  `--config` search pattern) and EXIT STATUS sections that click-man never
  grew.

Font selection follows the man typographic convention encoded by
{data}`click_extra.theme.LITERAL_STYLES` / {data}`~click_extra.theme.REPLACEABLE_STYLES`:
literal tokens (command and option names) render bold (`\fB`), replaceable
tokens (metavars, operands) render italic (`\fI`).
"""

from __future__ import annotations

import inspect
import json
import logging
import re
import shutil
from dataclasses import dataclass
from enum import StrEnum
from gettext import gettext as _
from pathlib import Path

import click
from cloup import OptionGroupMixin

from . import context
from ._utils import GENERATOR_STAMP
from .accessibility import echo_via_pager
from .carapace import dump_carapace_spec, xdg_dir
from .config import ConfigOption
from .envvar import param_envvar_ids
from .param_tools import (
    choice_values,
    clean_help,
    full_short_help,
    iter_inline_literals,
    iter_params_for_display,
    iter_subcommand_contexts,
    iter_subcommands,
    make_resilient_context,
    option_value_kind,
    param_spellings,
    resolve_param_help,
    search_params,
    split_option_groups,
)
from .parameters import ExtraOption
from .types import EnumChoice
from .version_facts import build_moment, resolve_author, resolve_distribution

TYPE_CHECKING = False
if TYPE_CHECKING:
    from collections.abc import Callable, Iterator, Mapping, Sequence
    from typing import Any

    from click import Command, Context, Parameter

logger = logging.getLogger(__name__)


MAN_SECTION = "1"
"""Default man page section. Section 1 is for executable programs and shell
commands, which is what a Click CLI is."""


_MAN_INSTALL_DIR = Path("~/.local/share/man/man1")
"""Where {func}`install_manpages` writes when `XDG_DATA_HOME` is unset.

The user's own section-1 directory, as the [XDG base directory spec](https://specifications.freedesktop.org/basedir-spec/latest/)
defaults it. Kept in its `~` form, for {func}`~click_extra.carapace.xdg_dir` to
expand against the `HOME` in force at the call. Some systems do not carry this
path in their `MANPATH`, in which case the pages land correctly but `man` has to
be told where to look.
"""


DEFAULT_EXIT_STATUS: tuple[tuple[str, str], ...] = (
    ("0", "Success."),
    (
        "1",
        "A runtime error, an aborted prompt (Ctrl-D), or a declined confirmation.",
    ),
    (
        "2",
        (
            "A usage error: unknown option, invalid value, missing operand, or an "
            "unparsable configuration file."
        ),
    ),
    (
        "130",
        "Interrupted with Ctrl-C: the process ends by SIGINT, reported as 130.",
    ),
)
"""Conventional exit codes shared by every Click Extra CLI.

Mirrors the EXIT STATUS table in {doc}`/man-page`. Click returns `2` for
usage errors (`UsageError`), `1` for aborts, and `0` on success. A real Ctrl+C
ends the process by `SIGINT` instead, which a shell reports as `130`.
"""


# --- prose helpers ----------------------------------------------------------


_PARAGRAPH_BREAK = r"\n\s*\n"
"""Match the blank line separating two paragraphs of help prose.

Kept as a pattern string rather than compiled at import: `re` compiles and caches
it on the first render, so a CLI that never renders a document never pays for it.
"""


def _iter_help_paragraphs(text: str) -> Iterator[tuple[str, str]]:
    r"""Split Click help prose into `(filled, verbatim)` pairs, one per paragraph.

    Runs {func}`inspect.cleandoc` and splits on blank lines. Within a paragraph,
    everything before Click's `\b` (`\x08`) no-rewrap marker is the filled half,
    collapsed to one line of single spaces. Everything after the marker is the
    verbatim half, kept line by line, with only the newlines around the marker
    dropped so the block stays compact. A paragraph without a marker has an
    empty verbatim half, and blank paragraphs are skipped. Each backend only
    decides on markup from here: roff `.nf` / `.fi`, a Markdown fence, or none.
    """
    for paragraph in re.split(_PARAGRAPH_BREAK, inspect.cleandoc(text).strip()):
        if not paragraph.strip():
            continue
        filled, _marker, verbatim = paragraph.partition("\x08")
        yield " ".join(filled.split()), verbatim.strip("\n")


_CONTROL_CHARACTER = r"[\x00-\x1f\x7f-\x9f]"
"""Match a control character, like a tab or a line break.

Kept as a pattern string, like {data}`_PARAGRAPH_BREAK`.
"""


def _escape_controls(text: str) -> str:
    r"""Write each control character of a value as its Python escape, like `\t`.

    Raw, a tab shows as a blank, and a line break ends the roff line or the Markdown
    item that holds the value.
    """
    return re.sub(
        _CONTROL_CHARACTER,
        lambda match: match.group().encode("unicode_escape").decode("ascii"),
        text,
    )


# --- roff helpers -----------------------------------------------------------


def _roff_escape(text: str) -> str:
    r"""Escape inline text for roff.

    Backslashes become `\e` first (so escapes added afterwards survive), then
    literal hyphens become `\-` so they render as copy-pasteable minus signs
    rather than typographic hyphens (important for option names like
    `--config`).
    """
    return text.replace("\\", "\\e").replace("-", "\\-")


def _neutralize_leading_control(text: str) -> str:
    r"""Prefix `text` with a zero-width `\&` when it starts with a control character.

    A line starting with `.` or `'` would otherwise read as a roff macro request.
    """
    if text[:1] in (".", "'"):
        return "\\&" + text
    return text


def _bold(text: str) -> str:
    """Wrap text in the roff bold font escape."""
    return f"\\fB{_roff_escape(text)}\\fR"


def _italic(text: str) -> str:
    """Wrap text in the roff italic font escape."""
    return f"\\fI{_roff_escape(text)}\\fR"


def _quote(text: str) -> str:
    """Quote a `.TH` header field, dropping any embedded double quotes."""
    return '"{}"'.format(text.replace('"', ""))


def _render_inline(text: str) -> str:
    r"""Render one line of Click help prose to a roff body line.

    Translates each reST inline literal (`"`...`"`) to a bold span
    (`\fB...\fR`); escapes plain prose with {func}`_roff_escape`;
    neutralizes a leading control character (`.` or `'`) so the result
    is safe to emit between any other roff macros.
    """
    return _neutralize_leading_control(
        "".join(
            _bold(segment) if is_literal else _roff_escape(segment)
            for segment, is_literal in iter_inline_literals(text)
        )
    )


def _emit_help(text: str) -> list[str]:
    r"""Render Click help/description prose to roff body lines (no section macro).

    Click marks a no-rewrap region with a `\b` (`\x08`) control
    character: everything after the marker within the same paragraph is
    rendered verbatim. Each paragraph is therefore split into a filled
    prefix and a preformatted suffix, with `.nf` / `.fi` wrapping
    only the suffix. Paragraphs without a marker collapse to a single
    filled line, separated from the previous one by `.PP`.
    """
    out: list[str] = []
    for filled, verbatim in _iter_help_paragraphs(text):
        if out:
            out.append(".PP")
        if filled:
            out.append(_render_inline(filled))
        if verbatim:
            out.append(".nf")
            out.extend(_render_inline(line) for line in verbatim.splitlines())
            out.append(".fi")
    return out


def _roff_tagged(tag: str, help_text: str) -> list[str]:
    """Render a roff tagged paragraph (`.TP`): the `tag` line, then its help."""
    return [".TP", tag, *_emit_help(help_text)]


# --- examples ---------------------------------------------------------------


def normalize_examples(
    examples: Sequence[Sequence[str]] | None,
) -> tuple[tuple[str, str], ...]:
    """Validate and freeze a command's `examples` into `(description, command)` pairs.

    Accepts any sequence of two-item sequences, so a list of tuples and a list
    of lists (what a configuration file or a JSON payload would produce) are
    both fine. `None` and an empty sequence both yield an empty tuple.

    :raises TypeError: when an entry is not a pair of strings, naming the
        offending entry. Raised at command construction, so a malformed example
        surfaces on import rather than on the first `--help` a user runs.
    """
    if not examples:
        return ()
    normalized: list[tuple[str, str]] = []
    for entry in examples:
        if isinstance(entry, str) or len(tuple(entry)) != 2:
            raise TypeError(
                f"Example {entry!r} is not a (description, command) pair.",
            )
        description, command_line = entry
        if not isinstance(description, str) or not isinstance(command_line, str):
            raise TypeError(
                f"Example {entry!r} must hold two strings.",
            )
        normalized.append((description, command_line))
    return tuple(normalized)


# --- Markdown helpers -------------------------------------------------------


_HTML_ENTITIES = {"&": "&amp;", "<": "&lt;", ">": "&gt;"}
"""The entity {func}`_markdown_escape` writes for each character Markdown reads as
HTML."""


_MARKDOWN_ESCAPE = r"(?<!`)(`+)(?!`).+?(?<!`)\1(?!`)|[&<>]"
"""Match a code span, or one character of {data}`_HTML_ENTITIES` outside it.

The span opens on a run of backticks and closes on the next run of the same
length, the way CommonMark reads it. Kept as a pattern string, like
{data}`_PARAGRAPH_BREAK`.
"""


def _markdown_escape(text: str) -> str:
    """Write the `&`, `<` and `>` of help prose as entities, outside code spans.

    Click help is plain text, and Markdown reads these characters as HTML: a
    browser shows nothing for `<stdout>`, which it takes for a tag, and shows
    `&copy;` as the sign it names. A code span shows its content as written, so
    an entity there would show as the entity itself: each span matches whole and
    comes back unchanged.
    """
    return re.sub(
        _MARKDOWN_ESCAPE,
        lambda match: _HTML_ENTITIES.get(match.group(), match.group()),
        text,
    )


def _markdown_help(text: str) -> list[str]:
    r"""Render Click help prose as Markdown block lines.

    Paragraphs are emitted as prose, escaped by {func}`_markdown_escape`, with one
    exception: the region Click marks with `\b` keeps its shape inside a fenced
    code block. That marker exists precisely because the author aligned something
    by hand (a table, a tree, a sample session), and Markdown would reflow it into
    a single line otherwise.
    """
    out: list[str] = []
    for filled, verbatim in _iter_help_paragraphs(text):
        if out:
            out.append("")
        if filled:
            out.append(_markdown_escape(filled))
        if verbatim:
            if filled:
                out.append("")
            out.append("```text")
            out.extend(verbatim.splitlines())
            out.append("```")
    return out


def _code_span(text: str) -> str:
    """Wrap text in a Markdown code span.

    Backticks in the text take a longer run of them as the delimiter. Markdown drops
    one space from each side of a span that has one on both, so text with backticks,
    or with spaces around it, takes one more.
    """
    runs = re.findall("`+", text)
    fence = "`" * (max(map(len, runs), default=0) + 1)
    if runs or (text.strip() and text[0] == text[-1] == " "):
        text = f" {text} "
    return f"{fence}{text}{fence}"


def _markdown_inline(text: str) -> str:
    """Collapse help prose to a single Markdown line, for list items and tables.

    Inline reST literals become Markdown code spans, mirroring what
    {func}`_render_inline` does for roff, and the prose between them goes through
    {func}`_markdown_escape`.
    """
    cleaned = " ".join(clean_help(text).split())
    return "".join(
        _code_span(segment) if is_literal else _markdown_escape(segment)
        for segment, is_literal in iter_inline_literals(cleaned)
    )


def _markdown_item(label: str, help_text: str) -> str:
    """Render a Markdown list item: `label`, then its help on the same line."""
    rendered = _markdown_inline(help_text)
    return f"- {label}: {rendered}" if rendered else f"- {label}"


def _json_text(text: str | None) -> str | None:
    """Normalize help prose for a JSON field, `None` when there is nothing to say."""
    return clean_help(text or "") or None


# --- structured man page ----------------------------------------------------


@dataclass
class DocOptionItem:
    """A single OPTIONS entry, extracted from a Click option."""

    names: tuple[str, ...]
    """All literal spellings: primary `opts` followed by `secondary_opts`
    (so `--foo` / `--no-foo` boolean flags render both)."""

    metavar: str | None
    """The rendered metavar, or `None` when the option takes no value (boolean
    flags and counters)."""

    help: str | None
    """The option's help text, possibly carrying a `\\b` no-rewrap marker."""

    required: bool
    """Whether the option is mandatory."""

    optional_value: bool = False
    """Whether the option's value is optional (a bare flag is allowed). Rendered as
    the attached `[=METAVAR]` form instead of a space-separated metavar."""

    choices: tuple[str, ...] = ()
    """Every value the option accepts, for an option whose type enumerates them.

    Recorded whatever the metavar shows, so a JSON consumer never has to parse
    `[a|b|c]` back out of it. See {attr}`unlisted_choices` for the rendered
    subset.
    """

    range: str | None = None
    """The numbers the option accepts, as the help screen writes them (`0<=x<=3`).

    `None` for an option that takes no number, or any number.
    """

    default: str | None = None
    """The default value, as the help screen writes it, `None` where it shows none.

    A text, whatever the type of the value: `apple, pear` for an option that takes
    several, `no-ascii` for a boolean pair, and `(dynamic)` for a value that each
    run computes. The YAML docs of cobra
    [also hold a text](https://github.com/spf13/cobra/blob/7e347144575b042e329f09a3d14110197f6d293a/doc/yaml_docs.go#L33).
    The `--params` table holds the native value.

    ```{todo}
    Contribute to Click that the help screen also shows `(dynamic)` for a callable
    without a `__str__` of its own, like `date.today`. Since
    [pallets/click#2100](https://github.com/pallets/click/pull/2100),
    [only a function does](https://github.com/pallets/click/blob/5e7fe86fc6bc30ede57c446953a49ed45e5140aa/src/click/core.py#L4059):
    the others show their `repr()`, which can hold a memory address. Once the Click
    floor reaches that release, drop the `repr()` test of `_range_and_default`.
    ```
    """

    @property
    def unlisted_choices(self) -> tuple[str, ...]:
        """The choices the metavar does not already spell out.

        A `Choice` renders as `[a|b|c]` by default, putting every value on
        screen already, and repeating them below the help would say the same
        thing twice. An option overriding that with a short placeholder
        (`--table-format FORMAT`) hides them instead, and this is what the man
        page and the Markdown render add back.
        """
        if not self.choices:
            return ()
        metavar = self.metavar or ""
        if all(choice in metavar for choice in self.choices):
            return ()
        return self.choices

    @property
    def attached_value(self) -> str:
        """The `[=METAVAR]` form of an optional value.

        An optional value renders attached and bracketed
        (`--color[=auto|always|never]`), the man convention for a flag usable
        bare. The metavar's own outer brackets, if any, are stripped so a
        Choice does not double up.
        """
        inner = self.metavar or ""
        if inner.startswith("[") and inner.endswith("]"):
            inner = inner[1:-1]
        return f"[={inner}]"

    def _value_suffix(self, render: Callable[[str], str]) -> str:
        """The value placeholder trailing the option's names, passed through `render`.

        An optional value attaches as `[=METAVAR]`, a mandatory one follows a
        space, and an option taking no value has none.
        """
        if not self.metavar:
            return ""
        if self.optional_value:
            return render(self.attached_value)
        return " " + render(self.metavar)

    def _value_notes(self) -> Iterator[tuple[str, tuple[str, ...]]]:
        """What the option accepts, then its default, as `(label, texts)` pairs.

        Both text renders read this list, so they hold the same notes in the same
        order. The man page gives each pair a bracketed line, as
        [clap does for a default](https://github.com/clap-rs/clap/blob/275db34ea9ac56b0f07bba784ab77a535bb492cc/clap_mangen/src/render.rs#L458-L469),
        and the Markdown render a sentence.
        """
        if self.unlisted_choices:
            yield "values", self.unlisted_choices
        if self.range:
            yield "range", (self.range,)
        if self.default:
            yield "default", (_escape_controls(self.default),)

    def to_roff(self) -> list[str]:
        """Render this option as a roff tagged paragraph (`.TP`)."""
        tag = " / ".join(map(_bold, self.names)) + self._value_suffix(_italic)
        lines = _roff_tagged(tag, self.help or "")
        for label, texts in self._value_notes():
            # Every token goes through the hyphen escape, so a value like
            # `colon-grid` renders as a copy-pasteable minus sign rather than a
            # typographic hyphen.
            lines.extend((".br", f"[{label}: {', '.join(map(_roff_escape, texts))}]"))
        if self.required:
            lines.extend((".br", "[required]"))
        return lines

    @property
    def spec(self) -> str:
        """The option's spelling and value placeholder, as one plain string."""
        return " / ".join(self.names) + self._value_suffix(str)

    def to_markdown(self) -> list[str]:
        r"""Render this option as a Markdown list item.

        A `\b` no-rewrap region in the help becomes a fenced block indented
        under the item, rather than being folded into the sentence: the author
        aligned it on purpose, and a list item can carry a block as well as a
        paragraph can.
        """
        label = _code_span(self.spec)
        if self.required:
            label += " *(required)*"

        paragraphs = list(_iter_help_paragraphs(self.help or ""))
        item = _markdown_item(label, " ".join(filled for filled, _ in paragraphs))
        for label, texts in self._value_notes():
            item += f" {label.capitalize()}: {', '.join(map(_code_span, texts))}."
        lines = [item]

        for _filled, verbatim in paragraphs:
            if verbatim:
                lines.extend(("", "  ```text"))
                lines.extend(f"  {line}" for line in verbatim.splitlines())
                lines.extend(("  ```", ""))
        return lines

    def to_dict(self) -> dict[str, Any]:
        """Render this option as a JSON-serializable mapping."""
        return {
            "names": list(self.names),
            "spec": self.spec,
            "metavar": self.metavar,
            "choices": list(self.choices) or None,
            "range": self.range,
            "default": self.default,
            "help": _json_text(self.help),
            "required": self.required,
            "optional_value": self.optional_value,
        }


@dataclass
class DocSubcommand:
    """One COMMANDS entry: a subcommand as its parent lists it."""

    name: str
    """The name the subcommand is invoked under."""

    short_help: str
    """Its one-line description, from
    {func}`~click_extra.param_tools.full_short_help`."""

    aliases: tuple[str, ...] = ()
    """The other names it answers to, a Cloup feature.

    Drawn in parentheses after the name, the way the help screen and `--tree`
    draw them: a reader of a generated page learns the short spelling from the
    same place they learn the command exists.
    """

    def label(self, render: Callable[[str], str]) -> str:
        """The name, then the aliases in parentheses, each passed through `render`."""
        label = render(self.name)
        if self.aliases:
            label += f" ({', '.join(map(render, self.aliases))})"
        return label


@dataclass
class DocOptionGroup:
    """A titled cluster of OPTIONS entries, mirroring a Cloup option group.

    A plain Click command, or a Cloup command with no explicit
    `@option_group`, yields a single group with `title=None`: it renders as
    a flat OPTIONS list with no `.SS` subsection heading, identical to a man
    page that never grouped its options.
    """

    options: tuple[DocOptionItem, ...]
    """The option entries in this group."""

    title: str | None = None
    """The subsection heading, rendered as a roff `.SS`. `None` for the
    implicit single group of an ungrouped command (no heading emitted)."""

    help: str | None = None
    """Optional group description, rendered as prose under the heading."""

    def to_roff(self) -> list[str]:
        """Render an optional `.SS` heading, group help, then the options."""
        lines: list[str] = []
        if self.title:
            lines.append(".SS " + _quote(self.title))
        if self.help:
            lines.extend(_emit_help(self.help))
        for option in self.options:
            lines.extend(option.to_roff())
        return lines

    def to_markdown(self, level: int = 3) -> list[str]:
        """Render an optional heading, group help, then the options."""
        lines: list[str] = []
        if self.title:
            lines.extend(("#" * level + " " + _markdown_escape(self.title), ""))
        if self.help:
            lines.extend(_markdown_help(self.help))
            lines.append("")
        for option in self.options:
            lines.extend(option.to_markdown())
        return lines

    def to_dict(self) -> dict[str, Any]:
        """Render this group as a JSON-serializable mapping."""
        return {
            "title": self.title,
            "help": _json_text(self.help),
            "options": [option.to_dict() for option in self.options],
        }


@dataclass
class CommandDoc:
    """A whole man page in structured form, ready to render to roff.

    One {class}`CommandDoc` maps to one command (or subcommand). Its fields are
    the man-pages(7) sections, in the order {doc}`/man-page` documents them.
    Build it with {func}`~click_extra.command_doc.extract_command_doc` and serialize with {meth}`to_roff`.
    """

    name: str
    """Full command path, space-joined (like `weather forecast`)."""

    short_help: str = ""
    """One-line description for the NAME section."""

    section: str = MAN_SECTION
    """Man section number."""

    synopsis_pieces: tuple[str, ...] = ()
    """Usage metavars after the command name (`[OPTIONS]`, `CITY`, ...)."""

    description: str = ""
    """The command's full help text / docstring for the DESCRIPTION section."""

    operands: tuple[tuple[str, str], ...] = ()
    """Positional arguments as `(metavar, help)` pairs."""

    option_groups: tuple[DocOptionGroup, ...] = ()
    """The OPTIONS entries, partitioned into one or more groups. A command
    without explicit option groups carries a single untitled group."""

    subcommands: tuple[DocSubcommand, ...] = ()
    """For groups: the COMMANDS section entries, in listing order."""

    environment: tuple[tuple[str, str], ...] = ()
    """ENVIRONMENT entries as `(variable_name, help)` pairs."""

    files: tuple[str, ...] = ()
    """FILES entries (configuration search patterns)."""

    exit_status: tuple[tuple[str, str], ...] = DEFAULT_EXIT_STATUS
    """EXIT STATUS entries as `(code, meaning)` pairs."""

    examples: tuple[tuple[str, str], ...] = ()
    """EXAMPLES entries as `(description, command_line)` pairs.

    Collected from the command's own `examples` attribute (see
    {attr}`click_extra.commands.Command.examples`). Empty for a command that
    declares none, in which case every backend omits the section entirely.
    """

    version: str | None = None
    """Version string for the `.TH` header."""

    date: str = ""
    """Date for the `.TH` header (`YYYY-MM-DD`)."""

    manual: str | None = None
    """Manual name for the `.TH` header (the centered footer title)."""

    authors: str | None = None
    """AUTHORS section content, or `None` to omit the section."""

    copyright: str | None = None
    """COPYRIGHT section content, or `None` to omit the section."""

    @property
    def title(self) -> str:
        """The `.TH` page title: the command path, hyphen-joined and upper-cased."""
        return self.name.replace(" ", "-").upper()

    def to_roff(self) -> str:
        """Render the full man page as a roff/troff string."""
        lines: list[str] = [
            f'.\\" Generated by {GENERATOR_STAMP}. Do not edit by hand.',
            " ".join((
                ".TH",
                _quote(self.title),
                _quote(self.section),
                _quote(self.date),
                _quote(self.version or ""),
                _quote(self.manual or ""),
            )),
        ]

        lines.append(".SH NAME")
        name = _roff_escape(self.name)
        # `self.short_help` is the author's docstring or explicit
        # `short_help`: route it through `_render_inline` so inline
        # reST literals show up as bold instead of leaking through as
        # raw backticks rendered as quotes by mandoc.
        lines.extend((
            f"{name} \\- {_render_inline(self.short_help)}"
            if self.short_help
            else name,
            ".SH SYNOPSIS",
        ))
        synopsis = _bold(self.name)
        if self.synopsis_pieces:
            synopsis += " " + " ".join(_italic(piece) for piece in self.synopsis_pieces)
        lines.append(synopsis)

        if self.description or self.operands:
            lines.append(".SH DESCRIPTION")
            lines.extend(_emit_help(self.description))
            for metavar, help_text in self.operands:
                lines.extend(_roff_tagged(_italic(metavar), help_text))

        if self.option_groups:
            lines.append(".SH OPTIONS")
            for group in self.option_groups:
                lines.extend(group.to_roff())

        if self.subcommands:
            lines.append(".SH COMMANDS")
            for sub in self.subcommands:
                lines.extend(_roff_tagged(sub.label(_bold), sub.short_help))

        if self.environment:
            lines.append(".SH ENVIRONMENT")
            for var_name, help_text in self.environment:
                lines.extend(_roff_tagged(_bold(var_name), help_text))

        if self.files:
            lines.append(".SH FILES")
            for index, path in enumerate(self.files):
                if index > 0:
                    lines.append(".sp")
                lines.extend((".nf", _italic(path), ".fi"))

        if self.exit_status:
            lines.append('.SH "EXIT STATUS"')
            for code, meaning in self.exit_status:
                lines.extend(_roff_tagged(_bold(code), meaning))

        if self.examples:
            lines.append(".SH EXAMPLES")
            for index, (description, command_line) in enumerate(self.examples):
                if index > 0:
                    lines.append(".PP")
                lines.extend(_emit_help(description))
                lines.extend((".RS", ".nf", _bold(command_line), ".fi", ".RE"))

        if self.authors:
            lines.append(".SH AUTHORS")
            lines.extend(_emit_help(self.authors))

        if self.copyright:
            lines.append(".SH COPYRIGHT")
            lines.extend(_emit_help(self.copyright))

        return "\n".join(lines) + "\n"

    def to_markdown(self) -> str:
        """Render the whole document as Markdown.

        Same sections as {meth}`to_roff`, in the same order, minus the roff
        `.TH` header, whose date, section number and manual name describe a man
        page rather than the command. The version survives, as a line under the
        title.
        """
        lines: list[str] = [f"# {self.name}", ""]
        if self.short_help:
            lines.extend((_markdown_inline(self.short_help), ""))
        if self.version:
            lines.extend((f"Version {_code_span(self.version)}.", ""))

        lines.extend((
            "## Synopsis",
            "",
            "```shell-session",
            f"$ {' '.join((self.name, *self.synopsis_pieces))}",
            "```",
            "",
        ))

        if self.description:
            lines.extend(("## Description", ""))
            lines.extend(_markdown_help(self.description))
            lines.append("")

        if self.operands:
            lines.extend(("## Arguments", ""))
            lines.extend(
                _markdown_item(_code_span(metavar), help_text)
                for metavar, help_text in self.operands
            )
            lines.append("")

        if self.option_groups:
            lines.extend(("## Options", ""))
            for group in self.option_groups:
                lines.extend(group.to_markdown())
                lines.append("")

        if self.subcommands:
            lines.extend(("## Commands", ""))
            lines.extend(
                _markdown_item(sub.label(_code_span), sub.short_help)
                for sub in self.subcommands
            )
            lines.append("")

        if self.examples:
            lines.extend(("## Examples", ""))
            for description, command_line in self.examples:
                lines.extend((
                    _markdown_inline(description) + ":",
                    "",
                    "```shell-session",
                    f"$ {command_line}",
                    "```",
                    "",
                ))

        if self.environment:
            lines.extend(("## Environment variables", ""))
            lines.extend(
                _markdown_item(_code_span(var_name), help_text)
                for var_name, help_text in self.environment
            )
            lines.append("")

        if self.files:
            lines.extend(("## Files", ""))
            lines.extend(f"- {_code_span(path)}" for path in self.files)
            lines.append("")

        if self.exit_status:
            lines.extend(("## Exit status", ""))
            lines.extend(
                _markdown_item(_code_span(code), meaning)
                for code, meaning in self.exit_status
            )
            lines.append("")

        if self.authors:
            lines.extend(("## Authors", ""))
            lines.extend(_markdown_help(self.authors))
            lines.append("")

        if self.copyright:
            lines.extend(("## Copyright", ""))
            lines.extend(_markdown_help(self.copyright))
            lines.append("")

        # Collapse the trailing blank line each section leaves behind.
        while lines and not lines[-1]:
            lines.pop()
        return "\n".join(lines) + "\n"

    def to_dict(self) -> dict[str, Any]:
        """Render the whole document as a JSON-serializable mapping.

        Subcommands are listed by name and one-line description only, never
        recursively: a consumer walking a deep tree asks for the child it cares
        about instead of paying for the whole tree at once. {func}`render_help`
        exposes the recursive variant separately, for the consumers that do want
        everything.
        """
        return {
            "name": self.name,
            "short_help": _json_text(self.short_help),
            "version": self.version,
            "synopsis": " ".join((self.name, *self.synopsis_pieces)),
            "description": _json_text(self.description),
            "arguments": [
                {"metavar": metavar, "help": _json_text(help_text)}
                for metavar, help_text in self.operands
            ],
            "option_groups": [group.to_dict() for group in self.option_groups],
            "subcommands": [
                {
                    "name": sub.name,
                    "aliases": list(sub.aliases),
                    "short_help": _json_text(sub.short_help),
                }
                for sub in self.subcommands
            ],
            "examples": [
                {"description": description, "command": command_line}
                for description, command_line in self.examples
            ],
            "environment": [
                {"variable": name, "help": _json_text(help_text)}
                for name, help_text in self.environment
            ],
            "files": list(self.files),
            "exit_status": [
                {"code": code, "meaning": clean_help(meaning)}
                for code, meaning in self.exit_status
            ],
        }

    def to_json(self, indent: int | None = 2) -> str:
        """Serialize {meth}`to_dict` to a JSON string."""
        return json.dumps(self.to_dict(), indent=indent) + "\n"


# --- extraction -------------------------------------------------------------


def _resolve_date() -> str:
    """The man page date, as `YYYY-MM-DD`.

    Pinned by `SOURCE_DATE_EPOCH` in a reproducible build, see
    {func}`~click_extra.version_facts.build_moment`.
    """
    return build_moment().strftime("%Y-%m-%d")


def _distribution_names(ctx: Context) -> tuple[str, ...]:
    """Candidate distribution names to probe for version and author metadata."""
    root = ctx.find_root().info_name or ""
    return tuple(dict.fromkeys((root, root.replace("-", "_"), root.replace("_", "-"))))


def _resolve_distribution_metadata(ctx: Context) -> tuple[str | None, str | None]:
    """The `(version, authors)` pair of the distribution behind the program.

    Resolves the distribution once from the root program name (see
    {func}`_distribution_names`) and reads both off its metadata: the version
    for the `.TH` header, and the author(s) through the shared
    {func}`click_extra.version_facts.resolve_author`, so a man page and `--version`
    report the same author string (`Author` / `Maintainer` / email display
    name, in that order). Both are `None` when no installed distribution answers
    to the name. Pass `version=` and `authors=` to {func}`render_manpage` to
    override them.
    """
    # Deferred import: keeps importlib.metadata off the startup path of every CLI.
    from importlib import metadata

    name = resolve_distribution(_distribution_names(ctx))
    if name is None:
        return None, None
    return metadata.version(name), resolve_author(metadata.metadata(name))


def _fill_overrides(
    ctx: Context,
    *,
    version: str | None = None,
    date: str | None = None,
    manual: str | None = None,
    authors: str | None = None,
    copyright: str | None = None,
) -> dict[str, str | None]:
    """Fill the header fields left at `None` with what the environment knows.

    `version` and `authors` come from the distribution metadata, read in one
    lookup, and `date` from {func}`_resolve_date`. `manual` and `copyright`
    have no source to fall back on and pass through as given. The result holds
    all five, keyed by the name {func}`extract_command_doc` takes them under, so
    a tree walk resolves them once and extracts every page from the same set.
    """
    if version is None or authors is None:
        resolved_version, resolved_authors = _resolve_distribution_metadata(ctx)
        if version is None:
            version = resolved_version
        if authors is None:
            authors = resolved_authors
    if date is None:
        date = _resolve_date()
    return {
        "version": version,
        "date": date,
        "manual": manual,
        "authors": authors,
        "copyright": copyright,
    }


def _resolve_files(command: Command, ctx: Context) -> tuple[str, ...]:
    """FILES entries from the command's `--config` search pattern, if any.

    The pattern is the portable, home-relative one
    {meth}`~click_extra.config.option.ConfigOption.render_default` draws. The
    help screen collapses an inherited format set down to its folder, which a
    FILES section does not want: it exists to name the files the command reads,
    and roff has the room to print them.
    """
    config_option = search_params(command.params, ConfigOption)
    if config_option is None:
        return ()
    try:
        default = config_option.render_default(ctx)
    # FILES is an optional section: any failure resolving the search pattern
    # (app-dir lookup errors, …) just drops it silently.
    except Exception:  # noqa: BLE001
        return ()
    if not default or default in ("disabled", "None"):
        return ()
    return (str(default),)


def _range_and_default(
    param: Parameter,
    ctx: Context,
) -> tuple[str | None, str | None]:
    """The `(range, default)` texts that the help screen of `ctx` shows for an option.

    Click shows a function as `(dynamic)`, and any other callable, like
    `date.today`, as its `repr()`. That one can hold a memory address, which
    changes on each run, so an export writes `(dynamic)` for both. A callable that
    is the value of a flag keeps its `repr()`: no run calls it.
    """
    if not isinstance(param, click.Option):
        return None, None
    extra = param.get_help_extra(ctx)
    default = extra.get("default")
    declared = param.get_default(ctx, call=False)
    if (
        callable(declared)
        and declared is not param.flag_value
        and default == repr(declared)
    ):
        default = _("(dynamic)")
    return extra.get("range"), default


def _option_item(param: Parameter, ctx: Context) -> DocOptionItem:
    """Build a {class}`DocOptionItem` from a single Click option.

    The metavar follows {func}`~click_extra.param_tools.option_value_kind`: a flag
    or counter takes no value (no metavar), an optional-value option renders the
    attached `[=METAVAR]` form, and a regular option a space-separated metavar.
    The choices are spelled by {func}`~click_extra.param_tools.choice_values`, so
    an `Enum` member reads the way Click completes it.
    """
    kind = option_value_kind(param)
    value_range, default = _range_and_default(param, ctx)
    return DocOptionItem(
        names=param_spellings(param),
        metavar=None if kind == "flag" else param.make_metavar(ctx=ctx),
        help=resolve_param_help(param, ctx),
        required=param.required,
        optional_value=kind == "optional",
        choices=choice_values(param.type),
        range=value_range,
        default=default,
    )


def _build_option_groups(
    command: Command,
    ctx: Context,
    option_items: list[tuple[Parameter, DocOptionItem]],
) -> tuple[DocOptionGroup, ...]:
    """Partition extracted options into man-page OPTIONS subsections.

    Cloup commands expose explicit option groups: each visible one becomes a
    titled {class}`DocOptionGroup` (a roff `.SS`), with the ungrouped
    remainder gathered under Cloup's default-group title, mirroring the
    `--help` screen. The sections are ordered by
    {meth}`click_extra.commands.Command.split_option_groups`, so the ungrouped
    remainder sits between the groups a CLI author declared and the ones Click
    Extra injects. A command with no option group at all collapses to a single
    untitled group, rendered as a flat list.

    Group membership is matched by option identity, not name: Click Extra's
    `--config` / `--no-config` pair shares the `config` destination name,
    so a name-keyed lookup would drop one of them. The ungrouped remainder is
    read off `option_items` rather than off the default group, whose `--help`
    Click rebuilds on every call and would never match by identity.
    """
    items_by_id = {id(param): item for param, item in option_items}

    def build(groups: Sequence[Any]) -> list[DocOptionGroup]:
        built: list[DocOptionGroup] = []
        for group in groups:
            if group.hidden:
                continue
            members = tuple(
                items_by_id[id(opt)] for opt in group.options if id(opt) in items_by_id
            )
            if members:
                built.append(
                    DocOptionGroup(options=members, title=group.title, help=group.help)
                )
        return built

    if isinstance(command, OptionGroupMixin) and command.option_groups:
        own_groups, extra_groups = split_option_groups(command)
        claimed = {id(opt) for group in command.option_groups for opt in group.options}
        ungrouped = tuple(
            item for param, item in option_items if id(param) not in claimed
        )

        before = build(own_groups)
        after = build(extra_groups)
        if before or after:
            middle: list[DocOptionGroup] = []
            if ungrouped:
                title = command.get_default_option_group(
                    ctx,
                    is_the_only_visible_option_group=not before,
                ).title
                middle.append(DocOptionGroup(options=ungrouped, title=title))
            return (*before, *middle, *after)
        return (DocOptionGroup(options=ungrouped),) if ungrouped else ()

    items = tuple(item for _, item in option_items)
    return (DocOptionGroup(options=items),) if items else ()


def extract_command_doc(
    command: Command,
    ctx: Context,
    *,
    version: str | None = None,
    date: str | None = None,
    manual: str | None = None,
    authors: str | None = None,
    copyright: str | None = None,
) -> CommandDoc:
    """Build a {class}`CommandDoc` from a Click command and its context.

    The context must have been created for `command` (for example via
    {meth}`click.Command.make_context` with `resilient_parsing=True`), so
    that auto-generated environment-variable prefixes resolve correctly.

    A `version`, `date` or `authors` left at `None` is resolved from the
    distribution metadata and the build moment, see `_fill_overrides`.
    """
    overrides = _fill_overrides(
        ctx,
        version=version,
        date=date,
        manual=manual,
        authors=authors,
        copyright=copyright,
    )
    return _build_command_doc(command, ctx, overrides)


def _build_command_doc(
    command: Command,
    ctx: Context,
    overrides: Mapping[str, str | None],
) -> CommandDoc:
    """Extract `command` into a {class}`CommandDoc`, every header field settled.

    The extraction half of {func}`extract_command_doc`: `overrides` carries the
    five header fields as `_fill_overrides` leaves them, so a tree walk resolves
    the distribution metadata once and extracts each of its pages through here.

    `ctx` is the current context of the whole extraction, as it is when `--help`
    runs. The default of `--config` names the folder of the CLI it finds there, and
    `wrap` exports a CLI while its own context is the current one.
    """
    operands: list[tuple[str, str]] = []
    # Keyed by variable name, so a variable two options share (the `--config` /
    # `--no-config` pair) is listed once, under the first of them.
    environment: dict[str, str] = {}
    option_items: list[tuple[Parameter, DocOptionItem]] = []

    with ctx.scope(cleanup=False):
        for param in iter_params_for_display(command, ctx):
            if getattr(param, "hidden", False):
                continue

            if isinstance(param, click.Argument):
                operands.append((
                    param.make_metavar(ctx=ctx),
                    resolve_param_help(param, ctx) or "",
                ))
                continue

            item = _option_item(param, ctx)
            option_items.append((param, item))
            for var in param_envvar_ids(param, ctx):
                environment.setdefault(var, item.help or "")

        subcommands = tuple(
            DocSubcommand(
                name=name,
                short_help=full_short_help(sub),
                aliases=tuple(getattr(sub, "aliases", None) or ()),
            )
            for name, sub in iter_subcommands(command, ctx)
        )

        return CommandDoc(
            name=ctx.command_path,
            short_help=full_short_help(command),
            synopsis_pieces=tuple(command.collect_usage_pieces(ctx)),
            description=command.help or "",
            operands=tuple(operands),
            option_groups=_build_option_groups(command, ctx, option_items),
            subcommands=subcommands,
            environment=tuple(environment.items()),
            examples=normalize_examples(getattr(command, "examples", None)),
            files=_resolve_files(command, ctx),
            version=overrides["version"],
            date=overrides["date"] or "",
            manual=overrides["manual"],
            authors=overrides["authors"],
            copyright=overrides["copyright"],
        )


def iter_command_contexts(
    command: Command,
    prog_name: str | None = None,
) -> Iterator[tuple[tuple[str, ...], Command, Context]]:
    """Walk a command tree, yielding `(path, command, context)` for each visible one.

    Subcommands are discovered dynamically, through
    {func}`~click_extra.param_tools.iter_subcommand_contexts`, so
    dynamically-registered commands are included, each under the name its parent
    registered it with rather than its own `name`. Hidden commands are skipped.
    Each context is built with `resilient_parsing=True` to avoid triggering
    required-argument errors, prompts, or eager-option side effects.
    """

    def walk(
        cmd: Command, ctx: Context, path: tuple[str, ...]
    ) -> Iterator[tuple[tuple[str, ...], Command, Context]]:
        yield path, cmd, ctx
        for sub_name, sub, sub_ctx in iter_subcommand_contexts(cmd, ctx):
            yield from walk(sub, sub_ctx, (*path, sub_name))

    info_name = prog_name or command.name or ""
    yield from walk(command, make_resilient_context(command, info_name), (info_name,))


def iter_command_docs(
    command: Command,
    prog_name: str | None = None,
    **overrides: str | None,
) -> Iterator[tuple[tuple[str, ...], CommandDoc]]:
    """Extract every visible command of a tree, yielding `(path, doc)` pairs.

    Walks the tree with {func}`iter_command_contexts` and extracts each command
    into a {class}`CommandDoc`. The header fields the keyword overrides leave
    unset (`version`, `date`, `authors`) are resolved once, from the root
    context, and shared by every page: the pages of one tree name the same
    program, so they look the same distribution up.
    """
    settled: dict[str, str | None] | None = None
    for path, cmd, ctx in iter_command_contexts(command, prog_name):
        if settled is None:
            settled = _fill_overrides(ctx, **overrides)
        yield path, _build_command_doc(cmd, ctx, settled)


def render_manpage(
    command: Command,
    prog_name: str | None = None,
    ctx: Context | None = None,
    **overrides: str | None,
) -> str:
    """Render a single command's man page as a roff string.

    Reuses `ctx` when given (like the live invocation context), otherwise
    builds a throwaway one with `resilient_parsing=True`. Keyword overrides
    (`version`, `date`, `manual`, `authors`, `copyright`) are passed
    through to {func}`~click_extra.command_doc.extract_command_doc`.
    """
    if ctx is None:
        ctx = make_resilient_context(command, prog_name)
    return extract_command_doc(command, ctx, **overrides).to_roff()


def render_manpages(
    command: Command,
    prog_name: str | None = None,
    **overrides: str | None,
) -> dict[str, str]:
    """Render the whole command tree, one man page per (sub)command.

    Returns an ordered mapping of `{filename: roff}` where each filename is
    the command path joined by hyphens plus the section suffix (like
    `weather-forecast.1`).
    """
    return {
        f"{'-'.join(path)}.{page.section}": page.to_roff()
        for path, page in iter_command_docs(command, prog_name, **overrides)
    }


def write_manpages(
    command: Command,
    target_dir: str | Path,
    prog_name: str | None = None,
    **overrides: str | None,
) -> list[Path]:
    """Render the command tree and write each man page into `target_dir`.

    Creates `target_dir` if missing. Returns the list of written paths.
    """
    target = Path(target_dir)
    target.mkdir(parents=True, exist_ok=True)
    written: list[Path] = []
    for filename, roff in render_manpages(command, prog_name, **overrides).items():
        path = target / filename
        path.write_text(roff, encoding="UTF-8")
        written.append(path)
    return written


def install_manpages(
    command: Command,
    prog_name: str | None = None,
    **overrides: str | None,
) -> list[Path]:
    """Write the command tree's man pages where `man` can find them.

    Targets `$XDG_DATA_HOME/man/man1` when that variable is set, else
    `~/.local/share/man/man1`, expanded against the `HOME` in force at the call.
    Returns the written paths.

    The environment is read here rather than at import time, through
    {func}`~click_extra.carapace.xdg_dir`, so a caller that sets `XDG_DATA_HOME`
    or `HOME` for one invocation (a test, a packaging script staging into a build
    root) is honored. This mirrors
    {func}`~click_extra.carapace.install_carapace_spec`, whose spec directory
    resolves the same way.
    """
    target = xdg_dir("XDG_DATA_HOME", _MAN_INSTALL_DIR, "man", "man1")
    return write_manpages(command, target, prog_name, **overrides)


class HelpFormat(StrEnum):
    """The formats {func}`render_help` renders.

    The value is the spelling `--help-format` takes. Members are ordered
    alphabetically, which is also the order `--help-format` advertises them in.
    Adding a format is a member here, a description in
    {data}`~click_extra.command_doc.HELP_FORMATS` and a branch in
    {func}`render_help`: no new flag, no wider help screen. See
    {doc}`/man-page` for what each one is good for.

    A member prints, compares, hashes and sorts as its value, so a plain string
    keeps working wherever a format is expected.
    """

    CARAPACE = "carapace"
    JSON = "json"
    JSON_FULL = "json-full"
    MAN = "man"
    MARKDOWN = "markdown"
    MARKDOWN_FULL = "markdown-full"


HELP_FORMATS: dict[HelpFormat, str] = {
    HelpFormat.CARAPACE: (
        "Carapace completion spec (YAML). Doubles as a command-and-flag tree, "
        "and is the shape `carapace` itself consumes. Needs the `carapace` extra."
    ),
    HelpFormat.JSON: (
        "This command as a JSON object: usage, description, arguments, options "
        "grouped as the help screen groups them, environment variables, files, "
        "exit codes, and its direct subcommands by name."
    ),
    HelpFormat.JSON_FULL: (
        "Every command of the tree as JSON, under a `commands` array, each entry "
        "in the `json` shape."
    ),
    HelpFormat.MAN: (
        "This command as a man page: the roff source a packager installs, which "
        "`--man` typesets for reading."
    ),
    HelpFormat.MARKDOWN: "This command as a Markdown document, one section per topic.",
    HelpFormat.MARKDOWN_FULL: (
        "Every command of the tree as one Markdown document, in tree order."
    ),
}
"""Each {class}`HelpFormat`, mapped to its one-line description.

```{note}
The distinction the plain and `-full` variants draw is progressive disclosure.
A plain render describes one command and names its children, so a reader (a
tool or an agent, typically) descends one level at a time instead of pulling a
whole tree into a context window to answer a question about one leaf. The
`-full` variants exist for the opposite job: generating documentation, or
diffing a CLI's whole surface between two releases.
```
"""

INSTALLABLE_FORMATS: frozenset[HelpFormat] = frozenset({
    HelpFormat.CARAPACE,
    HelpFormat.MAN,
})
"""The formats with a canonical place on disk their consumer reads them from.

A man page under a `man` directory, a Carapace spec under Carapace's. These are
the two renderings that are *installed* rather than read, which is what lets
`click-extra wrap` offer them a destination (`--output-dir`, `--install`) and
refuse one to the others. A JSON or Markdown document has no such place: nothing
goes looking for it, so stdout and a shell redirection are the whole story.
"""


def render_help(
    command: Command,
    help_format: HelpFormat | str,
    prog_name: str | None = None,
    ctx: Context | None = None,
    **overrides: str | None,
) -> str:
    """Render *command* in one of the {class}`HelpFormat` formats.

    Reuses `ctx` when given (like the live invocation context), otherwise builds
    a throwaway one with `resilient_parsing=True`, exactly like
    {func}`render_manpage`. Keyword overrides are passed through to
    {func}`~click_extra.command_doc.extract_command_doc`, and ignored by the
    `carapace` format, which carries no version or authorship of its own.

    :raises ValueError: on an unknown format, listing the known ones.
    """
    try:
        help_format = HelpFormat(help_format)
    except ValueError:
        known = ", ".join(map(str, HelpFormat))
        msg = f"Unknown help format {help_format!r}. Pick one of: {known}."
        raise ValueError(msg) from None

    if help_format is HelpFormat.CARAPACE:
        # A spec is keyed on the binary name a shell completes, never on the
        # invocation a synopsis line prints, so narrow `prog_name` to its last
        # word: a spec named after `python -m meteo` binds to nothing, and does
        # so silently. A passed name beats the command's own, as in
        # `target_prog_name()`.
        return dump_carapace_spec(
            command,
            prog_name=prog_name.split()[-1] if prog_name else command.name,
        )

    if help_format is HelpFormat.JSON_FULL:
        pages = iter_command_docs(command, prog_name, **overrides)
        commands = [page.to_dict() for _path, page in pages]
        return json.dumps({"commands": commands}, indent=2) + "\n"
    if help_format is HelpFormat.MARKDOWN_FULL:
        pages = iter_command_docs(command, prog_name, **overrides)
        return "\n".join(page.to_markdown() for _path, page in pages)

    if ctx is None:
        ctx = make_resilient_context(command, prog_name)
    page = extract_command_doc(command, ctx, **overrides)
    if help_format is HelpFormat.MAN:
        return page.to_roff()
    if help_format is HelpFormat.JSON:
        return page.to_json()
    return page.to_markdown()


MAN_TYPESETTERS: dict[str, tuple[tuple[str, ...], ...]] = {
    "terminal": (
        ("groff", "-man", "-Tutf8", "-rLL={width}n", "-P-c"),
        ("mandoc", "-Tutf8", "-Owidth={width}"),
    ),
    "html": (
        ("mandoc", "-Thtml"),
        ("groff", "-Thtml", "-mandoc"),
    ),
}
"""The programs typesetting roff, keyed by what they render it to, best first.

Each entry is a command line: the program, then its arguments, where `{width}`
stands for the line length in columns. Both modes run the same two programs.
`groff` is the GNU implementation found nearly everywhere a man page is;
`mandoc` covers the BSDs and Alpine, which ship it instead.

- `terminal`: the text {func}`format_manpage` sends to the pager for `--man`,
  read on stdin.
- `html`: the page {mod}`click_extra.sphinx.manpages` publishes beside each man
  page, read from a file. `mandoc` comes first there: its HTML gives every
  section and option a semantic `id` anchor (`#NAME`, `#SYNOPSIS`,
  `#config`...), which prose can deep-link to.

```{note}
`-P-c` hands `-c` down to `grotty`, groff's terminal driver, pinning the
emphasis it produces to the character-backspace pairs {func}`strip_overstrike`
removes, and {func}`read_manpage` with it under `--accessible`. Left to its own
default a `grotty` recent enough writes SGR escape sequences instead, which
that function cannot see: the manual then reaches a screen reader with its
emphasis intact, and loses it altogether once the output is not a terminal and
the codes are stripped as color. `mandoc` needs no counterpart: it overstrikes
already.
```

```{note}
The `man` binary is deliberately not in this list, even though it is the tool
being imitated. Reading roff from stdin is where the implementations diverge:
GNU `man` takes `-l -`, while the BSD one wants a real file path. Driving the
typesetter directly sidesteps a portability problem that buys nothing, since
paging is handled here anyway.
```
"""


def find_typesetters(mode: str, **fields: object) -> Iterator[list[str]]:
    """Yield the command line of each typesetter installed for `mode`, best first.

    Probes `PATH` for each program of {data}`MAN_TYPESETTERS` and skips the
    absent ones. Each command line starts with the program's resolved path,
    and its arguments are filled from `fields`, like `width`.

    :param mode: the {data}`MAN_TYPESETTERS` key naming the output, `terminal`
        or `html`.
    """
    for program, *arguments in MAN_TYPESETTERS[mode]:
        executable = shutil.which(program)
        if executable:
            yield [executable, *(argument.format(**fields) for argument in arguments)]


def run_typesetter(
    argv: Sequence[str],
    roff: str | None = None,
    *,
    timeout: float | None = None,
) -> str:
    """Run a typesetter and return what it wrote to `stdout`.

    The output is read as UTF-8, the encoding `groff` and `mandoc` write in
    whatever the locale of the platform.

    :param argv: the command line, as {func}`find_typesetters` yields it.
    :param roff: the man page source, sent on `stdin`. `None` sends nothing, for
        a command line naming the file to read.
    :param timeout: seconds the typesetter gets before it is stopped.
    :raises subprocess.SubprocessError: the typesetter exits with an error or
        outlives `timeout`.
    :raises OSError: the typesetter cannot start.
    """
    # Deferred import: keeps subprocess off the startup path of every CLI.
    import subprocess

    return subprocess.run(
        argv,
        input=roff,
        capture_output=True,
        encoding="UTF-8",
        check=True,
        timeout=timeout,
    ).stdout


def format_manpage(roff: str, width: int | None = None) -> str | None:
    """Typeset *roff* into readable terminal text, or `None` if nothing can.

    Tries each `terminal` typesetter of
    {data}`~click_extra.command_doc.MAN_TYPESETTERS` in turn and returns the
    output of the first that succeeds. Returns `None` when none of them is
    installed, which the caller is expected to degrade on rather than fail: a
    CLI that cannot find a typesetter is a CLI running somewhere that never had
    man pages to begin with (Windows, a slim container), and that is no reason
    for `--man` to error.

    :param roff: the man page source, as {meth}`CommandDoc.to_roff` renders it.
    :param width: line length in columns. Defaults to the terminal's own, so the
        result matches what `man` would have produced in the same window.
    """
    # Deferred import: keeps subprocess off the startup path of every CLI.
    import subprocess

    if width is None:
        width = shutil.get_terminal_size().columns
    for argv in find_typesetters("terminal", width=width):
        try:
            output = run_typesetter(argv, roff)
        except (subprocess.SubprocessError, OSError):
            continue
        if output.strip():
            return output
    return None


def strip_overstrike(text: str) -> str:
    r"""Remove the character-backspace pairs a roff typesetter emits for emphasis.

    A bold `N` is written `N\x08N` and an underlined one `_\x08N`, a convention
    inherited from line printers that a pager still renders as bold and underline
    today. Dropping the pair's first half leaves the plain character.

    The terminal-text counterpart of {func}`~click_extra.ansi.strip_ansi`.
    """
    return re.sub(r".\x08", "", text)


def read_manpage(command: Command, ctx: Context | None = None) -> None:
    r"""Typeset a command's manual and send it to the pager.

    The reading counterpart of `--help-format man`, which emits the roff source
    a packager installs. Falls back to printing that source, with a warning
    naming what to install, when no typesetter is available: something on screen
    beats an error, and the source still carries every word of the manual.

    Under `--accessible` the emphasis is stripped and the pager bypassed
    ({func}`~click_extra.accessibility.echo_via_pager` streams instead). Both
    matter to the same reader: a pager is a cursor-driven takeover, and
    overstrike is worse than the ANSI codes accessible mode already removes,
    since a screen reader voices `N\x08NA\x08AM\x08ME\x08E` rather than
    skipping it.
    """
    roff = render_manpage(command, ctx=ctx)
    typeset = format_manpage(roff)
    if typeset is None:
        logger.warning(
            "No man page typesetter found (tried %s): printing the roff source "
            "instead. Install one to read the manual, or ask for the source on "
            "purpose with --help-format man.",
            ", ".join(program for program, *_ in MAN_TYPESETTERS["terminal"]),
        )
        click.echo(roff)
        return

    active_ctx = click.get_current_context(silent=True)
    if active_ctx is not None and context.get(active_ctx, context.ACCESSIBLE, False):
        typeset = strip_overstrike(typeset)
    echo_via_pager(typeset)


class ManOption(ExtraOption):
    """A pre-configured `--man` flag that typesets the command's manual, pages
    it, and exits.

    Eager and value-less, like {class}`~click_extra.show_params.ShowParamsOption`.
    Part of the default option set injected by
    {func}`~click_extra.commands.default_params`, so every `@command`
    and `@group` exposes it. Use
    {func}`@man_option <click_extra.decorators.man_option>` to add it to a plain
    Click CLI.

    ```{note}
    The flag is named `--man`, not `--show-man` or `--man-page`.

    In the POSIX, GNU and BSD traditions a program does not emit its own man
    page through a flag: the page is a separate file read with `man <prog>`,
    either hand-written (BSD `mdoc`) or generated at build time from
    `--help` output (GNU `help2man`). Click Extra already covers that
    build-time path with {func}`~click_extra.command_doc.write_manpages`, its
    `help2man` equivalent.

    The one ecosystem that exposes a *runtime* flag is Perl's `Pod::Usage`,
    whose convention is `--help` for the brief usage and bare `--man` for
    the full manual. `--man` also lines up with the neighbouring `--help`
    and `--version` informational flags, which use bare nouns with no
    `show-` prefix. `--show-man` and `--man-page` have no precedent
    outside Click Extra.
    ```

    ```{note}
    That Perl convention is about *reading* a manual, so the flag typesets the
    page and sends it to the pager, the way `man` itself does. The roff source a
    build step ships is `--help-format man`, beside every other artifact this
    module renders. The two are one question apart: do you want to read the
    manual, or to ship it?
    ```
    """

    def __init__(
        self,
        param_decls: Sequence[str] | None = None,
        *,
        is_flag: bool = True,
        expose_value: bool = False,
        is_eager: bool = True,
        help: str = _("Read the command's manual page and exit."),
        **kwargs: Any,
    ) -> None:
        if not param_decls:
            param_decls = ("--man",)
        kwargs.setdefault("callback", self.print_man)
        super().__init__(
            param_decls,
            is_flag=is_flag,
            expose_value=expose_value,
            is_eager=is_eager,
            help=help,
            **kwargs,
        )

    def print_man(self, ctx: Context, param: Parameter, value: bool) -> None:
        """Typeset the invoked command's manual, page it, then exit."""
        if not value or ctx.resilient_parsing:
            return
        read_manpage(ctx.command, ctx=ctx)
        ctx.exit()


class HelpFormatOption(ExtraOption):
    """A pre-configured `--help-format` option printing the command in one of the
    {class}`HelpFormat` formats and exiting.

    Eager and value-taking, unlike its `--man` neighbour. That bare flag
    typesets the same page and sends it to the pager, where `--help-format man`
    prints its roff source. It stays a flag of its own because a runtime manual
    flag has its own tradition (see {class}`ManOption`).

    ```{note}
    One option carrying a format, rather than one flag per format. A CLI's
    option list is the most expensive real estate in its help screen, and every
    reader pays for it whether or not they will ever export anything: a family
    of `--help-json`, `--help-markdown` and `--help-carapace` flags would widen
    the label column of every screen, forever, one line per format anyone ever
    adds. Here a new format costs a {class}`HelpFormat` member and nothing
    on screen.
    ```

    ```{note}
    The rendered output is deliberately colorless whatever `--color` says.
    Every format here is meant to be piped into something (a file, a parser, a
    model), and ANSI escapes in a JSON string or a Markdown fence are noise to
    all of them. `--help` remains the colorized human view.
    ```
    """

    def __init__(
        self,
        param_decls: Sequence[str] | None = None,
        *,
        expose_value: bool = False,
        is_eager: bool = True,
        help: str = _("Render the command in the given format and exit."),
        **kwargs: Any,
    ) -> None:
        if not param_decls:
            param_decls = ("--help-format",)
        kwargs.setdefault("callback", self.print_help_format)
        kwargs.setdefault("type", EnumChoice(HelpFormat))
        super().__init__(
            param_decls,
            expose_value=expose_value,
            is_eager=is_eager,
            help=help,
            **kwargs,
        )

    def print_help_format(
        self,
        ctx: Context,
        param: Parameter,
        value: HelpFormat | None,
    ) -> None:
        """Render the invoked command in the requested format, then exit."""
        if not value or ctx.resilient_parsing:
            return
        click.echo(render_help(ctx.command, value, ctx=ctx), color=False)
        ctx.exit()
