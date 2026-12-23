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
"""Tests for Sphinx directives click:source and click:run in rST and MyST formats."""

from __future__ import annotations

import json
import logging
import os
import re
import sys
import traceback
from html import unescape
from logging.handlers import BufferingHandler
from pathlib import Path
from textwrap import dedent

import click
import pytest
from docutils import nodes
from extra_platforms.pytest import skip_windows
from pygments.styles import get_style_by_name

from click_extra import prep_path, strip_ansi, verbosity_option
from click_extra.capture.presets import CAPTURE_PALETTES
from click_extra.capture.snippet import DEFAULT_SYNTAX_STYLES
from click_extra.capture.svg import CELL_WIDTH
from click_extra.color import TerminalBackground
from click_extra.sphinx.click import (
    SCREENSHOT_MARKER_END,
    SCREENSHOT_MARKER_START,
    ClickDirective,
    _code_fence,
    _screenshot_background,
    _screenshot_opacity,
    rewrite_screenshot_regions,
    update_screenshot_blocks,
)
from click_extra.sphinx.click_runner import ClickRunner, program_from_command_line
from click_extra.spinner_presets import SPINNERS

from ..test_screenshots import (
    ORCHARD_SCHEME,
    played_frames,
    poster_frame,
    svg_to_lines,
)
from .conftest import (
    HTML,
    DirectiveTestCase,
    FormatType,
    format_params,
    plain_whitespace,
    unescape_quotes,
)

# Test case definitions
BASIC_DIRECTIVES_TEST_CASE = DirectiveTestCase(
    # Test minimal documents with directives in both RST and MyST formats.
    name="basic",
    source_block="""
        from click import command, echo

        @command
        def simple_cli():
            echo("It works!")
    """,
    run_block="invoke(simple_cli)",
    html_matches=(
        (
            HTML["python_highlight"]
            + HTML["import_click"]
            + "\n"
            + '<span class="nd">@command</span>\n'
            + '<span class="k">def</span><span class="w"> </span><span class="nf">simple_cli</span><span class="p">():</span>\n'
            + '    <span class="n">echo</span><span class="p">(</span><span class="s2">&quot;It works!&quot;</span><span class="p">)</span>\n'
            + "</pre></div>\n"
        ),
        (
            HTML["shell_session"]
            + '<span class="gp">$ </span>simple-cli\n'
            + "It works!\n"
            + "</pre></div>\n"
        ),
    ),
)

LINENOS_TEST_CASE = DirectiveTestCase(
    # Test that :linenos: option adds line numbers to code blocks.
    name="linenos",
    source_block="""
        :linenos:

        from click import command, echo

        @command
        def numbered_example():
            echo("Line numbers should appear")
            echo("on the left side")
    """,
    run_block="""
        :linenos:

        invoke(numbered_example)
    """,
    html_matches=(
        (
            HTML["python_highlight"]
            + '<span class="linenos">1</span>'
            + HTML["import_click"]
            + '<span class="linenos">2</span>\n'
            + '<span class="linenos">3</span><span class="nd">@command</span>\n'
            + '<span class="linenos">4</span><span class="k">def</span><span class="w"> </span><span class="nf">numbered_example</span><span class="p">():</span>\n'
            + '<span class="linenos">5</span>    <span class="n">echo</span><span class="p">(</span><span class="s2">&quot;Line numbers should appear&quot;</span><span class="p">)</span>\n'
            + '<span class="linenos">6</span>    <span class="n">echo</span><span class="p">(</span><span class="s2">&quot;on the left side&quot;</span><span class="p">)</span>\n'
            + "</pre></div>\n"
        ),
        (
            HTML["shell_session"]
            + '<span class="linenos">1</span><span class="gp">$ </span>numbered-example\n'
            + '<span class="linenos">2</span>Line numbers should appear\n'
            + '<span class="linenos">3</span>on the left side\n'
            + "</pre></div>\n"
        ),
    ),
)

LINENOS_START_TEST_CASE = DirectiveTestCase(
    # Test that :lineno-start: shifts the starting line number.
    name="linenos_start",
    source_block="""
        :linenos:
        :lineno-start: 5

        from click import command, echo

        @command
        def numbered_example():
            echo("Line numbers should start from 5")
            echo("and continue incrementing")
    """,
    run_block="""
        :linenos:
        :lineno-start: 10

        invoke(numbered_example)
    """,
    html_matches=(
        (
            HTML["python_highlight"]
            + '<span class="linenos"> 5</span>'
            + HTML["import_click"]
            + '<span class="linenos"> 6</span>\n'
            + '<span class="linenos"> 7</span><span class="nd">@command</span>\n'
            + '<span class="linenos"> 8</span><span class="k">def</span><span class="w"> </span><span class="nf">numbered_example</span><span class="p">():</span>\n'
            + '<span class="linenos"> 9</span>    <span class="n">echo</span><span class="p">(</span><span class="s2">&quot;Line numbers should start from 5&quot;</span><span class="p">)</span>\n'
            + '<span class="linenos">10</span>    <span class="n">echo</span><span class="p">(</span><span class="s2">&quot;and continue incrementing&quot;</span><span class="p">)</span>\n'
            + "</pre></div>\n"
        ),
        (
            HTML["shell_session"]
            + '<span class="linenos">10</span><span class="gp">$ </span>numbered-example\n'
            + '<span class="linenos">11</span>Line numbers should start from 5\n'
            + '<span class="linenos">12</span>and continue incrementing\n'
            + "</pre></div>\n"
        ),
    ),
)

EMPHASIZE_LINES_TEST_CASE = DirectiveTestCase(
    # Test that :emphasize-lines: applies to source only and
    # :emphasize-result-lines: applies to results only, independently.
    name="emphasize_lines_split",
    source_block="""
        from click import command, echo

        @command
        def two_liner():
            echo("first line")
            echo("second line")
    """,
    run_block="""
        :show-source:
        :emphasize-lines: 1
        :emphasize-result-lines: 3

        invoke(two_liner)
    """,
    html_matches=(
        # Source code-block from click:source has no emphasis.
        (
            HTML["python_highlight"]
            + HTML["import_click"]
            + "\n"
            + '<span class="nd">@command</span>\n'
            + '<span class="k">def</span><span class="w"> </span><span class="nf">two_liner</span><span class="p">():</span>\n'
            + '    <span class="n">echo</span><span class="p">(</span><span class="s2">&quot;first line&quot;</span><span class="p">)</span>\n'
            + '    <span class="n">echo</span><span class="p">(</span><span class="s2">&quot;second line&quot;</span><span class="p">)</span>\n'
            + "</pre></div>\n"
        ),
        # Run directive's source block: line 1 (the only line) is highlighted.
        (
            HTML["python_highlight"]
            + '<span class="hll"><span class="n">invoke</span><span class="p">(</span><span class="n">two_liner</span><span class="p">)</span>\n</span>'
            + "</pre></div>\n"
        ),
        # Run directive's result block: line 3 ("second line") is highlighted,
        # not the prompt or "first line".
        (
            HTML["shell_session"]
            + '<span class="gp">$ </span>two-liner\n'
            + "first line\n"
            + '<span class="hll">second line\n</span>'
            + "</pre></div>\n"
        ),
    ),
)


HIDE_SOURCE_TEST_CASE = DirectiveTestCase(
    # Test that :hide-source: hides source code in click:source directive.
    name="hide_source",
    source_block="""
        :hide-source:

        from click import command, echo

        @command
        def simple_print():
            echo("Just a string to print.")
    """,
    run_block="invoke(simple_print)",
    # Check from the start of the body to make sure the click:source is gone.
    html_matches='          <div class="body" role="main">\n'
    + "            \n  "
    + HTML["shell_session"]
    + '<span class="gp">$ </span>simple-print\n'
    + "Just a string to print.\n"
    + "</pre></div>\n",
)

SHOW_SOURCE_TEST_CASE = DirectiveTestCase(
    # Test that :show-source: option shows source code in click:run directive.
    name="show_source",
    source_block="""
        from click import command, echo

        @command
        def simple_print():
            echo("Just a string to print.")
    """,
    run_block="""
        :show-source:

        invoke(simple_print)
    """,
    html_matches=(
        # Source directive should show source.
        (
            HTML["python_highlight"]
            + HTML["import_click"]
            + "\n"
            + '<span class="nd">@command</span>\n'
            + '<span class="k">def</span><span class="w"> </span><span class="nf">simple_print</span><span class="p">():</span>\n'
            + '    <span class="n">echo</span><span class="p">(</span><span class="s2">&quot;Just a string to print.&quot;</span><span class="p">)</span>\n'
            + "</pre></div>\n"
        ),
        # Run directive should show source code.
        (
            HTML["python_highlight"]
            + '<span class="n">invoke</span><span class="p">(</span><span class="n">simple_print</span><span class="p">)</span>\n'
            + "</pre></div>\n"
        ),
        # Run directive should show execution results.
        (
            HTML["shell_session"]
            + '<span class="gp">$ </span>simple-print\n'
            + "Just a string to print.\n"
            + "</pre></div>\n"
            + "</div>\n"
        ),
    ),
)

HIDE_RESULTS_TEST_CASE = DirectiveTestCase(
    # Test that :hide-results: option hides execution results in click:run directive.
    name="hide_results",
    source_block="""
        from click import command, echo

        @command
        def simple_print():
            echo("Just a string to print.")
    """,
    run_block="""
        :hide-results:

        invoke(simple_print)
    """,
    # Source directive should show source.
    html_matches=HTML["python_highlight"]
    + HTML["import_click"]
    + "\n"
    + '<span class="nd">@command</span>\n'
    + '<span class="k">def</span><span class="w"> </span><span class="nf">simple_print</span><span class="p">():</span>\n'
    + '    <span class="n">echo</span><span class="p">(</span><span class="s2">&quot;Just a string to print.&quot;</span><span class="p">)</span>\n'
    + "</pre></div>\n",
)

SHOW_RESULTS_TEST_CASE = DirectiveTestCase(
    # Test that :show-results: option shows execution results (default behavior).
    name="show_results",
    source_block="""
        from click import command, echo

        @command
        def simple_print():
            echo("Just a string to print.")
    """,
    run_block="""
        :show-results:

        invoke(simple_print)
    """,
    html_matches=(
        # Source directive should show source.
        (
            HTML["python_highlight"]
            + HTML["import_click"]
            + "\n"
            + '<span class="nd">@command</span>\n'
            + '<span class="k">def</span><span class="w"> </span><span class="nf">simple_print</span><span class="p">():</span>\n'
            + '    <span class="n">echo</span><span class="p">(</span><span class="s2">&quot;Just a string to print.&quot;</span><span class="p">)</span>\n'
            + "</pre></div>\n"
        ),
        # Run directive should show execution results.
        (
            HTML["shell_session"]
            + '<span class="gp">$ </span>simple-print\n'
            + "Just a string to print.\n"
            + "</pre></div>\n"
        ),
    ),
)

OPTION_COMBINATIONS_TEST_CASE = DirectiveTestCase(
    # Test various combinations of display options.
    name="option_combinations",
    source_block="""
        :show-source:
        :hide-results:

        from click import command, echo

        @command
        def simple_print():
            echo("Just a string to print.")
    """,
    run_block="""
        :show-source:
        :hide-results:
        :show-results:

        invoke(simple_print)
    """,
    html_matches=(
        # Source directive should show source.
        (
            HTML["python_highlight"]
            + HTML["import_click"]
            + "\n"
            + '<span class="nd">@command</span>\n'
            + '<span class="k">def</span><span class="w"> </span><span class="nf">simple_print</span><span class="p">():</span>\n'
            + '    <span class="n">echo</span><span class="p">(</span><span class="s2">&quot;Just a string to print.&quot;</span><span class="p">)</span>\n'
            + "</pre></div>\n"
        ),
        # Run directive should show source code.
        (
            HTML["python_highlight"]
            + '<span class="n">invoke</span><span class="p">(</span><span class="n">simple_print</span><span class="p">)</span>\n'
            + "</pre></div>\n"
        ),
        # Run directive should show execution results (show-results overrides
        # hide-results).
        (
            HTML["shell_session"]
            + '<span class="gp">$ </span>simple-print\n'
            + "Just a string to print.\n"
            + "</pre></div>\n"
        ),
    ),
)

MIXED_OUTPUT_TEST_CASE = DirectiveTestCase(
    # Test directives that print to both stdout and stderr with proper rendering.
    name="mixed_output",
    source_block="""
        import sys

        from click import command, echo
        from click_extra import style, Color

        @command
        def mixed_output():
            echo(f"This goes to {style('stdout', fg=Color.blue)}")
            echo(f"This is an {style('error', fg=Color.red)}", err=True)
            print(f"Direct {style('stdout', fg=Color.blue)} print", file=sys.stdout)
            print(f"Direct {style('stderr', fg=Color.red)} print", file=sys.stderr)
    """,
    run_block="invoke(mixed_output)",
    # Should show mixed stdout/stderr output with colors.
    html_matches=HTML["shell_session"]
    + '<span class="gp">$ </span>mixed-output\n'
    + 'This goes to <span class="-Ansi -Ansi-Blue">stdout</span>\n'
    + 'This is an <span class="-Ansi -Ansi-Red">error</span>\n'
    + 'Direct <span class="-Ansi -Ansi-Blue">stdout</span> print\n'
    + 'Direct <span class="-Ansi -Ansi-Red">stderr</span> print\n'
    + "</pre></div>",
)

ISOLATED_FILESYSTEM_TEST_CASE = DirectiveTestCase(
    # Test that isolated_filesystem works properly in click:run directives.
    name="isolated_filesystem",
    source_block="""
        from click import command, echo

        @command
        def greet():
            echo("Hello World!")
    """,
    run_block="""
        with isolated_filesystem():
            with open("test.txt", "w") as f:
                f.write("Hello File!")
            invoke(greet)
    """,
    # Should show command execution within isolated filesystem.
    html_matches=HTML["shell_session"]
    + '<span class="gp">$ </span>greet\n'
    + "Hello World!\n"
    + "</pre></div>\n",
)

RST_WITHIN_MYST_EVAL_TEST_CASE = DirectiveTestCase(
    name="rst_within_myst_eval",
    # This test is MyST-specific but contains embedded RST.
    format_type=FormatType.MYST,
    document="""
        ```{eval-rst}
        .. click:source::

            from click import command, echo

            @command
            def yo_cli():
                echo("Yo!")

        .. click:run::

            invoke(yo_cli)
        ```
    """,
    html_matches=(
        (
            HTML["python_highlight"]
            + HTML["import_click"]
            + "\n"
            + '<span class="nd">@command</span>\n'
            + '<span class="k">def</span><span class="w"> </span><span class="nf">yo_cli</span><span class="p">():</span>\n'
            + '    <span class="n">echo</span><span class="p">(</span><span class="s2">&quot;Yo!&quot;</span><span class="p">)</span>\n'
            + "</pre></div>\n"
        ),
        (
            HTML["shell_session"]
            + '<span class="gp">$ </span>yo-cli\n'
            + "Yo!\n"
            + "</pre></div>\n"
        ),
    ),
)


@pytest.mark.parametrize(
    ("sphinx_app_for_format", "test_case"),
    format_params(
        BASIC_DIRECTIVES_TEST_CASE,
        EMPHASIZE_LINES_TEST_CASE,
        LINENOS_TEST_CASE,
        LINENOS_START_TEST_CASE,
        HIDE_SOURCE_TEST_CASE,
        SHOW_SOURCE_TEST_CASE,
        HIDE_RESULTS_TEST_CASE,
        SHOW_RESULTS_TEST_CASE,
        OPTION_COMBINATIONS_TEST_CASE,
        MIXED_OUTPUT_TEST_CASE,
        ISOLATED_FILESYSTEM_TEST_CASE,
        RST_WITHIN_MYST_EVAL_TEST_CASE,
    ),
    indirect=["sphinx_app_for_format"],
)
def test_directive_functionality(sphinx_app_for_format, test_case):
    """Test standard directive functionalities in each format a case targets."""
    content = sphinx_app_for_format.generate_test_content(test_case)
    html_output = sphinx_app_for_format.build_document(content)

    # Assert all expected fragments are present.
    for fragment in test_case.html_matches:
        assert plain_whitespace(unescape_quotes(fragment)) in plain_whitespace(
            unescape_quotes(html_output)
        )


def test_directive_option_format(sphinx_app_rst):
    """rST will fail to render if an ``:option:`` is not followed by an empty line."""
    content = dedent("""
        .. click:source::
            :linenos:
            from click import command, echo

            @command
            def bad_format():
                echo("This should fail to parse")

        .. click:run::

            invoke(bad_format)
    """)

    # RST should fail to parse this malformed directive.
    with pytest.raises(NameError) as exc_info:
        sphinx_app_rst.build_document(content)

    assert str(exc_info.value) == "name 'bad_format' is not defined"


def test_directive_option_language_override(sphinx_app):
    """Test that language override works for click:run directive."""
    format_type = sphinx_app.format_type

    if format_type == FormatType.RST:
        content = dedent("""
            .. click:source::

                from click import command, echo, option

                @command
                @option("--name")
                def sql_output(name):
                    sql_query = f"SELECT * FROM users WHERE name = '{name}';"
                    echo(sql_query)

            .. click:run:: sql

                invoke(sql_output, args=["--name", "Joe"])
        """)
    elif format_type == FormatType.MYST:
        content = dedent("""
            ```{click:source}
            from click import command, echo, option

            @command
            @option("--name")
            def sql_output(name):
                sql_query = f"SELECT * FROM users WHERE name = '{name}';"
                echo(sql_query)
            ```

            ```{click:run} sql
            invoke(sql_output, args=["--name", "Joe"])
            ```
        """)

    html_output = sphinx_app.build_document(content)

    expected = (
        HTML["sql_highlight"]
        + '<span class="err">$</span><span class="w"> </span><span class="k">sql</span><span class="o">-</span><span class="k">output</span><span class="w"> </span><span class="c1">--name Joe</span>\n'
        + '<span class="k">SELECT</span><span class="w"> </span><span class="o">*</span><span class="w"> </span><span class="k">FROM</span><span class="w"> </span><span class="n">users</span><span class="w"> </span><span class="k">WHERE</span><span class="w"> </span><span class="n">name</span><span class="w"> </span><span class="o">=</span><span class="w"> </span><span class="s1">&#39;Joe&#39;</span><span class="p">;</span>\n'
        + "</pre></div>\n"
    )
    assert plain_whitespace(unescape_quotes(expected)) in plain_whitespace(
        unescape_quotes(html_output)
    )


def test_sphinx_directive_state_persistence(sphinx_app):
    """Test that state persists between declare and run directives in real Sphinx."""
    format_type = sphinx_app.format_type

    if format_type == FormatType.RST:
        content = dedent("""
            .. click:source::

                from click import command, echo

                @command
                def cmd1():
                    echo("Command 1")

            .. click:source::

                @command
                def cmd2():
                    echo("Command 2")

            .. click:run::

                invoke(cmd1)

            .. click:run::

                invoke(cmd2)
        """)
    elif format_type == FormatType.MYST:
        content = dedent("""
            ```{click:source}
            from click import command, echo

            @command
            def cmd1():
                echo("Command 1")
            ```

            ```{click:source}
            @command
            def cmd2():
                echo("Command 2")
            ```

            ```{click:run}
            invoke(cmd1)
            ```

            ```{click:run}
            invoke(cmd2)
            ```
        """)

    html_output = sphinx_app.build_document(content)

    assert (
        HTML["shell_session"]
        + '<span class="gp">$ </span>cmd1\n'
        + "Command 1\n"
        + "</pre></div>\n"
    ) in html_output

    assert (
        HTML["shell_session"]
        + '<span class="gp">$ </span>cmd2\n'
        + "Command 2\n"
        + "</pre></div>\n"
    ) in html_output


@pytest.mark.parametrize("var_name", ["invoke", "isolated_filesystem"])
@pytest.mark.parametrize(
    ("sphinx_app_for_format", "content", "directive_lineno", "error_lineno"),
    [
        # Test variable conflicts in both rST and MyST formats.
        (
            FormatType.RST,
            """\
            .. click:run::

                # This should fail due to variable conflict.
                {var_name} = "Do not overwrite me!"
            """,
            1,
            4,
        ),
        (
            FormatType.MYST,
            """\
            ```{{click:run}}
            # This should fail due to variable conflict.
            {var_name} = "Do not overwrite me!"
            ```
            """,
            1,
            3,
        ),
        # Check proper line number reporting with preceding lines.
        (
            FormatType.RST,
            """



            .. click:source::

                from click import command, echo

                @command
                def hello():
                    echo("Hello World!")

            .. click:run::

                # This should fail due to variable conflict.
                {var_name} = "Do not overwrite me!"
                result = invoke(hello)
            """,
            9 + 4,
            12 + 4,
        ),
        (
            FormatType.MYST,
            """



            ```{{click:source}}
            from click import command, echo

            @command
            def hello():
                echo("Hello World!")
            ```

            ```{{click:run}}
            # This should fail due to variable conflict.
            {var_name} = "Do not overwrite me!"
            result = invoke(hello)
            ```
            """,
            9 + 4,
            11 + 4,
        ),
        # Check proper line number reporting with blank lines within the directive.
        (
            FormatType.RST,
            """\
            .. click:run::

                # This should fail due to variable conflict.
                {var_name} = "Do not overwrite me!"


            """,
            1,
            4,
        ),
        (
            FormatType.MYST,
            """\
            ```{{click:run}}
            # This should fail due to variable conflict.
            {var_name} = "Do not overwrite me!"


            ```
            """,
            1,
            3,
        ),
        (
            FormatType.RST,
            """\
            .. click:run::



                # This should fail due to variable conflict.
                {var_name} = "Do not overwrite me!"
            """,
            1,
            6,
        ),
        (
            FormatType.MYST,
            """\
            ```{{click:run}}


            # This should fail due to variable conflict.
            {var_name} = "Do not overwrite me!"
            ```
            """,
            1,
            5,
        ),
        # Options should not affect line numbering.
        (
            FormatType.RST,
            """\
            .. click:run::
                :linenos:

                # This should fail due to variable conflict.
                {var_name} = "Do not overwrite me!"
            """,
            1,
            5,
        ),
        (
            FormatType.MYST,
            """\
            ```{{click:run}}
            :linenos:
            # This should fail due to variable conflict.
            {var_name} = "Do not overwrite me!"
            ```
            """,
            1,
            4,
        ),
        (
            FormatType.RST,
            """\
            .. click:run::
                :linenos:
                :lineno-start: 10

                # This should fail due to variable conflict.
                {var_name} = "Do not overwrite me!"
            """,
            1,
            6,
        ),
        (
            FormatType.MYST,
            """\
            ```{{click:run}}
            :linenos:
            :lineno-start: 10
            # This should fail due to variable conflict.
            {var_name} = "Do not overwrite me!"
            ```
            """,
            1,
            5,
        ),
        (
            FormatType.RST,
            """\
            .. click:run::
                :linenos:



                # This should fail due to variable conflict.
                {var_name} = "Do not overwrite me!"
            """,
            1,
            7,
        ),
        (
            FormatType.MYST,
            """\
            ```{{click:run}}
            :linenos:


            # This should fail due to variable conflict.
            {var_name} = "Do not overwrite me!"
            ```
            """,
            1,
            6,
        ),
        (
            FormatType.RST,
            """\
            .. click:run::
                :linenos:

                # This should fail due to variable conflict.
                {var_name} = "Do not overwrite me!"



            """,
            1,
            5,
        ),
        (
            FormatType.MYST,
            """\
            ```{{click:run}}
            :linenos:
            # This should fail due to variable conflict.
            {var_name} = "Do not overwrite me!"



            ```
            """,
            1,
            4,
        ),
    ],
    indirect=["sphinx_app_for_format"],
)
def test_directive_variable_conflict(
    var_name, sphinx_app_for_format, content, directive_lineno, error_lineno
):
    """Test that variable conflicts are properly detected in real Sphinx environment."""
    format_type = sphinx_app_for_format.format_type

    content = dedent(content).format(var_name=var_name)

    with pytest.raises(RuntimeError) as exc_info:
        sphinx_app_for_format.build_document(content)

    file_extension = format_type.value
    expected_pattern = (
        rf"Local variable '{var_name}' at .+index"
        + re.escape(file_extension)
        + rf":{directive_lineno}:click:run:{error_lineno} "
        + r"conflicts with the one automatically provided by the click:run directive\.\n"
        rf"Line: {var_name} = \"Do not overwrite me!\""
    )
    assert re.fullmatch(expected_pattern, str(exc_info.value))


@pytest.mark.parametrize(
    ("sphinx_app_for_format", "content", "failing_line", "suffix"),
    [
        pytest.param(
            FormatType.MYST,
            """\
            ```{click:source}
            from click import command, echo

            @command
            def harvest():
                echo("3 apples")
            ```

            ```{click:run}
            result = invoke(harvest)
            assert result.exit_code == 0
            assert result.output == "4 pears\\n"
            ```
            """,
            'assert result.output == "4 pears\\n"',
            "",
            id="myst-bare-assert",
        ),
        pytest.param(
            FormatType.RST,
            """\
            .. click:source::

                from click import command, echo

                @command
                def harvest():
                    echo("3 apples")

            .. click:run::

                result = invoke(harvest)
                assert "pears" in result.output, "no pears picked"
                assert result.exit_code == 0
            """,
            'assert "pears" in result.output, "no pears picked"',
            " (no pears picked)",
            id="rst-assert-with-message",
        ),
    ],
    indirect=["sphinx_app_for_format"],
)
def test_failed_assertion_names_its_document_line(
    sphinx_app_for_format, content, failing_line, suffix
):
    """A failed assertion of a block names its page and line.

    A parallel build prints the first line of the exception of a failed worker
    and nothing else, the way `sphinx.util.parallel` formats it.
    """
    content = dedent(content)
    doc_lineno = [line.strip() for line in content.splitlines()].index(failing_line) + 1

    with pytest.raises(AssertionError) as exc_info:
        sphinx_app_for_format.build_document(content)

    error = exc_info.value
    first_line = traceback.format_exception_only(type(error), error)[0].strip()
    assert re.fullmatch(
        r"AssertionError: .+index"
        + re.escape(sphinx_app_for_format.format_type.value)
        + rf":{doc_lineno}: click:run assertion failed: "
        + re.escape(failing_line + suffix),
        first_line,
    )
    assert isinstance(error.__cause__, AssertionError)


GENERATED_BLOCK_ANCHOR = "from click_extra import command, echo"
"""First body line of the ``GENERATED_BLOCK_LINE_CASES`` documents below.

The line a generated block is expected to be attributed to, located in the
document itself so editing a case moves the expectation with it.
"""

GENERATED_BLOCK_LINE_CASES = format_params(
    DirectiveTestCase(
        name="plain-body",
        format_type=FormatType.RST,
        document=f"""
            Title
            =====

            Filler paragraph.

            .. click:run::
               :emphasize-result-lines: 1

               {GENERATED_BLOCK_ANCHOR}

               @command
               def hello():
                   echo("Hello")

               invoke(hello, args=[])
        """,
    ),
    DirectiveTestCase(
        name="plain-body",
        format_type=FormatType.MYST,
        document=f"""
            # Title

            Filler paragraph.

            ```{{click:run}}
            :emphasize-result-lines: 1

            {GENERATED_BLOCK_ANCHOR}

            @command
            def hello():
                echo("Hello")

            invoke(hello, args=[])
            ```
        """,
    ),
    DirectiveTestCase(
        name="body-ending-on-blank-lines",
        format_type=FormatType.RST,
        document=f"""
            Title
            =====

            Filler paragraph.

            .. click:run::
               :emphasize-result-lines: 1

               {GENERATED_BLOCK_ANCHOR}

               @command
               def hello():
                   echo("Hello")

               invoke(hello, args=[])


            Trailer paragraph.
        """,
    ),
    DirectiveTestCase(
        name="body-ending-on-blank-lines",
        format_type=FormatType.MYST,
        document=f"""
            # Title

            Filler paragraph.

            ```{{click:run}}
            :emphasize-result-lines: 1

            {GENERATED_BLOCK_ANCHOR}

            @command
            def hello():
                echo("Hello")

            invoke(hello, args=[])


            ```
        """,
    ),
)


@pytest.mark.parametrize(
    ("sphinx_app_for_format", "test_case"),
    GENERATED_BLOCK_LINE_CASES,
    indirect=["sphinx_app_for_format"],
)
def test_generated_block_is_attributed_to_the_directive_body(
    sphinx_app_for_format, test_case
):
    """A block a directive generates is attributed to its first body line.

    The generated lines exist nowhere in the document, so the parser has to be
    told which document line to hang a diagnostic raised inside them on. Both
    formats must answer the same way, and neither is free to fall back on its
    own default: docutils numbers an unlabelled block from the top of the
    *file*, and ``myst-parser`` measures its offsets from the directive rather
    than the document.

    The last two cases carry both an option block and a body ending in blank
    lines, whose ``content_offset`` ``myst-parser`` ``5.1.0`` and older
    over-counted by one.
    """
    document = test_case.document
    sphinx_app_for_format.build_document(document)

    expected_line = next(
        number
        for number, line in enumerate(document.splitlines(), start=1)
        if line.strip() == GENERATED_BLOCK_ANCHOR
    )
    generated = sphinx_app_for_format.env.get_doctree("index").findall(
        nodes.literal_block
    )
    assert [block.line for block in generated] == [expected_line]


def test_exit_exception_percolate(sphinx_app):
    """Test directives that handle command errors and exit codes."""
    format_type = sphinx_app.format_type

    if format_type == FormatType.RST:
        content = dedent("""
            .. click:source::

                import sys

                from click import command, echo, option

                @command
                @option('--fail', is_flag=True, help='Force command to fail')
                def error_command(fail):
                    echo("Starting command...")
                    if fail:
                        echo("Something went wrong!", err=True)
                        sys.exit(1)
                    echo("Command completed successfully")

            .. click:run::

                # Test successful execution
                invoke(error_command, [])

            .. click:run::

                # Test failed execution
                try:
                    invoke(error_command, ['--fail'])
                except SystemExit as e:
                    echo(f"Command exited with code: {e.code}", err=True)
        """)
    elif format_type == FormatType.MYST:
        content = dedent("""
            ```{click:source}
            import sys

            from click import command, echo, option

            @command
            @option('--fail', is_flag=True, help='Force command to fail')
            def error_command(fail):
                echo("Starting command...")
                if fail:
                    echo("Something went wrong!", err=True)
                    sys.exit(1)
                echo("Command completed successfully")
            ```

            ```{click:run}
            # Test successful execution
            invoke(error_command, [])
            ```

            ```{click:run}
            # Test failed execution
            try:
                invoke(error_command, ['--fail'])
            except SystemExit as e:
                echo(f"Command exited with code: {e.code}", err=True)
            ```
        """)

    html_output = sphinx_app.build_document(content)

    assert (
        HTML["shell_session"]
        + '<span class="gp">$ </span>error<span class="w"> </span>--fail\n'
        + "Starting command...\n"
        + "Something went wrong!\n"
        + "</pre></div>"
    ) in html_output


def test_clickrunner_forces_color(monkeypatch):
    """``ClickRunner`` forces ``FORCE_COLOR`` so Rich-based CLIs colorize under ``NO_COLOR``.

    The runner already passes ``color=True`` (Click's color system). But rich-click
    renders help through Rich's ``Console``, gated on ``FORCE_COLOR``, which ``color=True``
    never reaches. The runner therefore also forces ``FORCE_COLOR`` (clearing the
    disabling vars) around the executed command, then restores the environment.
    """
    monkeypatch.setenv("NO_COLOR", "1")
    monkeypatch.delenv("FORCE_COLOR", raising=False)

    seen = {}

    @click.command()
    def probe():
        seen["FORCE_COLOR"] = os.environ.get("FORCE_COLOR")
        seen["NO_COLOR"] = os.environ.get("NO_COLOR")

    ClickRunner().invoke(probe, [])

    # Color was forced through Rich's system while the command ran...
    assert seen["FORCE_COLOR"] == "1"
    assert seen["NO_COLOR"] is None
    # ...and the build environment is restored afterwards.
    assert os.environ.get("FORCE_COLOR") is None
    assert os.environ["NO_COLOR"] == "1"


def test_clickrunner_sets_the_handlers_of_the_build_aside():
    """``ClickRunner`` takes the handlers it found on the root logger off it while
    a documented command runs, then puts them back.

    A build shares its process with Sphinx, its extensions and its theme. A
    handler one of them gave the root logger would print each record of the
    command a second time, which the shell of a reader never does.
    """
    root = logging.getLogger()
    build_handler = BufferingHandler(capacity=10)
    document_handler = BufferingHandler(capacity=10)
    seen = []

    @click.command()
    @verbosity_option
    def forecast():
        seen.extend(root.handlers)
        logging.getLogger("almanac").warning("Frost tonight.")

    root.addHandler(build_handler)
    try:
        runner = ClickRunner()
        # A handler the code of a document attaches is not one of the build.
        root.addHandler(document_handler)

        result = runner.invoke(forecast, [])

        assert result.exit_code == 0
        assert strip_ansi(result.stderr) == "warning: Frost tonight.\n"
        assert build_handler not in seen
        assert not build_handler.buffer
        assert document_handler in seen
        assert [r.getMessage() for r in document_handler.buffer] == ["Frost tonight."]
        # The build gets its handler back.
        assert build_handler in root.handlers
    finally:
        root.removeHandler(build_handler)
        root.removeHandler(document_handler)


@pytest.mark.parametrize(
    ("document_level", "expected"),
    (
        # The level of the build gives way to the default one of Python.
        pytest.param(None, logging.WARNING, id="level-of-the-build"),
        # A level the code of a document set is not one of the build.
        pytest.param(logging.DEBUG, logging.DEBUG, id="level-of-the-document"),
    ),
)
def test_clickrunner_sets_the_level_of_the_build_aside(document_level, expected):
    """``ClickRunner`` gives the root logger the default level while a documented
    command runs, where the build left another one, then gives that one back.

    A command leaves the root logger at the level it found. The level of the
    build would so let through what a command logs before its verbosity options
    apply, which the shell of a reader never prints.
    """
    root = logging.getLogger()
    saved_level = root.level
    seen = []

    def note(ctx, param, value):
        seen.append(root.level)

    # An eager option typed on the command line is processed before the eager
    # options left out of it, the verbosity one included.
    @click.command()
    @click.option(
        "--note", is_flag=True, is_eager=True, expose_value=False, callback=note
    )
    @verbosity_option
    def forecast():
        pass

    root.setLevel(logging.INFO)
    try:
        runner = ClickRunner()
        if document_level is not None:
            root.setLevel(document_level)
        level = root.level

        result = runner.invoke(forecast, ["--note"])

        assert result.exit_code == 0
        assert seen == [expected]
        assert root.level == level
    finally:
        root.setLevel(saved_level)


@pytest.mark.parametrize(
    ("capture", "renders"),
    (
        # No argument: defaults to "fd" on Unix (renders) and "sys" on Windows (no render).
        pytest.param(None, sys.platform != "win32"),
        # Explicit "fd": not supported on Windows (fd-backed streams require Unix fds).
        pytest.param(
            "fd",
            True,
            marks=pytest.mark.skipif(
                sys.platform == "win32",
                reason='capture="fd" is not supported on Windows.',
            ),
        ),
        ("sys", False),
    ),
)
def test_clickrunner_capture_mode_controls_fileno(capture, renders):
    """``ClickRunner(capture=...)`` decides whether a CLI calling ``fileno()`` renders.

    Click's ``"sys"`` mode backs the captured stream with an in-memory buffer whose
    ``fileno()`` raises :exc:`io.UnsupportedOperation`, so a documented command that
    re-opens its descriptor (a common UTF-8-on-Windows guard) aborts. ``"fd"`` (the
    default on Unix, also exposed as the ``click_extra_run_capture`` conf.py value)
    returns a copy of the original stdout descriptor, so the command runs and its
    ``click.echo`` output renders. What it writes through that copy does not, see
    ``test_clickrunner_captures_prep_path_stdout``. On Windows, where fd-backed
    streams are not supported, the default falls back to ``"sys"``.
    """

    @click.command()
    def probe():
        # A real CLI might re-open this descriptor to force an encoding before writing.
        sys.stdout.fileno()
        click.echo("papaya")

    result = ClickRunner(capture=capture).invoke(probe, [])

    if renders:
        assert result.exit_code == 0
        assert "papaya" in result.output
    else:
        assert result.exit_code != 0
        assert "papaya" not in result.output


@pytest.mark.parametrize(
    "capture",
    (
        # No argument: "fd" on Unix, "sys" on Windows.
        None,
        pytest.param(
            "fd", marks=skip_windows(reason='capture="fd" is not supported on Windows.')
        ),
        "sys",
    ),
)
def test_clickrunner_captures_prep_path_stdout(capture):
    """A command writing to ``-`` through ``prep_path`` renders in every capture mode.

    Under ``"fd"``, ``sys.stdout.fileno()`` returns a copy of the original stdout
    descriptor, so a stream opened on it writes past the capture.
    """

    @click.command()
    def harvest():
        stream = prep_path(Path("-"))
        try:
            click.echo("papaya", file=stream)
        finally:
            if stream is not sys.stdout:
                stream.close()

    result = ClickRunner(capture=capture).invoke(harvest, [])

    assert result.exit_code == 0
    assert result.output == "papaya\n"


@pytest.mark.parametrize(
    ("command_line", "expected"),
    (
        # A single word is the program, interpreter or not.
        ("my-cli", "my-cli"),
        ("python", "python"),
        # Every word of a multi-word program belongs to it.
        ("click-extra wrap", "click-extra wrap"),
        ("git remote add", "git remote add"),
        # An interpreter prefix names no program.
        ("python -m my_cli", "my_cli"),
        ("python3 -m my_cli", "my_cli"),
        ("python3.14 -m my_cli", "my_cli"),
        ("/usr/bin/python3 -m my_cli", "my_cli"),
        ("pypy3 -m my_cli", "my_cli"),
    ),
)
def test_program_from_command_line(command_line, expected):
    """Only an interpreter prefix is dropped from a displayed command line."""
    assert program_from_command_line(command_line) == expected


def test_clickrunner_keeps_a_multi_word_prog_name(monkeypatch):
    """A subcommand-shaped program name reaches the command it runs, whole."""
    monkeypatch.setenv("FORCE_COLOR", "0")

    @click.group()
    def parent():
        pass

    @parent.command()
    def child():
        """Do something."""
        click.echo(click.get_current_context().command_path)

    lines: list[str] = []
    ClickRunner().invoke(
        child,
        args=[],
        prog_name="parent child",
        _output_lines=lines,
    )
    assert lines[0] == "$ parent child"
    assert lines[1] == "parent child"


def test_clickrunner_prompt_inlines_environment_assignments(monkeypatch):
    """Variables are set on the invocation, the way the runner applies them.

    `CliRunner` scopes `env` to the one call, so an `export` line would advertise
    a persistence the next block does not inherit.
    """
    monkeypatch.setenv("FORCE_COLOR", "0")

    @click.command()
    def forecast():
        click.echo("18 degrees.")

    lines: list[str] = []
    ClickRunner().invoke(
        forecast,
        env={"WEATHER_UNITS": "celsius", "WEATHER_CITY": "Paris"},
        _output_lines=lines,
    )
    assert lines[0] == "$ WEATHER_CITY=Paris WEATHER_UNITS=celsius forecast"


def test_clickrunner_prompt_quotes_a_spaced_argument(monkeypatch):
    """An argument holding spaces stays the single token a reader must type."""
    monkeypatch.setenv("FORCE_COLOR", "0")

    @click.command()
    @click.option("--city")
    def forecast(city):
        click.echo(city)

    lines: list[str] = []
    ClickRunner().invoke(
        forecast,
        args=["--city", "Rio de Janeiro"],
        _output_lines=lines,
    )
    assert lines[0] == "$ forecast --city 'Rio de Janeiro'"


def test_clickrunner_hide_prompt_drops_the_invocation(monkeypatch):
    """`_show_prompt=False` leaves the output alone and drops the line above it."""
    monkeypatch.setenv("FORCE_COLOR", "0")

    @click.command()
    def forecast():
        click.echo("18 degrees.")

    lines: list[str] = []
    ClickRunner().invoke(
        forecast,
        env={"WEATHER_UNITS": "celsius"},
        _output_lines=lines,
        _show_prompt=False,
    )
    assert lines == ["18 degrees."]


@pytest.mark.parametrize("terminate_input", (False, True))
def test_clickrunner_prompt_past_the_input_aborts(monkeypatch, terminate_input):
    """A prompt reading past the end of the input aborts, as it does under Click.

    The read past the end returns no byte at all, which the echoing stream has
    to pass through rather than look for a `^D` in.
    """
    monkeypatch.setenv("FORCE_COLOR", "0")

    @click.command()
    def basket():
        first = click.prompt("First fruit")
        second = click.prompt("Second fruit")
        click.echo(f"{first} and {second}")

    lines: list[str] = []
    result = ClickRunner().invoke(
        basket,
        input=["apple"],
        terminate_input=terminate_input,
        _output_lines=lines,
    )
    assert result.exit_code == 1
    assert isinstance(result.exception, SystemExit)
    assert "First fruit: apple" in lines
    assert "Aborted!" in lines


@pytest.mark.parametrize(
    ("options", "prompted"),
    (
        pytest.param("", True, id="default"),
        pytest.param(":show-prompt:\n", True, id="show-prompt"),
        pytest.param(":hide-prompt:\n", False, id="hide-prompt"),
        # Last occurrence wins, mirroring the source and results flags.
        pytest.param(":hide-prompt:\n:show-prompt:\n", True, id="hide-then-show"),
    ),
)
def test_click_run_prompt_options(sphinx_app_myst, options, prompted):
    """`:show-prompt:` / `:hide-prompt:` gate the invocation line."""
    html = sphinx_app_myst.build_document(
        dedent("""
            ```{{click:source}}
            from click_extra import command, echo

            @command
            def greet():
                echo("Hello, papaya!")
            ```

            ```{{click:run}}
            {options}result = invoke(greet)
            ```
        """).format(options=options)
    )
    assert html
    # The output is rendered either way; only the prompt above it moves.
    assert "Hello, papaya!" in html
    assert ('<span class="gp">$ </span>greet' in html) is prompted


def test_click_run_output_holding_a_fence_stays_in_its_block(sphinx_app_myst):
    """Output carrying a code fence of its own renders whole in the result block.

    A fixed three-backtick fence closes on the output's own bare fence line, and
    MyST then parses the rest of the output as part of the page.
    """
    html = sphinx_app_myst.build_document(
        dedent("""
            ```{click:source}
            from click_extra import command, echo

            FENCE = "`" * 3

            @command
            def recipe():
                echo("## Pancakes")
                echo(f"{FENCE}text")
                echo("flour, eggs, milk")
                echo(FENCE)
                echo("## Steps")
                echo("Whisk, then fry.")
            ```

            ```{click:run}
            result = invoke(recipe)
            ```
        """)
    )
    assert html
    results = html[html.index(HTML["shell_session"]) :]
    results = results[: results.index("</pre>")]
    assert "Whisk, then fry." in results
    assert 'id="steps"' not in html


@pytest.mark.parametrize(
    ("lines", "fence"),
    (
        pytest.param([], "```", id="empty"),
        pytest.param(["Sunny, 24 degrees."], "```", id="no-backtick"),
        pytest.param(["``short``"], "```", id="short-run"),
        pytest.param(["```"], "````", id="bare-fence"),
        pytest.param(["  ````toml", "````"], "`````", id="indented-long-fence"),
    ),
)
def test_code_fence_outgrows_the_fences_it_wraps(lines, fence):
    """The fence is one backtick longer than any run opening a line, at least three."""
    assert _code_fence(lines) == fence


def test_click_run_hide_prompt_reaches_the_screenshot(sphinx_app_myst):
    """A capture is drawn from the same lines, so it loses the prompt too."""
    sphinx_app_myst.build_document(
        dedent("""
            ```{click:source}
            from click_extra import command, echo

            @command
            def greet():
                echo("Hello, papaya!")
            ```

            ```{click:run}
            :hide-prompt:
            :screenshot: bare-greet-screen
            :screenshot-preset: windows
            result = invoke(greet)
            ```
        """)
    )

    asset = Path(sphinx_app_myst.app.srcdir) / "assets" / "bare-greet-screen.svg"
    svg = asset.read_text(encoding="UTF-8")
    assert "Hello," in svg
    # Neither this platform's sigil nor the one the preset would have swapped in.
    assert "$&#160;greet" not in svg
    assert "PS&#160;C:\\&gt;" not in svg


def test_click_run_screenshot_writes_the_asset(sphinx_app_myst):
    """``:screenshot:`` writes the capture beside the documentation.

    The image is a side effect: the page keeps its results code block, which
    inside Sphinx beats an image by staying selectable and searchable.
    """
    html_output = sphinx_app_myst.build_document(
        dedent("""
            ```{click:source}
            from click_extra import command, echo

            @command
            def greet():
                echo("Hello, papaya!")
            ```

            ```{click:run}
            :screenshot: greet-screen
            result = invoke(greet)
            ```
        """)
    )

    asset = Path(sphinx_app_myst.app.srcdir) / "assets" / "greet-screen.svg"
    assert asset.exists(), "the capture was not written"
    svg = asset.read_text(encoding="UTF-8")
    # `unique_id` is pinned to the asset name, so a regenerated capture diffs
    # line by line instead of renaming every CSS class.
    assert "greet-screen-r1" in svg
    assert "papaya" in svg
    # The results block is still rendered, rather than swapped for the image.
    assert "papaya" in html_output


ANIMATED_SOURCE = """
    ```{click:source}
    :hide-source:
    from click_extra import SPINNERS, Spinner, Style, command, echo

    @command
    def greet():
        echo("Hello, papaya!")

    steeping = Spinner("Steeping", spinner=SPINNERS["moon"], style=Style(fg="green"))
    ```
"""
"""A spinner and a CLI, seeded for the animated-capture blocks below."""


def test_click_run_screenshot_animate_stacks_a_spinner(sphinx_app_myst):
    """``:screenshot-animate:`` draws every frame of the spinner it names.

    The frames and the interval are taken off the spinner itself, so the picture
    and the animation cannot disagree about either.
    """
    sphinx_app_myst.build_document(
        dedent(ANIMATED_SOURCE)
        + dedent("""
            ```{click:run}
            :screenshot: steeping-screen
            :screenshot-animate: steeping
            result = invoke(greet)
            ```
        """)
    )

    asset = Path(sphinx_app_myst.app.srcdir) / "assets" / "steeping-screen.svg"
    svg = asset.read_text(encoding="UTF-8")
    frame_count = len(SPINNERS["moon"].frames)
    assert len(re.findall(r'class="steeping-screen-f\d+"', svg)) == frame_count
    assert svg.count("@keyframes ") == frame_count
    assert "prefers-reduced-motion" in svg
    # The block's own results are not what the picture shows.
    assert "papaya" not in svg
    # Chrome is drawn once, whatever the frame count.
    assert svg.count("<clipPath") == 1


def test_click_run_screenshot_animate_defines_every_class_it_uses(sphinx_app_myst):
    """No frame names a class the animated capture leaves undefined.

    A frame whose rules are missing does not vanish: it falls back to the
    presentation attributes and draws in the wrong face and the wrong color,
    which reads as the animation resetting its styling once a cycle.
    """
    sphinx_app_myst.build_document(
        dedent(ANIMATED_SOURCE)
        + dedent("""
            ```{click:run}
            :screenshot: styled-steeping-screen
            :screenshot-animate: steeping
            result = invoke(greet)
            ```
        """)
    )

    asset = Path(sphinx_app_myst.app.srcdir) / "assets" / "styled-steeping-screen.svg"
    svg = asset.read_text(encoding="UTF-8")
    block = re.search(r"<style>(.*?)</style>", svg, re.DOTALL)
    assert block
    stylesheet = block.group(1)
    used = set(re.findall(r'class="([\w-]+)"', svg))
    defined = set(re.findall(r"\.([\w-]+)\s*\{", stylesheet))
    assert not used - defined, f"undefined: {sorted(used - defined)}"


def test_click_run_screenshot_animate_accepts_bare_frames(sphinx_app_myst):
    """A sequence of texts animates too, timed by ``:screenshot-interval:``."""
    sphinx_app_myst.build_document(
        dedent(ANIMATED_SOURCE)
        + dedent("""
            ```{click:run}
            :screenshot: pears-screen
            :screenshot-animate: ["one pear", "two pears", "three pears"]
            :screenshot-interval: 0.25
            result = invoke(greet)
            ```
        """)
    )

    asset = Path(sphinx_app_myst.app.srcdir) / "assets" / "pears-screen.svg"
    svg = asset.read_text(encoding="UTF-8")
    assert len(re.findall(r'class="pears-screen-f\d+"', svg)) == 3
    # Three frames of a quarter second each cycle in three quarters of one.
    assert "0.75s" in svg


def test_click_run_screenshot_line_numbers_give_every_frame_one_gutter(
    sphinx_app_myst,
):
    """A frame reaching ten rows does not push its text a cell to the right.

    Each frame counts its own rows, from one. Numbered on its own, the nine-row
    frame aligns its numbers on one digit and the ten-row frame on two, so
    every row moves between the two frames.
    """
    sphinx_app_myst.build_document(
        dedent("""
            ```{click:source}
            :hide-source:
            crates = [
                "\\n".join(f"crate {crate}" for crate in range(rows))
                for rows in (9, 10)
            ]
            ```

            ```{click:run}
            :screenshot: crates-screen
            :screenshot-animate: crates
            :screenshot-interval: 0.25
            :screenshot-line-numbers:
            :hide-results:
            assert len(crates) == 2
            ```
        """)
    )

    asset = Path(sphinx_app_myst.app.srcdir) / "assets" / "crates-screen.svg"
    columns = {
        round(float(offset) / CELL_WIDTH)
        for offset, content in re.findall(
            r'<text [^>]*\bx="([\d.]+)"[^>]*>([^<]*)</text>',
            asset.read_text(encoding="UTF-8"),
        )
        if unescape(content).replace("\N{NO-BREAK SPACE}", " ") == "crate 0"
    }
    # Two digits and the rule, ` 1 │ `, in front of the first row of both.
    assert columns == {5}


def test_click_run_screenshot_animate_bare_frames_need_an_interval(sphinx_app_myst):
    """Bare frames carry no timing of their own, so one has to be stated."""
    content = dedent(ANIMATED_SOURCE) + dedent("""
        ```{click:run}
        :screenshot: untimed-screen
        :screenshot-animate: ["one pear", "two pears"]
        result = invoke(greet)
        ```
    """)

    with pytest.raises(ValueError, match="screenshot-interval"):
        sphinx_app_myst.build_document(content)


def test_click_run_screenshot_animate_rejects_a_foreign_subject(sphinx_app_myst):
    """Something that is neither a spinner nor frames fails the build."""
    content = dedent(ANIMATED_SOURCE) + dedent("""
        ```{click:run}
        :screenshot: foreign-screen
        :screenshot-animate: 42
        result = invoke(greet)
        ```
    """)

    with pytest.raises(TypeError, match="neither a Spinner nor a sequence"):
        sphinx_app_myst.build_document(content)


def test_click_run_screenshot_animate_is_deterministic(sphinx_app_myst):
    """A declared subject composes the same lines on every build.

    This is what lets an animated capture be committed at all: a recording would
    time its frames a little differently on every run and dirty the tree.
    """
    content = dedent(ANIMATED_SOURCE) + dedent("""
        ```{click:run}
        :screenshot: stable-screen
        :screenshot-animate: steeping
        result = invoke(greet)
        ```
    """)

    asset = Path(sphinx_app_myst.app.srcdir) / "assets" / "stable-screen.svg"
    sphinx_app_myst.build_document(content)
    first = asset.read_text(encoding="UTF-8")
    sphinx_app_myst.build_document(content)
    assert asset.read_text(encoding="UTF-8") == first


def test_click_run_screenshot_animate_rewrites_a_declared_asset(sphinx_app_myst):
    """A declared animation is regenerated on every build, like any capture.

    It composes the same lines every time, so the file only changes with the
    code, and regenerating it is what keeps the asset from drifting away from
    that code. Gating the write on what the animation *is* would freeze out
    every change to how it is *drawn*.
    """
    content = dedent(ANIMATED_SOURCE) + dedent("""
        ```{click:run}
        :screenshot: declared-screen
        :screenshot-animate: steeping
        result = invoke(greet)
        ```
    """)
    asset = Path(sphinx_app_myst.app.srcdir) / "assets" / "declared-screen.svg"

    sphinx_app_myst.build_document(content)
    first = asset.read_text(encoding="UTF-8")
    asset.write_text(first + "<!-- stale -->", encoding="UTF-8")

    sphinx_app_myst.build_document(content)
    assert asset.read_text(encoding="UTF-8") == first, "the asset was not rewritten"


def test_click_run_screenshot_animate_carries_a_presentation_change(sphinx_app_myst):
    """Restating how an animation is drawn reaches the committed asset.

    The frames are untouched by a margin, so nothing about what the animation
    *is* moves. The picture still has to change.
    """
    asset = Path(sphinx_app_myst.app.srcdir) / "assets" / "restyled-screen.svg"

    def build(margin):
        sphinx_app_myst.build_document(
            dedent(ANIMATED_SOURCE)
            + dedent(f"""
                ```{{click:run}}
                :screenshot: restyled-screen
                :screenshot-animate: steeping
                :screenshot-margin: {margin}
                result = invoke(greet)
                ```
            """)
        )
        return asset.read_text(encoding="UTF-8")

    assert build(8) != build(48)


@pytest.mark.parametrize(
    ("name", "options"),
    (
        pytest.param("unchanged-screen", (), id="still"),
        pytest.param(
            "unchanged-steeping-screen",
            (":screenshot-animate: steeping",),
            id="animation",
        ),
    ),
)
def test_click_run_screenshot_leaves_an_unchanged_asset_alone(
    sphinx_app_myst, name, options
):
    """A rebuild drawing the same capture does not write the file again.

    Writing the same bytes would still move the modification time of the file,
    which a tool watching the documentation tree reads as a change. A capture
    that differs is still written.
    """
    block = ("```{click:run}", f":screenshot: {name}", *options, "invoke(greet)", "```")
    content = dedent(ANIMATED_SOURCE) + "\n" + "\n".join(block) + "\n"
    asset = Path(sphinx_app_myst.app.srcdir) / "assets" / f"{name}.svg"

    sphinx_app_myst.build_document(content)
    drawn = asset.read_text(encoding="UTF-8")
    # A timestamp far in the past, so a rewrite shows on a coarse clock too.
    past = 1_000_000_000 * 10**9
    os.utime(asset, ns=(past, past))

    sphinx_app_myst.build_document(content)
    assert asset.stat().st_mtime_ns == past, "the unchanged capture was written"

    asset.write_text(drawn + "<!-- stale -->", encoding="UTF-8")
    sphinx_app_myst.build_document(content)
    assert asset.read_text(encoding="UTF-8") == drawn, "the stale capture was kept"


RECORDED_SOURCE = """
    ```{click:source}
    :hide-source:
    from click_extra.capture.recording import Frame

    kettle = [Frame("filling", 0.2), Frame("boiled", 0.2)]
    ```
"""
"""A stand-in recording: frames carrying their own durations, as one does."""


def test_click_run_screenshot_record_writes_once(sphinx_app_myst):
    """A recorded animation is written the first time and then left alone.

    Which spinner glyph pairs with which screen is settled by the scheduler, so
    a recording cannot be reproduced and rewriting it would dirty the working
    tree for nothing anyone did.
    """
    content = dedent(RECORDED_SOURCE) + dedent("""
        ```{click:run}
        :screenshot: kettle-screen
        :screenshot-record: kettle
        :hide-results:
        assert kettle
        ```
    """)
    asset = Path(sphinx_app_myst.app.srcdir) / "assets" / "kettle-screen.svg"

    sphinx_app_myst.build_document(content)
    marked = asset.read_text(encoding="UTF-8").replace(
        "</svg>", "<!-- as it was recorded --></svg>"
    )
    asset.write_text(marked, encoding="UTF-8")

    sphinx_app_myst.build_document(content)
    assert asset.read_text(encoding="UTF-8") == marked


def test_click_run_screenshot_record_holds_its_last_frame(sphinx_app_myst):
    """A recording pauses on its final screen before starting over.

    An animation that ends somewhere is worth reading, and a loop restarting the
    instant it arrives never lets anyone.
    """
    asset = Path(sphinx_app_myst.app.srcdir) / "assets" / "held-screen.svg"
    sphinx_app_myst.build_document(
        dedent(RECORDED_SOURCE)
        + dedent("""
            ```{click:run}
            :screenshot: held-screen
            :screenshot-record: kettle
            :hide-results:
            assert kettle
            ```
        """)
    )

    # Two frames of 0.2s, the last held two seconds, then a 0.6s blank beat.
    svg = asset.read_text(encoding="UTF-8")
    assert "period=3s" in svg
    assert "3s step-end" in svg


def test_click_run_screenshot_hold_overrides_the_pause(sphinx_app_myst):
    """`:screenshot-hold:` states the pause a page would rather have."""
    asset = Path(sphinx_app_myst.app.srcdir) / "assets" / "brief-screen.svg"
    sphinx_app_myst.build_document(
        dedent(RECORDED_SOURCE)
        + dedent("""
            ```{click:run}
            :screenshot: brief-screen
            :screenshot-record: kettle
            :screenshot-hold: 0
            :hide-results:
            assert kettle
            ```
        """)
    )

    # The recorded frames alone, plus the blank beat closing the cycle.
    assert "period=1s" in asset.read_text(encoding="UTF-8")


STEEPING_SOURCE = """
    ```{click:source}
    :hide-source:
    from click_extra.capture.recording import Frame

    steeping = [Frame("filling", 0.2), Frame("heating", 0.2), Frame("boiled", 0.2)]
    ```
"""
"""A stand-in recording of three screens, for a block to start into."""


@pytest.mark.parametrize(
    ("options", "kept", "dropped", "period"),
    (
        # A tenth of a second left of the cut screen, the whole last one, then
        # the two second hold and the closing blank beat.
        pytest.param(
            ":screenshot-start: 0.3", ("heating", "boiled"), ("filling",), "2.9s"
        ),
        # The whole first screen and a tenth of the second, then the same.
        pytest.param(
            ":screenshot-end: 0.3", ("filling", "heating"), ("boiled",), "2.9s"
        ),
        # A tenth, the whole middle screen and a tenth, then the same.
        pytest.param(
            ":screenshot-start: 0.1\n:screenshot-end: 0.5",
            ("filling", "heating", "boiled"),
            (),
            "3s",
        ),
    ),
    ids=("start", "end", "both"),
)
def test_click_run_screenshot_keeps_a_slice_of_a_recording(
    sphinx_app_myst, options, kept, dropped, period
):
    """`:screenshot-start:` and `:screenshot-end:` keep the screens between them."""
    asset = Path(sphinx_app_myst.app.srcdir) / "assets" / "steeping-screen.svg"
    sphinx_app_myst.build_document(
        dedent(STEEPING_SOURCE)
        + "\n```{click:run}\n:screenshot: steeping-screen\n"
        + ":screenshot-record: steeping\n"
        + options
        + "\n:hide-results:\nassert steeping\n```\n"
    )

    svg = asset.read_text(encoding="UTF-8")
    for text in kept:
        assert text in svg
    for text in dropped:
        assert text not in svg
    assert f"period={period}" in svg


@pytest.mark.parametrize(
    ("options", "message"),
    (
        pytest.param(
            ":screenshot-record: steeping\n:screenshot-start: 5",
            "drops the whole recording",
            id="past-the-end",
        ),
        pytest.param(
            ":screenshot-animate: names\n:screenshot-interval: 0.2\n"
            ":screenshot-start: 0.1",
            "no recorded Frame",
            id="declared-frames",
        ),
        pytest.param(
            ":screenshot-record: steeping\n:screenshot-start: 0.4\n"
            ":screenshot-end: 0.3",
            "is not after",
            id="end-before-start",
        ),
        pytest.param(
            ":screenshot-animate: names\n:screenshot-interval: 0.2\n"
            ":screenshot-end: 0.3",
            "no recorded Frame",
            id="declared-frames-end",
        ),
    ),
)
def test_click_run_screenshot_start_refuses_what_it_cannot_cut(
    sphinx_app_myst, options, message
):
    """A start past the recording, or into frames nobody recorded, fails the build."""
    content = (
        dedent(STEEPING_SOURCE)
        + "\n```{click:source}\n:hide-source:\nnames = ['kettle', 'teapot']\n```\n"
        + "\n```{click:run}\n:screenshot: refused-screen\n"
        + options
        + "\n:hide-results:\nassert steeping\n```\n"
    )
    with pytest.raises(ValueError, match=message):
        sphinx_app_myst.build_document(content)


@pytest.mark.parametrize(
    ("argument", "expected"),
    (("0", 0.0), ("2.5", 2.5), ("-1", None), ("soon", None)),
)
def test_click_run_screenshot_start_takes_zero_or_more(argument, expected):
    """A start time is zero or more seconds, and anything else fails the build."""
    parse = ClickDirective.option_spec["screenshot-start"]
    if expected is None:
        with pytest.raises(ValueError):
            parse(argument)
    else:
        assert parse(argument) == expected


def test_click_run_screenshot_blank_closes_the_cycle(sphinx_app_myst):
    """A recording ends on an empty beat, so the loop's turnover is visible.

    Without it, a loop jumping from its last frame back to its first reads as
    one long animation doing something odd rather than as a repetition.
    """
    asset = Path(sphinx_app_myst.app.srcdir) / "assets" / "blanked-screen.svg"
    sphinx_app_myst.build_document(
        dedent(RECORDED_SOURCE)
        + dedent("""
            ```{click:run}
            :screenshot: blanked-screen
            :screenshot-record: kettle
            :hide-results:
            assert kettle
            ```
        """)
    )

    svg = asset.read_text(encoding="UTF-8")
    stills = [svg_to_lines(still) for still in played_frames(svg, "blanked-screen")]
    assert stills[-1] == [], "the cycle closes on nothing"
    # A frame drawing nothing is never what a still falls back to.
    assert svg_to_lines(poster_frame(svg)) == stills[-2]


def test_click_run_screenshot_speed_scales_the_recorded_frames(sphinx_app_myst):
    """`:screenshot-speed:` replays faster, leaving the pauses as stated.

    The pauses are how long a reader is given, not part of what is replayed, so
    they are stated in real seconds and speed does not touch them.
    """
    asset = Path(sphinx_app_myst.app.srcdir) / "assets" / "quick-screen.svg"
    sphinx_app_myst.build_document(
        dedent(RECORDED_SOURCE)
        + dedent("""
            ```{click:run}
            :screenshot: quick-screen
            :screenshot-record: kettle
            :screenshot-speed: 2
            :hide-results:
            assert kettle
            ```
        """)
    )

    # Two 0.2s frames replayed at double speed, then the 2s hold and 0.6s blank.
    assert "period=2.8s" in asset.read_text(encoding="UTF-8")


def test_click_run_screenshot_emphasize_lines_bands_a_still(sphinx_app_myst):
    """`:screenshot-emphasize-lines:` draws a band behind the lines it names."""
    sphinx_app_myst.build_document(
        dedent("""
            ```{click:source}
            from click_extra import command, echo

            @command
            def stock():
                for fruit in ("apples", "bread", "cheese", "damsons"):
                    echo(f"{fruit} shelved")
            ```

            ```{click:run}
            :screenshot: banded-screen
            :screenshot-emphasize-lines: 2,4-5
            result = invoke(stock)
            ```
        """)
    )

    asset = Path(sphinx_app_myst.app.srcdir) / "assets" / "banded-screen.svg"
    svg = asset.read_text(encoding="UTF-8")
    group = re.search(r'<g clip-path="url\(#[\w-]+-window\)">(.*?)</g>', svg)
    assert group, "the bands are clipped to the window"
    bands = re.findall(r'<rect fill="(#[0-9a-f]+)"[^>]*\by="([\d.]+)"', group.group(1))
    assert len(bands) == 3, "one band per emphasized line"
    # All three share the one blended shade, and none sits on the first line.
    assert len({fill for fill, _ in bands}) == 1
    assert "0" not in {offset for _, offset in bands}


def test_click_run_screenshot_emphasize_lines_bands_an_animation(sphinx_app_myst):
    """A band marks a row of the screen, so an animation keeps it throughout.

    Drawn once behind every frame rather than per frame: the emphasis is on the
    row, not on whatever a given frame happened to put there.
    """
    sphinx_app_myst.build_document(
        dedent(RECORDED_SOURCE)
        + dedent("""
            ```{click:run}
            :screenshot: banded-animation-screen
            :screenshot-record: kettle
            :screenshot-emphasize-lines: 1
            :hide-results:
            assert kettle
            ```
        """)
    )

    asset = Path(sphinx_app_myst.app.srcdir) / "assets" / "banded-animation-screen.svg"
    svg = asset.read_text(encoding="UTF-8")
    banded = {
        int(index)
        for index, drawn in re.findall(
            r'<g class="banded-animation-screen-f(\d+)"[^>]*'
            r'clip-path="url\(#[\w-]+-window\)">(.*?)</g>',
            svg,
            re.DOTALL,
        )
        if "<rect" in drawn
    }
    # Both recorded frames draw the first row; the blank closing the cycle does
    # not, so it carries no band either.
    assert banded == {0, 1}


def test_click_run_screenshot_emphasize_lines_rejects_a_line_that_is_not_there(
    sphinx_app_myst,
):
    """Naming a line the capture never drew fails the build rather than passing."""
    content = dedent("""
        ```{click:source}
        from click_extra import command, echo

        @command
        def stock():
            echo("apples shelved")
        ```

        ```{click:run}
        :screenshot: overreach-screen
        :screenshot-emphasize-lines: 40
        result = invoke(stock)
        ```
    """)

    with pytest.raises(ValueError, match="emphasize line 40"):
        sphinx_app_myst.build_document(content)


def test_click_run_screenshot_background(sphinx_app_myst):
    """``:screenshot-background:`` draws the capture on the chrome it names."""
    sphinx_app_myst.build_document(
        dedent("""
            ```{click:source}
            from click_extra import command, echo

            @command
            def greet():
                echo("Hello, papaya!")
            ```

            ```{click:run}
            :screenshot: pale-greet-screen
            :screenshot-background: light
            result = invoke(greet)
            ```
        """)
    )

    asset = Path(sphinx_app_myst.app.srcdir) / "assets" / "pale-greet-screen.svg"
    svg = asset.read_text(encoding="UTF-8")
    assert CAPTURE_PALETTES[TerminalBackground.LIGHT].background in svg
    assert CAPTURE_PALETTES[TerminalBackground.DARK].background not in svg


def test_click_run_screenshot_columns_auto(sphinx_app_myst):
    """``:screenshot-columns: auto`` widens the image to what the block printed.

    Click wraps a CLI's own text at its fixed width whatever the option says.
    What it decides is the picture, and a line the CLI never wrapped (the prompt
    of a long invocation) is the one that needs the room.
    """
    source = dedent("""
        ```{{click:source}}
        from click_extra import command, echo

        @command
        def chant():
            echo("papaya " * 20)
        ```

        ```{{click:run}}
        :screenshot: {name}
        {options}
        result = invoke(chant)
        ```
    """)
    assets = Path(sphinx_app_myst.app.srcdir) / "assets"

    sphinx_app_myst.build_document(
        source.format(name="pinned-chant-screen", options="")
    )
    sphinx_app_myst.build_document(
        source.format(name="wide-chant-screen", options=":screenshot-columns: auto")
    )

    widths = {}
    for name in ("pinned-chant-screen", "wide-chant-screen"):
        svg = (assets / f"{name}.svg").read_text(encoding="UTF-8")
        match = re.search(r'viewBox="0 0 (?P<width>[\d.]+)', svg)
        assert match
        widths[name] = float(match["width"])
    assert widths["wide-chant-screen"] > widths["pinned-chant-screen"]


@pytest.mark.parametrize("value", ("beige", "0", "-3", "12"))
def test_click_run_screenshot_columns_rejects_an_unusable_width(value):
    """A width narrower than the floor, or no width at all, is a build error.

    The option reads through the parser the capture commands share, so the two
    reject the same widths with the same words.
    """
    with pytest.raises(ValueError):
        ClickDirective.option_spec["screenshot-columns"](value)


def test_click_run_screenshot_frame_options(sphinx_app_myst):
    """The `:screenshot-*:` options restate the window, the title included.

    The hex color is quoted because a directive's options are read as YAML,
    where an unquoted `#` opens a comment and leaves the option empty.
    """
    sphinx_app_myst.build_document(
        dedent("""
            ```{click:source}
            from click_extra import command, echo

            @command
            def greet():
                echo("Hello, papaya!")
            ```

            ```{click:run}
            :screenshot: framed-greet-screen
            :screenshot-title: greeter
            :screenshot-backdrop: "#1f6feb"
            :screenshot-border: red
            :screenshot-border-width: 3
            :screenshot-radius: 0
            result = invoke(greet)
            ```
        """)
    )

    asset = Path(sphinx_app_myst.app.srcdir) / "assets" / "framed-greet-screen.svg"
    svg = asset.read_text(encoding="UTF-8")
    assert 'stroke="red"' in svg
    assert 'stroke-width="3"' in svg
    assert 'rx="0"' in svg
    assert 'fill="#1f6feb"' in svg
    assert "greeter" in svg


def test_click_run_screenshot_preset_swaps_the_prompt(sphinx_app_myst):
    """A capture drawn as another terminal prompts the way that one does.

    A block runs under a documentation build, so its own prompt is this
    platform's `$`. The picture is of a Windows terminal, whose shell prompts
    with something else entirely.
    """
    sphinx_app_myst.build_document(
        dedent("""
            ```{click:source}
            from click_extra import command, echo

            @command
            def greet():
                echo("Hello, papaya!")
            ```

            ```{click:run}
            :screenshot: windows-greet-screen
            :screenshot-preset: windows
            result = invoke(greet)
            ```
        """)
    )

    asset = Path(sphinx_app_myst.app.srcdir) / "assets" / "windows-greet-screen.svg"
    svg = asset.read_text(encoding="UTF-8")
    assert "PS&#160;C:\\&gt;&#160;greet" in svg
    assert "Cascadia Code" in svg
    # Campbell's background, and the square corners Windows draws.
    assert 'fill="#0c0c0c"' in svg
    assert 'rx="0"' in svg


def test_click_run_screenshot_preset_defaults_to_the_project_wide_one(sphinx_app_myst):
    """A project drawing every capture as the same terminal states it once."""
    sphinx_app_myst.app.config.click_extra_screenshot_preset = "linux"
    sphinx_app_myst.build_document(
        dedent("""
            ```{click:source}
            from click_extra import command, echo

            @command
            def greet():
                echo("Hello, papaya!")
            ```

            ```{click:run}
            :screenshot: gnome-greet-screen
            result = invoke(greet)
            ```
        """)
    )

    asset = Path(sphinx_app_myst.app.srcdir) / "assets" / "gnome-greet-screen.svg"
    svg = asset.read_text(encoding="UTF-8")
    assert "Ubuntu Mono" in svg
    # Tango's dark background, and the strip GNOME paints over it.
    assert 'fill="#2e3436"' in svg
    assert 'fill="#303030"' in svg


def test_click_run_screenshot_carries_no_watermark_by_default(sphinx_app_myst):
    """A capture a `click:run` block writes carries no credit line by default.

    The `screenshot` command credits click-extra on every image it writes. A
    block's image sits on a page that already says what drew it.
    """
    sphinx_app_myst.build_document(
        dedent("""
            ```{click:source}
            from click_extra import command, echo

            @command
            def greet():
                echo("Hello, papaya!")
            ```

            ```{click:run}
            :screenshot: unmarked-greet-screen
            result = invoke(greet)
            ```
        """)
    )

    asset = Path(sphinx_app_myst.app.srcdir) / "assets" / "unmarked-greet-screen.svg"
    assert "watermark" not in asset.read_text(encoding="UTF-8")


def test_click_run_screenshot_watermark(sphinx_app_myst):
    """A project wanting its captures credited states the line once."""
    sphinx_app_myst.app.config.click_extra_screenshot_watermark = "pantry 1.4.2"
    sphinx_app_myst.build_document(
        dedent("""
            ```{click:source}
            from click_extra import command, echo

            @command
            def greet():
                echo("Hello, papaya!")
            ```

            ```{click:run}
            :screenshot: credited-greet-screen
            result = invoke(greet)
            ```

            ```{click:run}
            :screenshot: recredited-greet-screen
            :screenshot-watermark: shot on a Tuesday
            result = invoke(greet)
            ```
        """)
    )

    assets = Path(sphinx_app_myst.app.srcdir) / "assets"
    project_wide = (assets / "credited-greet-screen.svg").read_text(encoding="UTF-8")
    assert '<text class="watermark"' in project_wide
    assert "pantry 1.4.2" in project_wide
    # A block naming its own mark keeps it.
    per_block = (assets / "recredited-greet-screen.svg").read_text(encoding="UTF-8")
    assert "shot on a Tuesday" in per_block
    assert "pantry 1.4.2" not in per_block


def test_click_run_screenshot_opacity(sphinx_app_myst):
    """A see-through window lets the page it is laid on show through its body."""
    sphinx_app_myst.build_document(
        dedent("""
            ```{click:source}
            from click_extra import command, echo

            @command
            def greet():
                echo("Hello, papaya!")
            ```

            ```{click:run}
            :screenshot: glassy-greet-screen
            :screenshot-opacity: 0.4
            result = invoke(greet)
            ```
        """)
    )

    asset = Path(sphinx_app_myst.app.srcdir) / "assets" / "glassy-greet-screen.svg"
    assert 'fill-opacity="0.4"' in asset.read_text(encoding="UTF-8")


@pytest.mark.parametrize("argument", ("-0.1", "1.5", "opaque"))
def test_click_run_screenshot_opacity_rejects_what_is_not_one(argument):
    """Anything outside the zero-to-one range fails the build instead of clamping."""
    with pytest.raises(ValueError):
        _screenshot_opacity(argument)


@pytest.mark.parametrize(
    "option",
    (
        "screenshot-end",
        "screenshot-interval",
        "screenshot-quantum",
        "screenshot-speed",
        "screenshot-submit",
        "screenshot-typing",
    ),
)
@pytest.mark.parametrize(
    ("argument", "expected"),
    (
        ("0.25", 0.25),
        ("2", 2.0),
        ("0", None),
        ("-1", None),
        ("brisk", None),
    ),
)
def test_click_run_screenshot_timing_options_take_a_positive_number(
    option, argument, expected
):
    """A duration, a pace or a speed of zero or less fails the build."""
    parse = ClickDirective.option_spec[option]
    if expected is None:
        with pytest.raises(ValueError):
            parse(argument)
    else:
        assert parse(argument) == expected


def test_click_run_screenshot_background_rejects_an_unknown_chrome():
    """A typo names the chromes it could have been, instead of drawing a default."""
    with pytest.raises(ValueError, match=r'"dark".+"light"'):
        _screenshot_background("beige")


HARVEST_SOURCE = dedent("""
    ```{click:source}
    :hide-source:
    from click_extra import command, echo

    crates = ("apples", "pears")

    @command
    def harvest():
        echo("apples")
    ```

""")
"""A page defining a CLI, for a `click:run` block below it to picture."""


@pytest.mark.parametrize(
    "animation",
    ((), (":screenshot-animate: crates", ":screenshot-interval: 0.5")),
    ids=("still", "animated"),
)
def test_click_run_screenshot_takes_a_palette_and_a_font(sphinx_app_myst, animation):
    """`:screenshot-palette:` and `:screenshot-font:` reach the picture.

    The scheme is read relative to the page and noted as one of its
    dependencies, so editing the scheme rebuilds the page.
    """
    srcdir = Path(sphinx_app_myst.app.srcdir)
    (srcdir / "orchard.json").write_text(json.dumps(ORCHARD_SCHEME), encoding="UTF-8")
    options = (
        ":screenshot: orchard-screen",
        ":screenshot-palette: orchard.json",
        ":screenshot-font: JetBrains Mono",
        *animation,
    )
    sphinx_app_myst.build_document(
        HARVEST_SOURCE
        + "```{click:run}\n"
        + "\n".join(options)
        + "\nresult = invoke(harvest)\nassert result.exit_code == 0\n```\n"
    )

    svg = (srcdir / "assets" / "orchard-screen.svg").read_text(encoding="UTF-8")
    assert 'fill="#1e1e2e"' in svg
    assert "font-family: 'JetBrains Mono', monospace;" in svg
    dependencies = sphinx_app_myst.app.env.dependencies["index"]
    assert "orchard.json" in {Path(dependency).name for dependency in dependencies}


def test_click_run_screenshot_palette_reports_a_missing_scheme(sphinx_app_myst):
    """A scheme file that is not there fails the build, naming the option."""
    with pytest.raises(ValueError, match=r":screenshot-palette: .*orchard\.json"):
        sphinx_app_myst.build_document(
            HARVEST_SOURCE
            + dedent("""
                ```{click:run}
                :screenshot: orchard-screen
                :screenshot-palette: orchard.json
                result = invoke(harvest)
                ```
            """)
        )


def test_click_source_screenshot_refuses_a_palette(sphinx_app_myst):
    """A capture of code takes its colors from its syntax style, as `snippet` does."""
    with pytest.raises(ValueError, match="screenshot-syntax-style"):
        sphinx_app_myst.build_document(
            dedent("""
                ```{click:source}
                :screenshot: orchard-source
                :screenshot-palette: orchard.json
                from click_extra import command

                @command
                def harvest():
                    pass
                ```
            """)
        )


def test_click_run_screenshot_font_reads_as_the_commands_do():
    """`:screenshot-font:` shares the parser of `--font`, refusals included."""
    parse = ClickDirective.option_spec["screenshot-font"]
    assert parse("JetBrains Mono, Menlo") == "'JetBrains Mono', Menlo, monospace"
    with pytest.raises(ValueError):
        parse("Menlo; }")


def test_click_run_mirror_region_round_trips():
    """``:mirror:`` inserts an image link below the fence, then leaves it alone."""
    source = dedent("""
        # Title

        ```{click:run}
        :screenshot: greet-screen
        :mirror:
        result = invoke(greet)
        ```

        Trailing prose.
    """)

    once = rewrite_screenshot_regions(source)
    assert SCREENSHOT_MARKER_START in once
    assert "![greet-screen](assets/greet-screen.svg)" in once
    assert SCREENSHOT_MARKER_END in once
    assert "Trailing prose." in once
    # Idempotent: a second pass over an already-refreshed region is a no-op.
    assert rewrite_screenshot_regions(once) == once


def test_click_run_mirror_needs_both_options():
    """A block missing either option gets no region.

    ``:screenshot:`` alone maintains an asset some other surface embeds, without
    putting it on this page; ``:mirror:`` alone has no capture to point at.
    """
    for options in (":screenshot: lone-screen", ":mirror:"):
        source = dedent(f"""
            ```{{click:run}}
            {options}
            result = invoke(greet)
            ```
        """)
        assert rewrite_screenshot_regions(source) == source


def test_click_run_mirror_skips_a_nested_example():
    """A ``click:run`` shown inside a longer fence is documentation, not a block."""
    source = dedent("""
        ````markdown
        ```{click:run}
        :screenshot: nested-screen
        :mirror:
        result = invoke(greet)
        ```
        ````
    """)
    assert rewrite_screenshot_regions(source) == source


def test_update_screenshot_blocks_writes_and_checks(tmp_path):
    """The file-level refresher reports a stale page, then writes its region.

    ``check`` leaves the page alone, a write links the capture under the given
    directory, and a page already current is not reported again.
    """
    page = tmp_path / "harvest.md"
    source = dedent("""
        ```{click:run}
        :screenshot: harvest-screen
        :mirror:
        result = invoke(harvest)
        ```
    """)
    page.write_text(source, encoding="UTF-8")

    assert update_screenshot_blocks([tmp_path], check=True) == [page]
    assert page.read_text(encoding="UTF-8") == source

    assert update_screenshot_blocks([page], directory="images") == [page]
    assert "![harvest-screen](images/harvest-screen.svg)" in page.read_text(
        encoding="UTF-8"
    )
    assert update_screenshot_blocks([page], directory="images") == []


def test_click_source_screenshot_pictures_its_own_code(sphinx_app_myst):
    """A source block's ``:screenshot:`` draws the code it declares.

    A directive that runs something has output worth committing; one that only
    declares code has none, so its subject is the code itself.
    """
    sphinx_app_myst.build_document(
        dedent("""
            ```{click:source}
            :screenshot: ripen-source
            from click_extra import command, echo

            @command
            def ripen():
                echo("The papaya is ready.")
            ```
        """)
    )

    asset = Path(sphinx_app_myst.app.srcdir) / "assets" / "ripen-source.svg"
    assert asset.exists(), "the source capture was not written"
    svg = asset.read_text(encoding="UTF-8")
    assert "ripen-source-r1" in svg
    assert "papaya" in svg
    # Painted the background its syntax style was designed against, rather than
    # the terminal chrome a captured command is drawn on.
    assert (
        get_style_by_name(
            DEFAULT_SYNTAX_STYLES[TerminalBackground.DARK]
        ).background_color
        in svg
    )


def test_click_source_screenshot_takes_a_syntax_style(sphinx_app_myst):
    """``:screenshot-syntax-style:`` repaints the window along with the code."""
    sphinx_app_myst.build_document(
        dedent("""
            ```{click:source}
            :screenshot: dracula-source
            :screenshot-syntax-style: dracula
            from click_extra import command

            @command
            def ripen():
                pass
            ```
        """)
    )

    svg = (
        Path(sphinx_app_myst.app.srcdir) / "assets" / "dracula-source.svg"
    ).read_text(
        encoding="UTF-8",
    )
    assert get_style_by_name("dracula").background_color in svg


def test_click_source_screenshot_bands_its_emphasized_lines(sphinx_app_myst):
    """``:emphasize-lines:`` marks the same lines on the page and in the image.

    A source block has one content, so saying it twice would be the surprise.
    """
    body = dedent("""
        from click_extra import command

        @command
        def ripen():
            pass
        ```
    """)
    assets = Path(sphinx_app_myst.app.srcdir) / "assets"

    sphinx_app_myst.build_document(
        "```{click:source}\n:screenshot: plain-source\n" + body,
    )
    sphinx_app_myst.build_document(
        "```{click:source}\n:screenshot: banded-source\n:emphasize-lines: 2\n" + body,
    )

    plain = (assets / "plain-source.svg").read_text(encoding="UTF-8")
    banded = (assets / "banded-source.svg").read_text(encoding="UTF-8")
    # The band is drawn in a clipped group of its own, which the unmarked
    # capture of the same code does not carry at all.
    assert '<g clip-path="url(#plain-source-window)">' not in plain
    assert '<g clip-path="url(#banded-source-window)">' in banded


def test_click_source_screenshot_is_deterministic(sphinx_app_myst):
    """Two builds of one source block write the same bytes.

    Nothing here runs a command or reads a clock, so a committed asset stays
    put and leaves the working tree clean.
    """
    document = dedent("""
        ```{click:source}
        :screenshot: stable-source
        from click_extra import command

        @command
        def ripen():
            pass
        ```
    """)
    asset = Path(sphinx_app_myst.app.srcdir) / "assets" / "stable-source.svg"
    sphinx_app_myst.build_document(document)
    first = asset.read_text(encoding="UTF-8")
    sphinx_app_myst.build_document(document)
    assert asset.read_text(encoding="UTF-8") == first


def test_click_source_mirror_shows_the_snippet():
    """A source block mirrors its capture the way a run block does.

    Same marker pair, same derivation from the ``:screenshot:`` name: what
    changed is only which directives are allowed to ask.
    """
    source = dedent("""
        ```{click:source}
        :screenshot: ripen-source
        :mirror:
        from click_extra import command
        ```
    """)
    once = rewrite_screenshot_regions(source)
    assert "![ripen-source](assets/ripen-source.svg)" in once
    assert SCREENSHOT_MARKER_END in once
    assert rewrite_screenshot_regions(once) == once


def test_python_render_mirror_is_left_to_its_own_refresher():
    """``python:render`` keeps the one ``:mirror:`` that means something else.

    It mirrors the markup the block generated, and a second refresher writing
    that region would undo the first on every alternate run.
    """
    source = dedent("""
        ```{python:render}
        :screenshot: rendered-screen
        :mirror:
        print("The papaya is ready.")
        ```
    """)
    assert rewrite_screenshot_regions(source) == source
