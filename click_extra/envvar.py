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
"""Implements environment variable utilities.

```{seealso}
[Environment variables are a legacy mess: Let's dive deep into them](https://allvpv.org/haotic-journey-through-envvars/).
```
"""

from __future__ import annotations

import os
import re
from contextlib import contextmanager

import click
from click.core import ParameterSource

from ._utils import IS_WINDOWS, flatten, parse_bool

TYPE_CHECKING = False
if TYPE_CHECKING:
    from collections.abc import Generator, Iterable, Mapping
    from typing import Any

    TEnvVarID = str | None
    """Type of environment variable names."""

    TNestedEnvVarIDs = Iterable[TEnvVarID | Iterable["TNestedEnvVarIDs"]]
    """Type for arbitrary nested environment variable names."""

    TEnvVars = Mapping[str, str | None]
    """Type for `dict`-like environment variables."""


def parse_envvar_flag(value: str) -> bool:
    """Read an environment flag's value as a boolean, permissively.

    The single interpretation shared by the flag-like variables Click Extra reads
    by hand as booleans (`ACCESSIBLE`, `DO_NOT_TRACK`): the value is read as one
    of the boolean spellings {attr}`~configparser.ConfigParser.BOOLEAN_STATES`
    lists, in any case and with surrounding whitespace ignored, and anything else
    counts as activation, the empty string included: the variable's bare presence
    is the signal. The color variables are not read this way: each follows its
    own convention, see {func}`~click_extra.color.resolve_color_env`.

    Callers handle presence themselves: pass the value only when the variable
    is set, an unset variable being no vote at all.
    """
    return parse_bool(value) is not False


def machine_envvars_apply(ctx: click.Context, param: click.Parameter) -> bool:
    """Whether the machine-wide environment variables may set the value of `param`.

    A machine-wide variable speaks for every CLI on the machine, like
    `ACCESSIBLE`, `CLICK_EXTRA_THEME` or `NO_COLOR`. It fills in only where
    nothing more specific set the value: the command line, the variable of the
    option itself and a configuration file each outrank it. So it applies only
    while `param` holds its built-in default.

    Call it from the callback of `param`, once Click recorded where the value
    came from.
    """
    return (
        param.name is not None
        and ctx.get_parameter_source(param.name) is ParameterSource.DEFAULT
    )


def normalize_envvar_id(envvar_id: str) -> str:
    """Spell an environment variable name the way the running platform reads it.

    Windows looks variables up case-insensitively, and the standard library
    upper-cases every name it stores: see {func}`merge_envvar_ids`. Every other
    platform keeps the name as given.
    """
    return envvar_id.upper() if IS_WINDOWS else envvar_id


def merge_envvar_ids(*envvar_ids: TEnvVarID | TNestedEnvVarIDs) -> tuple[str, ...]:
    """Merge and deduplicate environment variables.

    Multiple parameters are accepted and can be single strings or arbitrary-nested
    iterables of strings. `None` values are ignored.

    Variable names are deduplicated while preserving their initial order.

    ```{caution}
    [On Windows, environment variable names are case-insensitive](https://docs.python.org/3/library/os.html#os.environ), so they are [normalized to uppercase as the standard library does](https://github.com/python/cpython/blob/3.14/Lib/os.py#L770-L782).
    ```

    Returns a tuple of strings. The result is ready to be used as the `envvar`
    parameter for Click's options or arguments.
    """
    # A dict keeps the first occurrence of each name, in order.
    return tuple(
        dict.fromkeys(
            normalize_envvar_id(envvar) for envvar in flatten(envvar_ids) if envvar
        )
    )


def clean_envvar_id(envvar_id: str) -> str:
    """Utility to produce a user-friendly environment variable name from a string.

    Separates all contiguous alphanumeric string segments, eliminate empty strings,
    join them with an underscore and uppercase the result.

    ```{attention}
    This utility does not try to reproduce the [current behavior of Click, which is not consistent regarding case-handling of environment variable](https://github.com/pallets/click/issues/2483).
    ```
    """
    return "_".join(p for p in re.split(r"[^a-zA-Z0-9]+", envvar_id) if p).upper()


def param_auto_envvar_id(
    param: click.Parameter,
    ctx: click.Context | dict[str, Any],
) -> str | None:
    """Compute the auto-generated environment variable of an option or argument.

    Returns the auto envvar exactly as computed within Click's internals, by
    `click.core.Parameter.resolve_envvar_value()` and
    `click.core.Option.resolve_envvar_value()`.
    """
    # Skip parameters that have their auto-envvar explicitly disabled.
    if not getattr(param, "allow_from_autoenv", None):
        return None

    if isinstance(ctx, click.Context):
        prefix = ctx.auto_envvar_prefix
    else:
        prefix = ctx.get("auto_envvar_prefix")
    if not prefix or not param.name:
        return None

    # Mimics Click's internals.
    return f"{prefix}_{param.name.upper()}"


def param_envvar_ids(
    param: click.Parameter,
    ctx: click.Context | dict[str, Any],
) -> tuple[str, ...]:
    """Returns the deduplicated, ordered list of environment variables for an option or
    argument, including the auto-generated one.

    The auto-generated environment variable is added at the end of the list, so that
    user-defined envvars takes precedence. This respects the current implementation
    of `click.core.Option.resolve_envvar_value()`.

    Names are normalized to uppercase on Windows by {func}`merge_envvar_ids`.
    """
    return merge_envvar_ids(param.envvar, param_auto_envvar_id(param, ctx))


@contextmanager
def temporary_env(
    set_vars: Mapping[str, str] | None = None,
    unset_vars: Iterable[str] = (),
) -> Generator[None, None, None]:
    """Apply environment variable changes for the block's duration, then restore.

    *set_vars* are written into {data}`os.environ` and *unset_vars* removed. On
    exit, every touched variable is restored to its pre-block state: recreated
    with its former value, or removed when it did not exist before.

    The process environment is patched directly (not through test-framework
    fixtures) so the helper serves production code paths and test harnesses
    alike, with a single restore discipline.

    ```{caution}
    Use it from one thread at a time: all threads share the environment. When the
    blocks of two threads overlap, the last one to exit brings back the values that
    the other one set. A thread that copies the environment meanwhile can miss a
    variable, or raise a `KeyError`. Give a child process its variables through
    {func}`env_copy` instead.
    ```
    """
    set_vars = dict(set_vars or {})
    # Materialized up front: the iterable is consumed twice (snapshot + removal).
    unset_vars = tuple(unset_vars)
    saved = {var: os.environ.get(var) for var in (*set_vars, *unset_vars)}
    try:
        # Inside the try: an interrupt, or a value os.environ rejects, landing
        # halfway through the changes still restores the ones already made.
        os.environ.update(set_vars)
        for var in unset_vars:
            os.environ.pop(var, None)
        yield
    finally:
        for var, value in saved.items():
            if value is None:
                os.environ.pop(var, None)
            else:
                os.environ[var] = value


def env_copy(extend: TEnvVars | None = None) -> dict[str, str] | None:
    """Returns a copy of the current environment variables, updated with `extend`.

    Mimics [Python's original implementation](https://github.com/python/cpython/blob/3.14/Lib/subprocess.py#L1907-L1908) by
    returning `None` when `extend` is empty or missing, so a child process
    inherits the environment unchanged.

    A `None` value removes its variable from the copy instead of setting it,
    which is the only way to hide an inherited variable from a child process:
    assigning the empty string leaves it set, and a flag read by bare presence
    (see {func}`~click_extra.envvar.parse_envvar_flag`) counts that as
    activation. Same convention as {meth}`click.testing.CliRunner.invoke`'s own
    `env` argument, and the reason {data}`TEnvVars` values are typed optional.
    """
    if not extend:
        return None
    # A copy, so the process environment is never modified.
    env = dict(os.environ)
    for name, value in extend.items():
        if value is None:
            env.pop(name, None)
        else:
            env[name] = value
    return env
