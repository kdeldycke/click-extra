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

"""Declarative, black-box CLI test suites.

A test suite is a list of {class}`CLITestCase` invocations: each runs a target
command (a name, a command line, or a path to a binary) once with extra
parameters, then checks its exit code and `stdout`/`stderr` against literal,
substring, or regex expectations. Cases carry their own platform skip/only
rules, so one suite runs across operating systems unchanged.

Suites are written in any list-capable configuration format and loaded with
{func}`load_test_suite` (which picks the format from the file extension) or
{func}`parse_test_suite` (which parses a serialized string). TOML, JSON and
JSONC are built in; YAML and the other
{data}`~click_extra.test_suite.SUITE_FORMATS` need their matching
`click-extra[…]` extra. {func}`run_test_suite` drives a list of cases against
a target, parallelized per the resolved `--jobs` count (see
{func}`click_extra.jobs.run_jobs`) and reporting live progress through a
{class}`click_extra.spinner.Spinner`.

This is the black-box, subprocess-level complement to
{class}`click_extra.testing.CliRunner`, which drives a CLI in-process.

```{todo}
Import `NestedReferences` from the root of `extra_platforms`, in place of the
private `extra_platforms._types._TNestedReferences`, once `extra-platforms`
`15.0.0` ships on PyPI and the floor of that dependency moves to `>=15`.
`extra-platforms` `16.0.0` removes the private alias.
```
"""

from __future__ import annotations

import ctypes
import logging
import os
import re
import shlex
import sys
from collections import Counter
from collections.abc import Sequence
from dataclasses import dataclass, field, fields
from pathlib import Path
from shutil import which
from subprocess import TimeoutExpired

from click import echo

from ._utils import flatten
from .ansi import strip_ansi
from .config.formats import (
    ConfigFormat,
    disabled_format_message,
    parse_content,
    read_file,
)
from .envvar import merge_envvar_ids, normalize_envvar_id
from .execution import args_cleanup, run_cli
from .jobs import CPU_COUNT, run_jobs
from .spinner import Spinner
from .testing import (
    STREAM_FIELDS,
    StreamView,
    regex_fullmatch_line_by_line,
    render_cli_run,
)

TYPE_CHECKING = False
if TYPE_CHECKING:
    from collections.abc import Generator
    from typing import Any

    from extra_platforms._types import _TNestedReferences


SUITE_FORMATS: tuple[ConfigFormat, ...] = (
    # Built-in, no extra dependency.
    ConfigFormat.TOML,
    ConfigFormat.JSON,
    ConfigFormat.JSONC,
    # Each needs its matching click-extra[…] extra.
    ConfigFormat.YAML,
    ConfigFormat.JSON5,
    ConfigFormat.HJSON,
)
"""Configuration formats a test suite can be serialized in, built-in ones first.

These are the formats able to represent a top-level list of case mappings,
matched against a file's extension by {func}`load_test_suite`. TOML, JSON and
JSONC parse with no extra dependency; the others each need their matching
`click-extra[…]` extra. TOML has no bare top-level array, so a TOML suite
lists its cases under a `[[cases]]` array of tables (see
{func}`parse_test_suite`); the others use a bare list. INI (no nesting) and XML
(no natural list representation) are excluded.

Per-format availability is resolved by
{class}`~click_extra.config.formats.ConfigFormat`, so a format whose parser is
not installed raises an {exc}`ImportError` pointing at its extra at parse time.
"""


def _stream_prefixes(*attrs: str) -> tuple[str, ...]:
    """The directive prefixes reading the given {class}`~click_extra.testing.StreamView`
    attributes, as {data}`~click_extra.testing.STREAM_FIELDS` maps them."""
    return tuple(prefix for prefix, (_, attr) in STREAM_FIELDS.items() if attr in attrs)


_STREAM_PREFIXES = _stream_prefixes("output", "stdout", "stderr")
"""Every directive prefix naming a captured stream."""

_MERGED_STREAM_PREFIXES = _stream_prefixes("output")
"""The directive prefixes checking the merged stream."""

_SEPARATE_STREAM_PREFIXES = _stream_prefixes("stdout", "stderr")
"""The directive prefixes checking the separate streams."""


class SkippedTest(Exception):
    """Raised when a test case should be skipped."""


def _split_args(cli: str) -> list[str]:
    """Split a command-line string into a list of arguments.

    Both platforms honor quotes and escapes, so `--name "two words"` arrives as
    a single argument everywhere. POSIX goes through `shlex`; Windows through
    `CommandLineToArgvW`, the `shell32` function that gives every Windows
    program its `argv`.

    Windows parses the *first* argument by rules of its own: it ends at the
    first space, takes no backslash escape, and an empty command line makes the
    function answer with the running executable's own path instead of nothing. A
    sentinel program name absorbs all three, and its token is dropped, so every
    argument the caller wrote takes the uniform rules `shlex` applies on POSIX.

    :param cli: the command line to tokenize, with no program name in front.
    :return: one string per argument.
    :raises OSError: if `CommandLineToArgvW` fails.
    """
    # Positive `sys.platform` guard rather than `is_windows()`: a type checker
    # narrows on the former, and reports `ctypes.windll` as missing otherwise.
    if sys.platform == "win32":
        shell32 = ctypes.windll.shell32
        shell32.CommandLineToArgvW.restype = ctypes.POINTER(ctypes.c_wchar_p)
        shell32.CommandLineToArgvW.argtypes = (
            ctypes.c_wchar_p,
            ctypes.POINTER(ctypes.c_int),
        )
        argc = ctypes.c_int(0)
        argv = shell32.CommandLineToArgvW(f"sentinel {cli}", ctypes.byref(argc))
        if not argv:
            raise ctypes.WinError()
        try:
            # Skip the sentinel at index 0.
            return [argv[index] for index in range(1, argc.value)]
        finally:
            # The buffer is caller-owned, and LocalFree is what the API asks for.
            ctypes.windll.kernel32.LocalFree(argv)

    return shlex.split(cli)


def _normalize_strings(field_id: str, value: Any) -> tuple[str, ...]:
    """Normalize a directive holding one or more strings into a tuple of strings.

    A bare string is wrapped, or split into arguments for `cli_parameters`, any
    other non-sequence is wrapped as is, and blank items are dropped.

    :raises TypeError: on an item that is not a string.
    """
    if not value:
        return ()
    if isinstance(value, str):
        value = _split_args(value) if field_id == "cli_parameters" else (value,)
    elif not isinstance(value, Sequence):
        value = (value,)
    for item in value:
        if not isinstance(item, str):
            raise TypeError(f"Invalid string in {field_id}: {item}")
    items: tuple[str, ...] = tuple(item for item in value if item.strip())
    return items


def _normalize_regexes(field_id: str, value: Any) -> tuple[re.Pattern, ...]:
    """Compile the regexes of a directive, one or many, into a tuple of patterns.

    A bare regex is wrapped, blank strings are dropped, and a pattern already
    compiled is kept as is: both what a suite author may pass directly and what
    {func}`dataclasses.replace` hands back. Dots match newlines, so a pattern can
    span lines.

    :raises TypeError: on an item that is neither a string nor a pattern.
    :raises ValueError: on a string that does not compile.
    """
    if not value:
        return ()
    compiled: list[re.Pattern] = []
    for regex in flatten((value,)):
        if isinstance(regex, re.Pattern):
            compiled.append(regex)
        elif not isinstance(regex, str):
            raise TypeError(f"Invalid regex in {field_id}: {regex!r}")
        elif regex.strip():
            try:
                compiled.append(re.compile(regex, re.DOTALL))
            except re.error as ex:
                raise ValueError(f"Invalid regex in {field_id}: {regex}") from ex
    return tuple(compiled)


def _normalize_env(value: Any) -> dict[str, str]:
    """Validate the `env` mapping and spell its names the way the platform reads them.

    Windows matches variable names case-insensitively and upper-cases them in
    `os.environ`, so a suite pinning a mixed-case name would otherwise behave
    differently there: {func}`~click_extra.envvar.normalize_envvar_id` applies
    the same normalization as `merge_envvar_ids`.

    :raises TypeError: when the value is not a mapping of strings to strings.
    """
    if not value:
        return {}
    if not isinstance(value, dict):
        raise TypeError(f"env is not a mapping: {value}")
    for name, item in value.items():
        if not isinstance(name, str):
            raise TypeError(f"Invalid env variable name: {name}")
        if not isinstance(item, str):
            raise TypeError(
                f"Value of env variable {name} is not a string: "
                f"{item!r}. Quote it, as an environment only "
                "holds strings."
            )
    return {normalize_envvar_id(name): item for name, item in value.items()}


@dataclass(order=True)
class CLITestCase:
    """A single CLI test case: how to invoke the command and what to expect.

    Each case runs the command-under-test once with `cli_parameters` appended,
    then checks the captured result against the expectation directives below. A
    case with no expectation only asserts the command ran (plus `exit_code`, if
    set).
    """

    cli_parameters: tuple[str, ...] | str = field(default_factory=tuple)
    """Arguments and options appended to the command-under-test.

    A plain string is split into arguments the way the platform's own parser
    does, quoted runs kept whole: `shlex` on POSIX, `CommandLineToArgvW` on
    Windows. A list or tuple is used as-is.
    """

    env: dict[str, str] = field(default_factory=dict)
    """Environment variables set on the command, over the inherited environment.

    The second input surface of a CLI, and the only way to reach a variable-only
    feature from a suite: an option can be typed as a `cli_parameters` flag, a
    variable cannot. Values must be strings, so a number or a boolean is quoted
    (`"1"`, not `1`): an environment holds strings only, and coercing would have
    to pick between `True` and `true` on the author's behalf.

    Applied to that one child process, never to the suite runner's own
    environment, so cases stay independent under `--jobs`. See `unset_env` to
    take a variable away instead.
    """

    unset_env: tuple[str, ...] | str = field(default_factory=tuple)
    """Environment variables removed from the inherited environment.

    The half `env` cannot express. Assigning the empty string leaves a variable
    *set*, and a flag read by bare presence (like `ACCESSIBLE` or `DO_NOT_TRACK`)
    counts that as activation, so hiding one from the command means removing it.
    This is what keeps a case from answering to whatever the shell running the
    suite happens to export.

    A separate directive rather than a `null` value in `env` because TOML has no
    null literal, and a suite is as likely to be written in TOML as in YAML.
    Removing a variable that is not set is a no-op.
    """

    skip_platforms: _TNestedReferences = field(default_factory=tuple)
    """Platforms (or platform-group IDs) on which to skip this case.

    Accepts `extra_platforms` identifiers such as `linux`, `macos`, `windows`,
    in any case, mixed freely with group IDs.
    """

    only_platforms: _TNestedReferences = field(default_factory=tuple)
    """Restrict this case to these platforms; skip it everywhere else.

    The mirror image of `skip_platforms`, using the same identifiers.
    """

    timeout: float | str | None = None
    """Seconds before the command is killed and the case fails as a timeout.

    Falls back to the command's `--timeout` default, then to no limit.
    """

    exit_code: int | str | None = None
    """Expected process exit code; the case fails on any other code."""

    strip_ansi: bool = False
    """Strip ANSI escape sequences from the captured output before matching."""

    output_contains: tuple[str, ...] | str = field(default_factory=tuple)
    """Substrings that must all be present in the combined output.

    The combined output interleaves stdout and stderr in the order the command
    wrote them, matching what a user sees in a terminal. The `output_*`
    directives are mutually exclusive with the `stdout_*` / `stderr_*` ones:
    a single subprocess run captures either the merged stream or the separate
    ones, not both.
    """

    stdout_contains: tuple[str, ...] | str = field(default_factory=tuple)
    """Substrings that must all be present in stdout."""

    stderr_contains: tuple[str, ...] | str = field(default_factory=tuple)
    """Substrings that must all be present in stderr."""

    output_regex_matches: tuple[re.Pattern | str, ...] | str = field(
        default_factory=tuple
    )
    """Regexes that must each match somewhere in the combined output (searched,
    `re.DOTALL`). See `output_contains` for the merged-stream semantics."""

    stdout_regex_matches: tuple[re.Pattern | str, ...] | str = field(
        default_factory=tuple
    )
    """Regexes that must each match somewhere in stdout (searched, `re.DOTALL`)."""

    stderr_regex_matches: tuple[re.Pattern | str, ...] | str = field(
        default_factory=tuple
    )
    """Regexes that must each match somewhere in stderr (searched, `re.DOTALL`)."""

    output_regex_fullmatch: re.Pattern | str | None = None
    """Regex that must fully match the combined output, line by line. See
    `output_contains` for the merged-stream semantics."""

    stdout_regex_fullmatch: re.Pattern | str | None = None
    """Regex that must fully match stdout, line by line."""

    stderr_regex_fullmatch: re.Pattern | str | None = None
    """Regex that must fully match stderr, line by line."""

    execution_trace: str | None = field(default=None, init=False, compare=False)
    """Rendering of the command execution and its output.

    Populated after the case runs, for inspection on failure. Not a directive: a
    suite cannot set it, and two cases compare the same whether they ran or not.
    """

    @property
    def has_merged_output_directives(self) -> bool:
        """Whether any `output_*` directive (merged stream) is set."""
        return any(
            getattr(self, f.name)
            for f in fields(self)
            if f.name.startswith(_MERGED_STREAM_PREFIXES)
        )

    @property
    def has_separate_stream_directives(self) -> bool:
        """Whether any `stdout_*` or `stderr_*` directive (separate streams) is
        set."""
        return any(
            getattr(self, f.name)
            for f in fields(self)
            if f.name.startswith(_SEPARATE_STREAM_PREFIXES)
        )

    def __post_init__(self) -> None:
        """Normalize all fields, each through the one normalizer of its family.

        Every normalizer accepts its own output, so a case survives
        {func}`dataclasses.replace`, which runs this method again over values
        already normalized: a compiled regex stays compiled, a resolved platform
        set stays a set.

        ```{note}
        The fields are read with `fields()` and `getattr()` rather than
        `asdict()`, which deep-copies their values through `copy.deepcopy()`.
        That fails on Python < 3.13 for the `MappingProxyType` objects
        `extra_platforms` uses internally.
        ```
        """
        for f in fields(self):
            # A field left out of `__init__` is no directive to normalize.
            if not f.init:
                continue
            field_id = f.name
            field_data = getattr(self, field_id)

            # Validate and normalize integer properties.
            if field_id == "exit_code":
                if isinstance(field_data, str):
                    field_data = int(field_data)
                elif field_data is not None and not isinstance(field_data, int):
                    raise ValueError(f"exit_code is not an integer: {field_data}")

            # Validate and normalize float properties.
            elif field_id == "timeout":
                # A numeric string or an int is coerced to float; bool is an int
                # subclass but not a valid duration, so it is rejected below.
                if (
                    isinstance(field_data, str)
                    or isinstance(field_data, int)
                    and not isinstance(field_data, bool)
                ):
                    field_data = float(field_data)
                elif field_data is not None and not isinstance(field_data, float):
                    raise ValueError(f"timeout is not a float: {field_data}")
                # Timeout can only be unset or positive.
                if field_data and field_data < 0:
                    raise ValueError(f"timeout is negative: {field_data}")

            # Validate and normalize boolean properties.
            elif field_id == "strip_ansi":
                if not isinstance(field_data, bool):
                    raise ValueError(f"strip_ansi is not a boolean: {field_data}")

            # Validate and normalize the environment mapping.
            elif field_id == "env":
                field_data = _normalize_env(field_data)

            # Deduplicate the names to unset, and apply the same Windows
            # upper-casing `env` gets above.
            elif field_id == "unset_env":
                field_data = merge_envvar_ids(_normalize_strings(field_id, field_data))

            # Normalize any mishmash of platform and group IDs into a set of
            # platforms. A set is already resolved and kept as is.
            elif field_id.endswith("_platforms"):
                if not isinstance(field_data, frozenset):
                    references = _normalize_strings(field_id, field_data)
                    if references:
                        # Deferred import: keeps extra_platforms off the startup
                        # path of the CLI, which only a case naming a platform needs.
                        from extra_platforms import extract_members

                        field_data = frozenset(extract_members(references))
                    else:
                        field_data = ()

            # Validate and compile fields holding one or more regexes.
            elif field_id.endswith("_regex_matches"):
                field_data = _normalize_regexes(field_id, field_data)

            # A single regex, the last given when several are: `None` when none is.
            elif field_id.endswith("_regex_fullmatch"):
                regexes = _normalize_regexes(field_id, field_data)
                field_data = regexes[-1] if regexes else None

            # Validate and normalize tuples of strings.
            else:
                field_data = _normalize_strings(field_id, field_data)

            setattr(self, field_id, field_data)

        # output_* (merged stream) and stdout_*/stderr_* (separate streams)
        # require different subprocess captures, so a case picks one family.
        if self.has_merged_output_directives and self.has_separate_stream_directives:
            raise ValueError(
                "output_* directives (merged stream) cannot be mixed with "
                "stdout_*/stderr_* directives (separate streams) in the same "
                "test case: a subprocess run captures one or the other."
            )

    def run_cli_test(
        self,
        command: Path | str,
        additional_skip_platforms: _TNestedReferences | None,
        default_timeout: float | None,
        work_directory: Path | str | None = None,
    ) -> None:
        """Run a CLI command and check its output against the test case.

        The provided `command` can be either:

        - a path to a binary or script to execute;
        - a command name to be searched in the `PATH`,
        - a command line with arguments to be parsed and executed by the shell.

        The case's `env` and `unset_env` directives are layered over the
        inherited environment for this child process only.

        `work_directory` is the directory the command runs in, defaulting to the
        one the runner itself is in. `command` is resolved to an absolute path
        *before* it takes effect, so moving the target elsewhere never changes
        which binary is executed, only what a relative path inside the command
        resolves against.
        """
        # Deferred import: keeps extra_platforms off the startup path of the CLI,
        # which only a running case needs.
        from extra_platforms import current_platform, extract_members

        if self.only_platforms and current_platform() not in extract_members(
            self.only_platforms
        ):
            required = ", ".join(
                sorted(trait.id for trait in extract_members(self.only_platforms))
            )
            raise SkippedTest(f"Test case only runs on platforms: {required}")

        if current_platform() in extract_members(
            self.skip_platforms, additional_skip_platforms
        ):
            raise SkippedTest(f"Skipping test case on platform: {current_platform()}")

        if self.timeout is None and default_timeout is not None:
            logging.info(f"Set default test case timeout to {default_timeout} seconds")
            self.timeout = default_timeout

        # Separate the command into binary file path and arguments.
        args = []
        if isinstance(command, str):
            args = _split_args(command)
            command = args[0]
            args = args[1:]
            # Resolve the command to the absolute path of the binary in PATH.
            resolved = which(command)
            if not resolved:
                raise FileNotFoundError(f"Command not found in PATH: {command!r}")
            command = resolved

        # Check the binary exists and is executable. `.absolute()`, not
        # `.resolve()`: resolving a venv interpreter symlink (like
        # `.venv/bin/python` -> `.../uv/python/cpython-.../bin/python3.14`)
        # strips the venv context at exec time, since CPython locates its
        # venv's `pyvenv.cfg` relative to the path it was invoked as. The
        # fully-resolved target runs as the base install, with none of the
        # venv's packages.
        binary = Path(command).absolute()
        assert binary.exists()
        assert binary.is_file()
        assert os.access(binary, os.X_OK)

        clean_args = args_cleanup(binary, args, self.cli_parameters)

        # The child-side half of run_cli's UTF-8 decoding contract: a CPython-based
        # binary (including Nuitka builds) honors PYTHONIOENCODING and emits UTF-8
        # on piped stdout, where Windows would default to cp1252. Set as a default
        # only: an explicitly exported PYTHONIOENCODING keeps winning.
        extra_env: dict[str, str | None] = {}
        if "PYTHONIOENCODING" not in os.environ:
            extra_env["PYTHONIOENCODING"] = "utf8"
        # The case's own directives come last, so a suite deliberately pinning
        # one of the above wins over the default. `env_copy` reads a `None` as a
        # removal, which is how `unset_env` reaches the child.
        extra_env.update(self.env)
        extra_env.update(dict.fromkeys(self.unset_env))

        # run_cli discloses the invocation at INFO and streams the output live at
        # DEBUG, then returns the same CompletedProcess shape subprocess.run did.
        try:
            result = run_cli(
                clean_args,
                extra_env=extra_env,
                cwd=work_directory,
                timeout=self.timeout,  # ty: ignore[invalid-argument-type]
                # When the case asserts on the merged stream (output_* directives),
                # route stderr into stdout so the OS interleaves both in write
                # order: result.stdout then holds the combined stream and
                # result.stderr is None. Otherwise capture the two separately.
                merge_stderr=self.has_merged_output_directives,
                # Last-resort guard for binaries that emit non-UTF-8 bytes anyway:
                # escape them instead of raising UnicodeDecodeError from the reader
                # thread, which would fail the case with no hint of the cause. The
                # escaped bytes show up in the assertion diff instead.
                errors="backslashreplace",
            )
        except TimeoutExpired:
            raise TimeoutError(
                f"CLI timed out after {self.timeout} seconds: {' '.join(clean_args)}"
            )

        # Normalize the subprocess result so the assertion loop reads the same shape
        # the renderer does: the merged stream lands in view.output, the separate
        # streams in view.stdout/view.stderr.
        view = StreamView.from_completed_process(result)

        # Execution has been completed, save the output for user's inspection.
        self.execution_trace = render_cli_run(clean_args, result)
        for line in self.execution_trace.splitlines():
            logging.info(line)

        for f in fields(self):
            field_id = f.name
            field_data = getattr(self, field_id)
            if field_id == "exit_code":
                if field_data is not None:
                    logging.info(f"Test exit code, expecting: {field_data}")
                    if result.returncode != field_data:
                        raise AssertionError(
                            f"CLI exited with code {result.returncode}, "
                            f"expected {field_data}"
                        )
                # The specific exit code matches, let's proceed to the next test.
                continue

            # Ignore non-output fields, and empty test cases.
            elif not (field_id.startswith(_STREAM_PREFIXES) and field_data):
                continue

            # Select the stream and its label from the shared field-prefix table.
            name, attr = next(
                stream
                for prefix, stream in STREAM_FIELDS.items()
                if field_id.startswith(prefix)
            )
            output = getattr(view, attr)

            if self.strip_ansi:
                logging.info(f"Strip ANSI sequences from {name}")
                output = strip_ansi(output)

            if field_id.endswith("_contains"):
                for sub_string in field_data:
                    logging.info(f"Check if {name} contains {sub_string!r}")
                    if sub_string not in output:
                        raise AssertionError(
                            f"{name} does not contain {sub_string!r}\n"
                            f"  Actual {name}: {output!r}"
                        )

            elif field_id.endswith("_regex_matches"):
                for regex in field_data:
                    logging.info(f"Check if {name} matches {regex!r}")
                    if not regex.search(output):
                        raise AssertionError(
                            f"{name} does not match regex {regex}\n"
                            f"  Actual {name}: {output!r}"
                        )

            elif field_id.endswith("_regex_fullmatch"):
                regex_fullmatch_line_by_line(field_data, output)


DEFAULT_TEST_SUITE: list[CLITestCase] = [
    # Output the version of the CLI.
    CLITestCase(cli_parameters="--version"),
    # Test combination of version and verbosity.
    CLITestCase(cli_parameters=("--verbosity", "DEBUG", "--version")),
    # Test help output.
    CLITestCase(cli_parameters="--help"),
]


def cases_from_data(data: Any) -> Generator[CLITestCase, None, None]:
    """Build {class}`CLITestCase` instances from already-parsed suite data.

    The in-memory counterpart to {func}`parse_test_suite` (which parses a string)
    and {func}`load_test_suite` (which reads a file): feed it a suite that is
    already a Python object, such as the native `cases` mappings declared in a
    `[tool.<cli>.test-suite]` config section.

    A suite is a list of case mappings, each keyed by `CLITestCase` directive
    names. Formats with no bare top-level array (TOML) carry that list under a
    top-level `cases` key, so a mapping is unwrapped here.

    :raises ValueError: the suite is empty, a mapping suite omits `cases`, or a
        case uses unknown directives.
    :raises TypeError: the suite is not a list, or a case is not a mapping.
    """
    if isinstance(data, dict):
        if "cases" not in data:
            raise ValueError(
                "A mapping-style test suite must list its cases under a top-level "
                "'cases' key (the [[cases]] array of tables in TOML)."
            )
        suite = data["cases"]
    else:
        suite = data

    if not suite:
        raise ValueError("Empty test suite")
    if not isinstance(suite, list):
        raise TypeError(f"Test suite is not a list: {suite}")

    directives = frozenset(f.name for f in fields(CLITestCase) if f.init)

    for number, test_case in enumerate(suite, start=1):
        if not isinstance(test_case, dict):
            raise TypeError(f"Test case #{number} is not a dict: {test_case}")
        if not directives.issuperset(test_case):
            raise ValueError(
                f"Test case #{number} contains invalid directives: "
                f"{set(test_case) - directives}"
            )
        yield CLITestCase(**test_case)


def parse_test_suite(
    suite_string: str | None,
    fmt: ConfigFormat = ConfigFormat.YAML,
) -> Generator[CLITestCase, None, None]:
    """Parse a serialized test suite string into {class}`CLITestCase` instances.

    `fmt` selects the serialization format, one of
    {data}`~click_extra.test_suite.SUITE_FORMATS`; it defaults to YAML for string
    sources with no extension to key on, such as an environment variable.
    {func}`load_test_suite` is the file-based counterpart.

    :raises ValueError: the suite is empty, `fmt` cannot express a suite, a
        mapping suite omits `cases`, or a case uses unknown directives.
    :raises TypeError: the suite is not a list, or a case is not a mapping.
    :raises ImportError: the format's optional parser is not installed.
    """
    if not suite_string:
        raise ValueError("Empty test suite")

    if fmt not in SUITE_FORMATS:
        raise ValueError(
            f"{fmt} cannot express a test suite; use one of: "
            + ", ".join(map(str, SUITE_FORMATS))
        )

    if not fmt.enabled:
        raise ImportError(disabled_format_message(fmt))

    yield from cases_from_data(parse_content(fmt, suite_string))


def load_test_suite(path: Path) -> Generator[CLITestCase, None, None]:
    """Read a test suite file and parse it by the format of its extension.

    The format is resolved from `path`'s name over the list-capable
    {data}`~click_extra.test_suite.SUITE_FORMATS` (so `suite.toml` parses as TOML,
    `suite.yaml` as YAML). Reading and format detection are delegated to
    {func}`click_extra.config.formats.read_file`.

    :raises ValueError: the file extension matches no suite format.
    :raises ImportError: the matched format's optional parser is not installed.
    """
    yield from cases_from_data(read_file(path, SUITE_FORMATS))


def run_test_suite(
    command: Path | str,
    cases: Sequence[CLITestCase],
    *,
    jobs: int = 1,
    select_test: Sequence[int] | None = None,
    skip_platform: _TNestedReferences | None = None,
    timeout: float | None = None,
    work_directory: Path | str | None = None,
    exit_on_error: bool = False,
    show_trace_on_error: bool = True,
    stats: bool = True,
    show_progress: bool = True,
) -> Counter:
    """Run a list of test cases against a target command and tally the results.

    Cases are parallelized per `jobs` (see
    {func}`click_extra.jobs.run_jobs`): at one worker they run sequentially
    and lazily, so `exit_on_error` can stop before the rest start; otherwise
    they run in a thread pool and every case runs to completion. Either way
    outcomes are tallied in submission order. On an interactive terminal a
    {class}`click_extra.spinner.Spinner` reports progress unless `show_progress`
    is false.

    :param command: The target to test: a command name, a command line, or a
        path to a binary or script.
    :param cases: The test cases to run.
    :param jobs: Number of parallel workers; `1` runs sequentially.
    :param select_test: 1-based case numbers to run; others are skipped.
    :param skip_platform: Extra platforms (or group IDs) to skip every case on.
    :param timeout: Default per-case timeout in seconds when a case sets none.
    :param work_directory: Directory every case runs its command in, defaulting
        to the runner's own. It moves the *target*, never the runner: the suite
        file is read before any case starts, and `command` is resolved to an
        absolute path first, so neither is looked up relative to it.
    :param exit_on_error: Stop at the first failure (sequential runs only).
    :param show_trace_on_error: Echo the execution trace of each failed case.
    :param stats: Echo a one-line worker summary up front and a result tally.
    :param show_progress: Allow the progress spinner on an interactive terminal.
    :return: A {class}`collections.Counter` with `total`, `skipped`, and
        `failed` keys. A non-zero `failed` count signals the caller to exit
        with an error.
    """
    counter = Counter(total=len(cases), skipped=0, failed=0)

    # Select the cases to run (respecting select_test), keeping their 1-based
    # numbers for stable reporting.
    pending: list[tuple[int, CLITestCase]] = []
    for test_number, test_case in enumerate(cases, start=1):
        if select_test and test_number not in select_test:
            logging.warning(f"Test #{test_number} skipped by user request.")
            counter["skipped"] += 1
            continue
        pending.append((test_number, test_case))

    def run_case(item: tuple[int, CLITestCase]) -> tuple[int, str, CLITestCase]:
        """Run one case, returning its number, outcome, and the case itself."""
        test_number, test_case = item
        logging.info(f"Run test #{test_number}...")
        try:
            logging.debug(f"Test case parameters: {test_case}")
            test_case.run_cli_test(
                command,
                additional_skip_platforms=skip_platform,
                default_timeout=timeout,
                work_directory=work_directory,
            )
        except SkippedTest as ex:
            logging.warning(f"Test #{test_number} skipped: {ex}")
            return test_number, "skipped", test_case
        except Exception as ex:  # noqa: BLE001
            logging.error(f"Test #{test_number} failed: {ex}")
            return test_number, "failed", test_case
        return test_number, "passed", test_case

    def tally(outcome: tuple[int, str, CLITestCase]) -> None:
        """Record an outcome in the counters and echo a failure's trace."""
        _, status, test_case = outcome
        if status == "skipped":
            counter["skipped"] += 1
        elif status == "failed":
            counter["failed"] += 1
            if show_trace_on_error and test_case.execution_trace:
                echo(test_case.execution_trace)

    # Surface the parallelism picture up front so logs make clear whether cases
    # run concurrently, and how that maps to the host's logical CPU count.
    # CPU_COUNT is the same process-aware logical CPU count the --jobs option
    # keys on: on a single-CPU host `auto` resolves to 1 (sequential).
    if stats:
        echo(
            f"Running {len(pending)} test cases across {jobs} workers "
            f"({CPU_COUNT if CPU_COUNT is not None else 'unknown'} logical CPUs)."
        )

    # An indeterminate spinner reports live progress on an interactive terminal.
    # It stays silent off a TTY, so pipes and CI logs are unaffected. Traces and
    # the summary print only after it stops, so they never collide with a frame.
    completed = 0

    def progress_label() -> str:
        return f"Running test cases ({completed}/{len(pending)})"

    spinner = Spinner(progress_label(), live="auto" if show_progress else "never")
    outcomes: list[tuple[int, str, CLITestCase]] = []
    bailed = False
    # run_jobs drives the cases per the worker count: sequential and lazy at one
    # worker (so exit_on_error stops before the rest start), thread-pooled
    # otherwise, yielding in submission order so traces and counters stay
    # ordered. subprocess.run releases the GIL, so workers overlap each case's
    # process spawn and execution.
    is_sequential = jobs <= 1 or len(pending) <= 1
    with spinner:
        for outcome in run_jobs(run_case, pending, jobs=jobs):
            completed += 1
            spinner.label = progress_label()
            outcomes.append(outcome)
            # exit_on_error only short-circuits when sequential; in parallel
            # every case is already in flight, so the run completes.
            if is_sequential and outcome[1] == "failed" and exit_on_error:
                logging.debug("Don't continue testing, a failed test was found.")
                bailed = True
                break

    # The spinner has stopped and cleared its line: record outcomes and echo any
    # failure traces now, clear of the animation.
    for outcome in outcomes:
        tally(outcome)

    # A bail-out skips the summary; the caller still sees the non-zero count.
    if stats and not bailed:
        echo(
            "Test suite results - "
            + ", ".join(f"{k.title()}: {v}" for k, v in counter.items())
        )

    return counter
