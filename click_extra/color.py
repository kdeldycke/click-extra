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
"""Resolve whether terminal output should be colored.

Owns the `--color[=WHEN]` and `--no-color` options, the color environment
variables (`NO_COLOR`, `FORCE_COLOR`, `CLICOLOR`, and friends), the tri-state
WHEN resolution the live displays share, and the detection of what the terminal
can render: a dumb `TERM`, and a dark or light background. The actual styling
lives elsewhere: {mod}`click_extra.styling` (the `Style` primitive),
{mod}`click_extra.theme` (palettes), and {mod}`click_extra.highlight` (help-screen
rendering).
"""

from __future__ import annotations

import os
import re
import select
import sys
from contextlib import contextmanager
from enum import StrEnum
from functools import partial
from gettext import gettext as _

import click
from click._utils import FLAG_NEEDS_VALUE
from click.core import ParameterSource

from . import context
from ._utils import AUTO, parse_bool
from .envvar import machine_envvars_apply, temporary_env
from .parameters import ExtraOption
from .styling import _relative_luminance

TYPE_CHECKING = False
if TYPE_CHECKING:
    from collections import defaultdict
    from collections.abc import Callable, Generator, Sequence
    from typing import IO, Any, ClassVar, Literal, TypeAlias

    from click.parser import _OptionParser

    TWhen: TypeAlias = Literal["auto", "always", "never"]
    """One of the values of {data}`~click_extra.color.WHEN`."""


COLOR_ENVVARS: dict[str, bool] = {
    # Colors.
    "COLOR": True,
    "COLORS": True,
    "CLICOLOR": True,
    "CLICOLORS": True,
    "FORCE_COLOR": True,
    "FORCE_COLORS": True,
    "CLICOLOR_FORCE": True,
    "CLICOLORS_FORCE": True,
    # No colors.
    "NOCOLOR": False,
    "NOCOLORS": False,
    "NO_COLOR": False,
    "NO_COLORS": False,
    # LLM agents have no use for ANSI codes.
    "LLM": False,
}
"""Environment variables recognized as flags to switch color rendering on or off.

The key is the name of the variable, and the boolean the direction its convention
leans: `True` for a variable asking for color, `False` for one refusing it. Each value
is read by the convention of its variable, not as a plain boolean: see
{func}`resolve_color_env`.

Source:

- https://github.com/pallets/click/issues/558
- https://github.com/pallets/click/issues/1090
- https://github.com/pallets/click/issues/1498
- https://github.com/pallets/click/issues/3022
- https://blog.codemine.be/posts/2026/20260222-be-quiet/
"""


_NO_COLOR_ENVVARS = frozenset({"NO_COLOR", "NO_COLORS", "NOCOLOR", "NOCOLORS"})
"""Spellings of the [NO_COLOR](https://no-color.org) variable."""


_FORCE_COLOR_ENVVARS = frozenset({"FORCE_COLOR", "FORCE_COLORS"})
"""Spellings of the [FORCE_COLOR](https://force-color.org) variable."""


_CLICOLOR_ENVVARS = frozenset({"CLICOLOR", "CLICOLORS"})
"""Spellings of the [CLICOLOR](https://bixense.com/clicolors/) variable."""


_CLICOLOR_FORCE_ENVVARS = frozenset({"CLICOLOR_FORCE", "CLICOLORS_FORCE"})
"""Spellings of the [CLICOLOR_FORCE](https://bixense.com/clicolors/) variable."""


_COLOR_DISABLING_ENVVARS = tuple(
    name for name, enables in COLOR_ENVVARS.items() if not enables
)
"""The {data}`COLOR_ENVVARS` that refuse color."""


_FORCED_COLOR_ENV = {"FORCE_COLOR": "1", "COLORTERM": "truecolor"}
"""Variables that make a program print its colors into a pipe, at full depth.

They need every {data}`_COLOR_DISABLING_ENVVARS` removed. {func}`forced_color` sets
them for this process, and
{func}`~click_extra.capture.screenshot.capture_environment` for the command of a
capture alone.
"""


WHEN: tuple[TWhen, ...] = (AUTO, "always", "never")
"""GNU-canonical tri-state saying when a terminal feature is used.

`auto` decides from the terminal, `always` uses the feature on any stream, and
`never` leaves it off. The values of `--color=<WHEN>`, where the feature is ANSI
color, and of the `live` argument of {class}`~click_extra.spinner.Spinner` and
{class}`~click_extra.trail.OperationTrail`, where it is an animation. See
[GNU coreutils](https://www.gnu.org/software/coreutils/manual/html_node/General-output-formatting.html)
and [this discussion](https://news.ycombinator.com/item?id=36102377).
"""


_WHEN_TO_TRISTATE: dict[str, bool | None] = {
    AUTO: None,
    "always": True,
    "never": False,
}
"""Map each {data}`~click_extra.color.WHEN` choice to the `ctx.color` value it produces.

`None` lets Click auto-detect colorization from the output stream's TTY status,
`True` keeps ANSI codes, `False` strips them.
"""


COLOR_WHEN_ALIASES: dict[str, str] = {
    # `always` synonyms.
    "yes": "always",
    "force": "always",
    # `never` synonyms.
    "no": "never",
    "none": "never",
    # `auto` synonyms.
    "tty": AUTO,
    "if-tty": AUTO,
}
"""GNU coreutils synonyms accepted as hidden aliases for each
{data}`~click_extra.color.WHEN` value.

GNU `ls` accepts `yes`/`force` for `always`, `no`/`none` for `never`
and `tty`/`if-tty` for `auto`, alongside the three canonical spellings (see
{data}`~click_extra.color.WHEN`). Click Extra mirrors that leniency but keeps the
synonyms out of `--help` output, error messages and shell completion, which only
ever advertise {data}`~click_extra.color.WHEN`.
"""


_COLOR_WHEN_LOOKUP: dict[str, str] = {
    **{when: when for when in WHEN},
    **COLOR_WHEN_ALIASES,
}
"""Lowercase-keyed map folding every accepted spelling to its canonical
{data}`~click_extra.color.WHEN` value.

Combines the identity mapping of the canonical values with
{data}`~click_extra.color.COLOR_WHEN_ALIASES`, for the case-insensitive lookup in
{meth}`ColorWhenChoice.convert`.
"""


def _color_envvar_vote(var: str, value: str) -> bool | None:
    """Read the value of one {data}`~click_extra.color.COLOR_ENVVARS` variable by its
    own convention.

    Returns `True` for color, `False` for no color, and `None` for no opinion. The
    conventions are listed in {func}`resolve_color_env`. A falsy value is one of
    the spellings {func}`~click_extra._utils.parse_bool` reads as false.
    """
    value = value.strip().lower()
    if not value:
        return None
    state = parse_bool(value)
    falsy = state is False
    if var in _NO_COLOR_ENVVARS:
        return False
    if var in _FORCE_COLOR_ENVVARS:
        return not falsy
    if var in _CLICOLOR_ENVVARS:
        return False if falsy else None
    if var in _CLICOLOR_FORCE_ENVVARS:
        return None if falsy else True
    if var == "LLM":
        return None if falsy else False
    when = _COLOR_WHEN_LOOKUP.get(value)
    if when is not None:
        return _WHEN_TO_TRISTATE[when]
    return state


COLOR_DISABLING_TERMS = frozenset({"dumb", "unknown"})
"""`TERM` values marking a terminal too limited for ANSI niceties.

A `dumb` or `unknown` terminal advertises neither SGR color nor the
cursor-control codes (carriage return, clear-line) an animation relies on, so both
Click Extra's color resolution ({func}`~click_extra.color.resolve_color_env`) and the
spinner's animation gating (`spinner._can_draw()`) treat these two values as a
hard opt-out. Both read them through {func}`is_dumb_terminal`, which keeps the
color and animation axes from drifting apart.

An *unset* `TERM` is deliberately excluded: it is common on legitimately
color-capable streams (subprocesses, some IDEs) where defaulting to off would be a
regression. This matches [Rich](https://github.com/Textualize/rich/blob/master/rich/console.py), which keys its
own dumb-terminal detection on the same two values and not on absence.
"""


def is_dumb_terminal() -> bool:
    """Whether `TERM` names a terminal in
    {data}`~click_extra.color.COLOR_DISABLING_TERMS`.

    Such a terminal renders neither color nor the cursor movements of an
    animation. Case does not matter, and an unset `TERM` is no dumb terminal.
    """
    return os.environ.get("TERM", "").lower() in COLOR_DISABLING_TERMS


def is_a_tty(stream: IO[str]) -> bool:
    """Whether `stream` reports itself as an interactive terminal.

    Probes `isatty` defensively through {func}`getattr`: not every stream object
    exposes the method (a bare buffer, an in-memory capture, a test double), and
    a plain `stream.isatty()` would raise there instead of answering "not a
    terminal".
    """
    isatty = getattr(stream, "isatty", None)
    return bool(isatty and isatty())


def resolve_color_env() -> bool | None:
    """Reconcile the recognized color environment variables into a tri-state.

    Reads every variable listed in {data}`~click_extra.color.COLOR_ENVVARS` by its
    own convention, and returns:

    - `True` if at least one variable asks for color. A variable asking for color
      wins over one refusing it, as in the reference code of
      [FORCE_COLOR](https://force-color.org).
    - `False` if variables only refuse color.
    - `None` if no variable casts a vote, which leaves the caller free to apply its
      own default (typically `auto`).

    An empty value never votes: both [NO_COLOR](https://no-color.org) and
    [FORCE_COLOR](https://force-color.org) treat it as unset. Each family then follows
    its convention:

    - `NO_COLOR` refuses color whatever its value, `0` and `false` included. It never
      asks for color.
    - `FORCE_COLOR` asks for color, except for `0`, `false`, `no` and `off`, which
      refuse it, as Node.js tools read them.
    - [`CLICOLOR`](https://bixense.com/clicolors/) refuses color when falsy. Any other
      value only allows color on a terminal, which is the `auto` default: it casts no
      vote.
    - [`CLICOLOR_FORCE`](https://bixense.com/clicolors/) asks for color unless it is
      falsy, which casts no vote.
    - `LLM` refuses color unless it is falsy, which casts no vote: it marks an AI
      agent, not a color preference.
    - `COLOR` takes the words of `--color` (see {data}`~click_extra.color.WHEN` and
      {data}`~click_extra.color.COLOR_WHEN_ALIASES`) and booleans. Any other value
      casts no vote.

    The plural and unspaced spellings in {data}`~click_extra.color.COLOR_ENVVARS`
    follow the variable they spell.

    A `dumb` or `unknown` `TERM` (see
    {data}`~click_extra.color.COLOR_DISABLING_TERMS`) refuses color as well, so a
    terminal that cannot render ANSI is treated as color-off even when it reports
    as a TTY. A variable asking for color still wins over it.
    """
    votes = set()
    for var in COLOR_ENVVARS:
        value = os.environ.get(var)
        if value is not None:
            vote = _color_envvar_vote(var, value)
            if vote is not None:
                votes.add(vote)
    if is_dumb_terminal():
        votes.add(False)
    if not votes:
        return None
    return True in votes


@contextmanager
def forced_color() -> Generator[None, None, None]:
    """Force ANSI color while Click Extra captures CLI text for documentation.

    Click Extra renders CLI help and output into docs from both the MkDocs plugin
    ({mod}`click_extra.mkdocs`) and the Sphinx directives
    ({mod}`click_extra.sphinx.click`). During a build that output is a pipe, not a TTY,
    so the underlying renderers strip their escape codes. Two independent color systems
    have to be defeated:

    - Click's, gated by `should_strip_ansi` / `ctx.color` (what `click.echo` and
      the Click and Click Extra help formatters consult). Sphinx's runner additionally
      flips this one with `click.testing.CliRunner(color=True)`.
    - Rich's, gated by `rich.console.Console.is_terminal`, which ignores the above and
      reads `FORCE_COLOR` (https://force-color.org). This is the system `rich-click`
      uses, and `color=True` never reaches it.

    `FORCE_COLOR` is the only signal common to both systems (Rich reads it directly;
    Click Extra recognizes it through {data}`~click_extra.color.COLOR_ENVVARS`), so
    this sets it. It also clears the color-disabling variables Click Extra
    recognizes (`NO_COLOR`, `LLM`, …) so an opt-out in the build environment cannot
    suppress the rendering, and pins
    `COLORTERM=truecolor` so the branded 24-bit themes render at full depth instead of
    being quantized to the 256-color palette (see
    {func}`~click_extra.styling.supports_truecolor`). The previous environment is
    restored on exit, so the override never leaks beyond a single capture.

    This is for a CLI rendered in this process, from a single thread, as
    {func}`~click_extra.envvar.temporary_env` says. A command run in a process of its
    own takes the same variables from
    {func}`~click_extra.capture.screenshot.capture_environment`.
    """
    with temporary_env(_FORCED_COLOR_ENV, unset_vars=_COLOR_DISABLING_ENVVARS):
        yield


# --- Terminal background detection -------------------------------------------


class TerminalBackground(StrEnum):
    """Shade of the background of a terminal.

    What {func}`~click_extra.color.resolve_background` detects of the terminal a
    CLI runs in, and the chrome of a capture, which pictures a terminal: see
    {mod}`click_extra.capture.presets`. A capture tells the command it pictures
    which one it is drawn on through the same variables
    {func}`~click_extra.color.resolve_background` reads, see
    {data}`~click_extra.capture.screenshot.CAPTURE_TERMINAL_HINTS`, so a command
    run for a picture picks the palette its picture needs.

    A capture freezes the colors of the run it pictures, so its chrome has to
    answer to the palette that run was colored for. Neither direction survives
    the other: a screen colored for a dark terminal is unreadable on white, and
    click-extra's own `light` and `manpage` themes wash out on the dark chrome a
    renderer defaults to.

    A member is the string it names, so it also selects the built-in theme of
    the same name, and doubles as the `--background` choice of the capture
    commands.
    """

    DARK = "dark"
    """What a terminal, and this package's default theme, usually look like."""

    LIGHT = "light"
    """For a CLI rendered with a light-background theme."""


_DARK_COLORFGBG_INDICES: frozenset[int] = frozenset({0, 1, 2, 3, 4, 5, 6, 8})
"""ANSI palette indices that mark a *dark* `COLORFGBG` background field.

`COLORFGBG` carries `foreground;background` (sometimes
`foreground;default;background`) ANSI color indices, the background being the
last field. Indices 0–6 and 8 are the dim half of the standard 16-color palette
(black, the dim primaries, and bright black), so a background painted with one
of them reads as dark; every other index (7, 9–15: the light grays and bright
colors) reads as light.
"""


_OSC_BG_PATTERN = (
    rb"\]11;rgba?:([0-9a-fA-F]{1,4})/([0-9a-fA-F]{1,4})/([0-9a-fA-F]{1,4})"
)
"""Match an xterm OSC 11 background reply, capturing the R, G and B channels.

A terminal answers an OSC 11 query with `ESC ] 11 ; rgb:RRRR/GGGG/BBBB ST`
(some emit `rgba:`, 1–4 hex digits per channel, and either a BEL or `ESC \\`
terminator). The pattern is anchored on `]11;` and ignores the surrounding
escape bytes so a {func}`re.search` skips any leading type-ahead the terminal
echoed ahead of the reply.

Left uncompiled: the query is opt-in, so `re` compiles the pattern on first use
rather than every import paying for it.
"""


_PERCEIVED_LIGHTNESS_MIDPOINT: float = 50.0
"""CIE L* value splitting *dark* from *light* backgrounds, on a 0–100 scale.

A background whose perceived lightness (L*, derived from the WCAG relative
luminance returned by {func}`~click_extra.styling._relative_luminance`) falls
below this midpoint is classified as dark. L* is perceptually uniform, so the
midpoint sits at the visual middle gray (L* 50 ≈ `#777777`) rather than the
much lighter photometric midpoint a raw-luminance threshold would land on.
"""


_OSC_QUERY_TIMEOUT: float = 0.2
"""Seconds to wait for an OSC 11 reply before giving up.

Long enough to absorb an SSH round-trip, short enough that a terminal which
never answers (no OSC 11 support) does not noticeably stall startup. See
{func}`query_osc_background`.
"""


def _colorfgbg_background(value: str) -> TerminalBackground | None:
    """Classify a `COLORFGBG` value as a dark or light background.

    Reads the background index (the last `;`-separated field) and looks it up
    in {data}`_DARK_COLORFGBG_INDICES`. Returns `None` when that field is not
    an integer.
    """
    try:
        background_index = int(value.rsplit(";", maxsplit=1)[-1])
    except ValueError:
        return None
    if background_index in _DARK_COLORFGBG_INDICES:
        return TerminalBackground.DARK
    return TerminalBackground.LIGHT


def _parse_osc_rgb(response: bytes) -> tuple[int, int, int] | None:
    """Extract an `(r, g, b)` 8-bit tuple from a raw OSC 11 reply.

    Each channel carries 1–4 hex digits at an arbitrary bit depth
    (`rgb:1c1c/1c1c/1c1c` is 16-bit, `rgb:1c/1c/1c` 8-bit), so every channel
    is normalized to `[0, 255]` by its own width and mixed depths still
    resolve correctly. Returns `None` when the reply holds no recognizable
    color.
    """
    match = re.search(_OSC_BG_PATTERN, response)
    if match is None:
        return None
    r, g, b = (
        round(int(raw, 16) / (16 ** len(raw) - 1) * 255) for raw in match.groups()
    )
    rgb: tuple[int, int, int] = (r, g, b)
    return rgb


def _is_dark_rgb(rgb: tuple[int, int, int]) -> bool:
    """Whether an `(r, g, b)` background color reads as dark.

    Converts the WCAG relative luminance to CIE L* perceived lightness and
    compares it against {data}`_PERCEIVED_LIGHTNESS_MIDPOINT`.
    """
    luminance = _relative_luminance(rgb)
    # CIE L* from relative luminance Y on a 0–100 scale; the cube-root branch
    # holds above the small linear toe near black.
    lightness: float = (
        116 * luminance ** (1 / 3) - 16 if luminance > 0.008856 else 903.3 * luminance
    )
    return lightness < _PERCEIVED_LIGHTNESS_MIDPOINT


def query_osc_background(
    timeout: float = _OSC_QUERY_TIMEOUT,
) -> tuple[int, int, int] | None:
    """Ask the terminal for its background color with an xterm OSC 11 query.

    Writes `ESC ] 11 ; ? BEL` to the terminal and reads back its
    `rgb:RRRR/GGGG/BBBB` reply, returning the color as an 8-bit `(r, g, b)`
    tuple. Returns `None` whenever the query cannot run or the terminal stays
    silent:

    - on non-POSIX platforms, or when {mod}`termios` / {mod}`tty` are missing;
    - when stdin or stdout is not a terminal (piped, redirected, captured);
    - when no reply arrives within *timeout* seconds.

    ```{caution}
    The query reads stdin in cbreak mode. If the user has typed ahead, or
    another reader competes for stdin, those bytes may be consumed here or
    interleave with the reply (a leading run is harmless: the reply is
    located with a {func}`re.search`). The terminal mode is always
    restored through {func}`termios.tcsetattr`. Because of this contention,
    the query is *opt-in*: it runs only when a caller explicitly allows it
    (see {func}`~click_extra.color.resolve_background` and
    {class}`~click_extra.theme.ThemeOption`'s `query_background`).
    ```
    """
    # Deferred import: keeps extra_platforms off the startup path of every CLI.
    from extra_platforms import is_unix

    if not is_unix():
        return None
    try:
        # Deferred import: keeps the POSIX-only termios and tty off the startup
        # path of every CLI.
        import termios
        import tty
    except ImportError:
        return None

    stdin = sys.__stdin__
    stdout = sys.__stdout__
    if stdin is None or stdout is None:
        return None
    try:
        if not is_a_tty(stdin) or not is_a_tty(stdout):
            return None
        fd = stdin.fileno()
        old_attributes = termios.tcgetattr(fd)
    except (OSError, ValueError, termios.error):
        return None

    response = b""
    try:
        # TCSANOW, not setcbreak's TCSAFLUSH default, so a reply that already
        # landed (or harmless type-ahead) is not discarded before the read.
        tty.setcbreak(fd, termios.TCSANOW)
        stdout.write("\033]11;?\007")
        stdout.flush()
        while len(response) < 64:
            ready, _, _ = select.select([fd], [], [], timeout)
            if not ready:
                break
            chunk = os.read(fd, 32)
            if not chunk:
                break
            response += chunk
            if chunk.endswith(b"\007") or response.endswith(b"\033\\"):
                break
    except (OSError, termios.error):
        return None
    finally:
        # TCSANOW, not TCSADRAIN: draining waits for the terminal's output
        # buffer to flush, which blocks forever on a PTY whose master side is
        # not being read. Restoring the saved attributes does not need to wait
        # for that drain.
        termios.tcsetattr(fd, termios.TCSANOW, old_attributes)

    return _parse_osc_rgb(response)


def resolve_background(
    query_background: bool = False,
) -> TerminalBackground | None:
    """Detect whether the terminal has a dark or light background.

    Consults each signal in turn and returns the first that resolves, or
    `None` when none does (callers then keep their own default). Precedence,
    highest first:

    #. `CLITHEME` — the [cli-theme](https://wiki.tau.garden/cli-theme)
       convention. A `dark` or `light` value (optionally suffixed with a
       `:variant`) is a deliberate override and wins outright; `auto` and
       anything unrecognized fall through.
    #. The live OSC 11 query ({func}`query_osc_background`), but only when
       *query_background* is true. It is the most accurate and the only real-time
       signal, yet it reads stdin, so it stays opt-in.
    #. `COLORFGBG` — set by a handful of terminals (rxvt, Konsole) and cached
       by [shell-term-background](https://github.com/rocky/shell-term-background)
       at shell startup. Read last because it is frequently stale: it reflects
       the value at terminal launch and is not refreshed when the user switches
       themes.

    :param query_background: permit the stdin-reading OSC 11 query. Off by
        default, as on {class}`~click_extra.theme.ThemeOption`.

    ```{seealso}
    "Is this terminal dark or light?" has a small ecosystem of prior art,
    mixing the same two strategies this function does (a cached environment
    variable versus a live OSC query):

    - [shell-term-background](https://github.com/rocky/shell-term-background)
      (POSIX shell) runs the OSC query once at shell startup and caches the
      answer into `COLORFGBG`, with [term-background](https://pypi.org/project/term-background/) as its Python reader.
    - [terminal-light](https://github.com/Canop/terminal-light),
      [termbg](https://github.com/dalance/termbg) and [terminal-colorsaurus](https://github.com/bash/terminal-colorsaurus) (Rust) query OSC 10/11
      live, like {func}`query_osc_background`; the latter two also read the
      Windows console.
    ```
    """
    clitheme = os.environ.get("CLITHEME", "").strip().lower()
    mode = clitheme.split(":", 1)[0]
    if mode in (TerminalBackground.DARK, TerminalBackground.LIGHT):
        return TerminalBackground(mode)

    if query_background:
        rgb = query_osc_background()
        if rgb is not None:
            if _is_dark_rgb(rgb):
                return TerminalBackground.DARK
            return TerminalBackground.LIGHT

    colorfgbg = os.environ.get("COLORFGBG", "").strip()
    if colorfgbg:
        background = _colorfgbg_background(colorfgbg)
        if background is not None:
            return background

    return None


_invocation_color: bool | None = None
"""Process-wide mirror of the current invocation's resolved `ctx.color` tri-state.

`ctx.color` lives on the Click context, which is *thread-local*: a background
thread (a subprocess stream reader, a fan-out worker) has no reachable context and
therefore no way to honor `--color`/`--no-color` when it produces output. The
color callbacks mirror their settled resolution here so {func}`invocation_color`
can serve any thread; the mirror is reset to `None` (auto) when the invocation's
context closes.
"""


_invocation_token: object | None = None
"""Identifies the invocation that owns the current {data}`_invocation_color`.

Compared by {func}`_expire_invocation_color` so a context dying *after* a later
invocation already published cannot wipe that newer value.
"""


def publish_invocation_color(ctx: click.Context) -> None:
    """Mirror `ctx.color` into {data}`_invocation_color` for cross-thread readers.

    Called by every color callback after it settled its part of the resolution:
    whichever fires last leaves the final tri-state in the mirror.

    The first call ties the mirror to `ctx`'s own lifetime, so the value does not
    leak into a later invocation in the same process. A close callback resets it
    on the normal path, and `click_extra.context._queue_run_cleanup` on the
    abort path: a callback raising during parameter processing leaves the
    context never entered, and therefore never closed. Click's `UsageError`
    holds that context, and the traceback holds the error, so the pair sits in a
    reference cycle and the finalizer of that path runs at the next collection
    rather than immediately. Ordinary allocation churn reaches it within a few
    hundred objects, but it is not deterministic.

    {class}`~click_extra.commands.Command` does not depend on that timing: its
    `main()` runs within the `_scoped_run` block that calls the cleanup as the
    run ends, which covers every Click Extra command. The finalizer is what
    carries a plain `click.command` that merely borrows the color options.
    """
    global _invocation_color, _invocation_token
    _invocation_color = ctx.color
    if not context.get(ctx, context._COLOR_PUBLISHED):
        context.set(ctx, context._COLOR_PUBLISHED, True)
        _invocation_token = token = object()
        ctx.call_on_close(_reset_invocation_color)
        context._queue_run_cleanup(ctx, partial(_expire_invocation_color, token))


def _expire_invocation_color(token: object) -> None:
    """Reset the mirror once the context that published it is collected.

    A no-op when a later invocation has since published, which is what keeps a
    late finalizer from clobbering a live value.
    """
    if _invocation_token is token:
        _reset_invocation_color()


def _reset_invocation_color() -> None:
    """Reset the process-wide color mirror to the auto default."""
    global _invocation_color, _invocation_token
    _invocation_color = None
    _invocation_token = None


def invocation_color() -> bool | None:
    """The invocation's resolved color tri-state, reachable from any thread.

    Prefers the pinned `ctx.color` of the calling thread's own Click context,
    then the process-wide mirror published by the color callbacks
    ({func}`~click_extra.color.publish_invocation_color`). `None` means auto: defer
    to the output stream's TTY status, exactly like `ctx.color`'s own default.

    This is what makes `--no-color` reach output produced outside the main
    thread, like the subprocess lines {func}`click_extra.execution.run_cli`
    streams through {class}`click_extra.logging.StreamHandler`.
    """
    ctx = click.get_current_context(silent=True)
    if ctx is not None and ctx.color is not None:
        return ctx.color
    return _invocation_color


class ColorWhenChoice(click.Choice):
    """{class}`click.Choice` over {data}`~click_extra.color.WHEN` that also accepts
    the hidden GNU synonyms ({data}`~click_extra.color.COLOR_WHEN_ALIASES`) and
    native configuration booleans, folding them to a canonical value before
    validation.

    Only the three canonical {data}`~click_extra.color.WHEN` values reach
    `--help`, error messages and shell completion, because the public `choices`
    stay canonical. Synonyms and booleans are accepted silently and normalized, so
    downstream code ({meth}`ColorOption.set_color`, `_WHEN_TO_TRISTATE`) only ever
    sees `auto`, `always` or `never`.

    Matching is case-insensitive and whitespace-tolerant, which also makes the
    canonical values forgiving, such as `--color=ALWAYS`.
    """

    def convert(
        self,
        value: Any,
        param: click.Parameter | None,
        ctx: click.Context | None,
    ) -> Any:
        """Fold synonyms and booleans to canonical, then defer to `click.Choice`.

        A native {class}`bool` only reaches this method from a structured
        configuration file: TOML or JSON booleans, or YAML's coercion of
        `yes`/`no`/`on`/`off`/`true`/`false`. `True` maps to
        `always` and `False` to `never`, consistent with a bare `--color`
        and `--no-color`. The command line always delivers strings, so this never
        turns `--color=true` into a valid CLI spelling.

        ```{caution}
        A configuration boolean therefore diverges from git's [color.ui](https://git-scm.com/docs/git-config), where `true` means `auto`.
        Click Extra keeps `true` equal to `always` so the `yes` string
        synonym and YAML's coercion of `yes` to `True` resolve identically
        across file formats.
        ```
        """
        if isinstance(value, bool):
            value = "always" if value else "never"
        elif isinstance(value, str):
            value = _COLOR_WHEN_LOOKUP.get(value.strip().lower(), value)
        return super().convert(value, param, ctx)


class ColorOption(ExtraOption):
    """A pre-configured `--color[=WHEN]` tri-state option.

    Mirrors the [GNU coreutils convention](https://www.gnu.org/software/coreutils/manual/html_node/General-output-formatting.html):
    `WHEN` is one of {data}`~click_extra.color.WHEN`
    (`auto`, `always` or `never`), and a bare `--color` (no value) means
    `always`. The negative alias `--no-color` is carried by the separate
    {class}`NoColorOption`, because Click forbids attaching `/--no-x` secondary
    flags to a value option.

    The resolved tri-state lands on `ctx.color`, the Click-standard attribute that
    `echo()` reads through its `resolve_color_default()` → `should_strip_ansi()`
    chain: `True` keeps ANSI codes, `False` strips them, `None` (`auto`) defers
    to the output stream's TTY status.

    This option is eager by default, so other eager options (like `--version`) are
    rendered with the resolved color state.

    A bare `--color` never takes the next token as its value, as in the GNU tools:
    `--color sub` means `--color=always sub`, and a value must be attached, like
    `--color=never`. Click instead gives an option with an optional value the next
    token that does not look like an option, which takes the name of a subcommand
    or an argument. Below Click `9.0`, {meth}`add_to_parser` applies the GNU rule.
    From Click `9.0` on, the commands of Click Extra apply it while they scan the
    command line.

    ```{note}
    On Click `9.0` and later, a plain `click.command` that carries this option
    follows the rule of Click, as only the commands of Click Extra can change how
    the command line is scanned.
    ```

    ```{todo}
    Propose to the `main` branch of Click that an option with an optional value
    takes a value only when it is attached, like `--color=never` or `-cnever`, and
    never takes the next token. [getopt(3)](https://man7.org/linux/man-pages/man3/getopt.3.html)
    reads an optional argument only from the word of the option itself, and
    [gitcli(7)](https://git-scm.com/docs/gitcli) requires that stuck form for an
    optional option argument. Then drop {meth}`add_to_parser`,
    `_gnu_optional_value` and the `_scan_tokens` method of
    {class}`~click_extra.commands.Command` once the Click floor reaches the release
    that ships the rule.
    ```

    ```{note}
    `--color` is deliberately not wired to an `envvar`. The color environment
    variables (`NO_COLOR`, `FORCE_COLOR`, …) are read manually through
    {func}`~click_extra.color.resolve_color_env`. Letting Click manage them would
    dump the whole {data}`~click_extra.color.COLOR_ENVVARS` set into the
    `--params` env-var column, and only bind one variable per option anyway.
    ```
    """

    _gnu_optional_value: ClassVar[bool] = True
    """Marks the option for GNU-style optional-argument parsing.

    Read by {meth}`add_to_parser` below Click `9.0`, and by
    `_scan_gnu_optional_values` from Click `9.0` on, to make a bare `--color`
    resolve to `flag_value` instead of swallowing the following token.
    """

    def add_to_parser(self, parser: _OptionParser, ctx: click.Context) -> None:
        """Register the option, then teach the parser GNU optional-argument rules.

        Click's optional-value parser binds `--color` to the next token whenever it
        does not look like an option, so `mycli --color subcommand` would consume
        `subcommand` as the color value and fail. GNU instead binds an optional
        argument only when it is attached with `=`.

        This wraps the parser's long-option matcher so a bare `--color`
        replays as `--color=<flag_value>` (`always`) and leaves the following
        argument untouched, while `--color=<when>` keeps working. The wrapper stays
        inert for every option that does not carry `_gnu_optional_value`, so it
        is safe to install on the shared parser.

        Click `9.0` removes the parser and calls this method no more: see
        `_scan_gnu_optional_values`.
        """
        super().add_to_parser(parser, ctx)

        wrapped = parser._match_long_opt

        def _match_long_opt(opt, explicit_value, state):
            if explicit_value is None:
                parsed = parser._long_opt.get(opt)
                if parsed is not None and getattr(
                    parsed.obj,
                    "_gnu_optional_value",
                    False,
                ):
                    # Replay as if the user had typed --color=<flag_value>.
                    wrapped(opt, parsed.obj.flag_value, state)
                    return
            wrapped(opt, explicit_value, state)

        parser._match_long_opt = _match_long_opt

    def set_color(
        self,
        ctx: click.Context,
        param: click.Parameter,
        value: str,
    ) -> None:
        """Resolve `--color=<WHEN>` against the environment and pin `ctx.color`.

        Precedence, highest first:

        #. An explicit `--color` on the command line.
        #. The color environment variables, but only when the value comes from the
           built-in default, as for every machine-wide variable (see
           {func}`~click_extra.envvar.machine_envvars_apply`). A configuration file
           or `--accessible` (both seen here as a non-`DEFAULT` source) therefore
           wins over the environment, matching
           {class}`~click_extra.accessibility.AccessibleOption`.
        #. A color state already pinned by `--no-color`, a forced
           test runner, or an explicit `Context(color=...)`: preserved when this
           option only resolves to `auto` from its default.
        #. The `auto` default, leaving `ctx.color` at `None` for TTY detection.

        Whatever branch settles it, the resolution is mirrored process-wide by
        {func}`~click_extra.color.publish_invocation_color` so output produced
        from background threads honors it too.

        Stays dormant under resilient parsing, like every other eager callback:
        an introspection context
        ({func}`~click_extra.param_tools.make_resilient_context`, behind the
        man-page, tree and completion-spec exporters) is never closed,
        so publishing from one would leave the process-wide mirror pinned to that
        context's environment resolution. A `NO_COLOR` build environment would
        then strip the output of every later CLI carrying no color option of its
        own.
        """
        if ctx.resilient_parsing:
            return
        try:
            assert param.name is not None  # Always set for Option subclasses.
            source = ctx.get_parameter_source(param.name)

            # The color variables are machine-wide: they can only override a pure
            # built-in default, never a value coming from the command line, a
            # configuration file or --accessible. An explicit --no-color (recorded by
            # NoColorOption) is a command-line choice and therefore outranks them too.
            if machine_envvars_apply(ctx, param) and not context.get(
                ctx, context._COLOR_CLI_OVERRIDE
            ):
                env_color = resolve_color_env()
                if env_color is not None:
                    ctx.color = env_color
                    return

            tristate = _WHEN_TO_TRISTATE[value]

            # "auto" defers to TTY detection. Do not overwrite a color state already
            # pinned upstream (--no-color, a forced runner, Context(color=...)) unless
            # the user explicitly spelled out --color=auto on the command line.
            if (
                tristate is None
                and source != ParameterSource.COMMANDLINE
                and ctx.color is not None
            ):
                return

            ctx.color = tristate
        finally:
            publish_invocation_color(ctx)

    def __init__(
        self,
        param_decls: Sequence[str] | None = None,
        *,
        is_flag: bool = False,
        flag_value: str = "always",
        default: str = AUTO,
        is_eager: bool = True,
        expose_value: bool = False,
        help: str = _(
            "Colorize the output. A bare --color is the same as --color=always."
        ),
        **kwargs: Any,
    ) -> None:
        if not param_decls:
            param_decls = ("--color",)

        kwargs.setdefault("callback", self.set_color)
        kwargs.setdefault("type", ColorWhenChoice(WHEN))

        super().__init__(
            param_decls=param_decls,
            is_flag=is_flag,
            flag_value=flag_value,
            default=default,
            is_eager=is_eager,
            expose_value=expose_value,
            help=help,
            **kwargs,
        )


_BARE_VALUE_MARK = "\x00click-extra-bare-option\x00"
"""Value attached to a bare GNU optional-value option while Click 9 scans the tokens.

No argument of a command line can hold a NUL byte, so the mark is never a value
that a user typed.
"""


def _scan_gnu_optional_values(
    scan: Callable[..., None],
    ctx: click.Context,
    args: list[str],
    tables: Any,
    normalize: Callable[[str], str],
    values: defaultdict[str, list[Any]],
    param_order: list[click.Parameter],
    rest: list[str],
) -> None:
    """Run the token scanner of Click 9, with the GNU rule for optional values.

    Click 9 decides in `Command._scan_tokens` whether a bare option with an optional
    value takes the next token, and no attribute of the option changes that. So this
    attaches a mark to each bare long spelling of an option that carries
    `_gnu_optional_value`: Click reads `--color` as `--color=<mark>`, and leaves the
    next token alone. The marked option gets `FLAG_NEEDS_VALUE` back, the value that
    Click records for a bare option followed by another option, so it resolves to
    its `flag_value`.

    Click still classifies each token, so a marked token can also end as the value
    of another option, like in `--name --color`, or among the arguments, like after
    `--`. Each of those gets its original spelling back when the scan ends, also
    when the scan fails.

    :param scan: the `_scan_tokens` method of Click 9. All other parameters are
        the arguments that `Command.parse_args` passes to it.
    """
    gnu_names = {
        name
        for name, option in tables.long_opts.items()
        if getattr(option, "_gnu_optional_value", False)
        and not (option.is_flag or option.count)
    }
    if not gnu_names:
        scan(ctx, args, tables, normalize, values, param_order, rest)
        return

    suffix = f"={_BARE_VALUE_MARK}"

    def unmark(value: Any) -> Any:
        if isinstance(value, str):
            return value.removesuffix(suffix)
        if isinstance(value, tuple):
            return tuple(unmark(item) for item in value)
        return value

    marked = [
        f"{token}{suffix}"
        if isinstance(token, str) and "=" not in token and normalize(token) in gnu_names
        else token
        for token in args
    ]
    try:
        scan(ctx, marked, tables, normalize, values, param_order, rest)
    finally:
        for found in values.values():
            found[:] = [
                FLAG_NEEDS_VALUE if value == _BARE_VALUE_MARK else unmark(value)
                for value in found
            ]
        rest[:] = [unmark(token) for token in rest]


class NoColorOption(ExtraOption):
    """`--no-color` flag that forces `--color=never`.

    Click rejects `/--no-x` secondary flags on a value option, so the negative
    alias of the tri-state {class}`ColorOption` cannot live on it and is provided
    here as a standalone boolean flag. When set, it pins `ctx.color` to `False`;
    when absent it is a no-op, leaving the resolution to {class}`ColorOption`.

    Shown on its own line directly below `--color` (mirroring `--no-config`
    below `--config`), since every other negative in the default option set is
    visible too. Eager by default, like {class}`ColorOption`, so the color state is
    settled before other eager options render.
    """

    def set_no_color(
        self,
        ctx: click.Context,
        param: click.Parameter,
        value: bool,
    ) -> None:
        """Force `ctx.color` off when a negative alias is passed; no-op otherwise.

        Dormant under resilient parsing, for the same reason as
        {meth}`ColorOption.set_color`: a never-closed introspection context must
        not publish the process-wide color mirror.
        """
        if ctx.resilient_parsing:
            return
        if value:
            ctx.color = False
            # Flag the explicit choice so ColorOption keeps the environment from
            # overriding it (the environment may only override the built-in default).
            context.set(ctx, context._COLOR_CLI_OVERRIDE, True)
            # Mirror the pin process-wide for background-thread output.
            publish_invocation_color(ctx)

    def __init__(
        self,
        param_decls: Sequence[str] | None = None,
        *,
        is_flag: bool = True,
        default: bool = False,
        is_eager: bool = True,
        expose_value: bool = False,
        help: str = _("Disable colorization (alias of --color=never)."),
        **kwargs: Any,
    ) -> None:
        if not param_decls:
            param_decls = ("--no-color",)

        kwargs.setdefault("callback", self.set_no_color)

        super().__init__(
            param_decls=param_decls,
            is_flag=is_flag,
            default=default,
            is_eager=is_eager,
            expose_value=expose_value,
            help=help,
            **kwargs,
        )
