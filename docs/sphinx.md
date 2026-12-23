# {octicon}`book` Sphinx

[Sphinx](https://www.sphinx-doc.org) is the best way to document your Python CLI. Click Extra provides several utilities to improve the quality of life of maintainers.

````{important}
For these helpers to work, you need to install `click_extra`'s additional dependencies from the `sphinx` extra group:

```{code-block} shell-session
$ uv pip install 'click-extra[sphinx]'
```
````

```{seealso}
To capture a CLI's output as a static image for a README, slide, or any surface that cannot run Sphinx, see [CLI screenshots](screenshots.md).
```

```{seealso}
The same extension runs arbitrary Python at build time, and renders a release compatibility table. Both are documented in [Python directives](python-directives.md).
```

## Setup

Once [Click Extra is installed](install.md), you can enable its [extensions](https://www.sphinx-doc.org/en/master/usage/configuration.html#confval-extensions) in your Sphinx's `conf.py`:

```{code-block} python
:caption: `conf.py`
:emphasize-lines: 3
extensions = [
    ...
    "click_extra.sphinx",
]
```

This unlocks the always-on features: the ANSI-capable Pygments HTML formatter, the [`matrix` directive](python-directives.md#the-matrix-directive), [todo-list deduplication](#todo-list-deduplication), a [warning for the todos it misses](#todos-missing-from-the-todo-list), a [warning for each dead internal link](#dead-internal-links), a one-line first column, a [crosshair](#crosshair-on-two-axis-tables) and [tinted state cells](python-directives.md#the-support-envelope) for [two-axis tables](table.md#two-axis-tables), [class diagrams that let the page scroll](#class-diagrams-that-let-the-page-scroll), [GitHub link checks with a token](#github-link-checks-with-a-token), the [man-page hook](man-page.md#from-a-sphinx-build), [failing on chosen warnings](#failing-on-chosen-warnings), and [stable changelog anchors](#stable-changelog-anchors). It also fixes six things a build writes: [viewcode pages nothing links to](#viewcode-pages-nothing-links-to), [viewcode links that miss their object](#viewcode-links-that-reach-their-object), [autodoc members that follow the read order](#autodoc-members-in-any-read-order), [a todo-list that a parallel read reorders](#todo-list-in-page-order), [doctrees that carry the build environment](#lean-doctrees-for-eval-rst-pages), and [an icon gap in social card titles](#social-card-titles-without-an-icon-gap). The `click:*` and `python:*` directive families are disabled by default and require an explicit opt-in described below. A second opt-in, `click_extra_prune_build_artifacts`, [keeps the build markers out of a published tree](#build-markers-out-of-a-published-tree).

```{danger}
**Build-time code execution.** Every `click:*` and `python:*` directive runs its body with the same privileges as the Sphinx process: full filesystem access, full network access, and full access to the build environment's secrets (`GITHUB_TOKEN`, `READTHEDOCS_TOKEN`, etc.). The runner namespace is unrestricted: there is no sandbox.

This is intentional: build-time execution is the whole point of those directives. But it means the same trust boundary I'd apply to a `Makefile` or `conftest.py` applies here:

- Only run `sphinx-build` against source I trust.
- Do not auto-build documentation from unverified pull requests in CI without an isolated, secret-free environment.
- Treat any `print` call inside `python:render*` whose output incorporates untrusted data as a content-injection sink. reST in particular allows `.. raw:: html` and `.. include:: /path/to/file`, both of which can read local files or inject HTML into the rendered page.

The risk profile is identical to other build-time-execution extensions like `jupyter-sphinx`, `myst-nb`, and `sphinx-exec-code`.
```

````{important}
**Opt-in required.** Both directive families are **disabled by default**. A project that adds `click_extra.sphinx` to its `extensions` list gets the always-on features automatically, but does *not* gain build-time code execution unless the maintainer explicitly turns it on. Add this to `conf.py`:

```python
click_extra_enable_exec_directives = True
```

Without it, `click:source`, `click:run`, `click:tree`, `click:config`, `python:source`, `python:run`, `python:render`, `python:render-myst`, and `python:render-rst` are not registered with Sphinx. Documents that reference them get an "Unknown directive" warning and the directive body is never executed. This way a transitive import of `click_extra.sphinx`, or a maintainer who installs the extension purely for ANSI-aware code blocks, cannot be tricked into running attacker-supplied Python by a doc-only pull request.
````

```{tip}
I recommend using one of these themes, which works well with Click Extra:

- ![GitHub stars](https://img.shields.io/github/stars/pradyunsg/furo?label=%E2%AD%90&style=flat-square) [Furo](https://github.com/pradyunsg/furo) - Which has been [fixed to support Click Extra](https://github.com/pradyunsg/furo/pull/657) as of `2023.05.20`.
- ![GitHub stars](https://img.shields.io/github/stars/lepture/shibuya?label=%E2%AD%90&style=flat-square) [Shibuya](https://github.com/lepture/shibuya) - Which is [explicitly supporting Click Extra](https://shibuya.lepture.com/extensions/click-extra/) as of `2025.9.22`.
```

```{seealso}
Using MkDocs instead of Sphinx? See the [MkDocs integration](mkdocs.md).
```

## `click:*` directives

Click Extra adds four directives:

| Directive      | Purpose                                                                                                                       |
| -------------- | ----------------------------------------------------------------------------------------------------------------------------- |
| `click:source` | Define and show the source code of a Click CLI in Sphinx.                                                                     |
| `click:run`    | Invoke the CLI defined above, and display the results as if it was executed in a terminal session.                            |
| `click:tree`   | Expand a Click group into a [reference page](#cli-reference-tree): a summary table, then the `--help` screen of each command. |
| `click:config` | Document the [configuration schema](#configuration-reference) of a CLI: a summary table, then one section per option.         |

Thanks to these, you can directly demonstrate the usage of your CLI in your documentation: the outputs stay in sync with the latest revision.

`click:source` and `click:run` support both [MyST Markdown](https://myst-parser.readthedocs.io) and [reStructuredText](https://www.sphinx-doc.org/en/master/usage/restructuredtext/basics.html) syntax. `click:tree` and `click:config` support MyST only.

### Usage

Here is how to define a simple Click-based CLI with the `click:source` directive:

``````{tab-set}
`````{tab-item} MyST Markdown
:sync: myst
````{code-block} markdown
:emphasize-lines: 1
```{click:source}
from click_extra import echo, command, option, style

@command
@option("--name", prompt="Your name", help="The person to greet.")
def hello_world(name):
    """Simple program that greets NAME."""
    echo(f"Hello, {style(name, fg='red')}!")
```
````
`````

`````{tab-item} reStructuredText
:sync: rst
```{code-block} rst
:emphasize-lines: 1
.. click:source::

    from click_extra import echo, command, option, style

    @command
    @option("--name", prompt="Your name", help="The person to greet.")
    def hello_world(name):
        """Simple program that greets NAME."""
        echo(f"Hello, {style(name, fg='red')}!")
```
`````
``````

After defining the CLI source code in the `click:source` directive above, you can invoke it with the `click:run` directive.

The `click:run` directive expects a Python code block that uses the `invoke` function. This function is specifically designed to run Click-based CLIs and handle their execution and output.

Here is how to invoke the example with a `--help` option:

``````{tab-set}
`````{tab-item} MyST Markdown
:sync: myst
````{code-block} markdown
:emphasize-lines: 1
```{click:run}
invoke(hello_world, args=["--help"])
```
````
`````

`````{tab-item} reStructuredText
:sync: rst
```{code-block} rst
:emphasize-lines: 1
.. click:run::

    invoke(hello_world, args=["--help"])
```
`````
``````

Placed in your Sphinx documentation, the two blocks above render to:

```{click:source}
from click_extra import echo, command, option, style

@command
@option("--name", prompt="Your name", help="The person to greet.")
def hello_world(name):
    """Simple program that greets NAME."""
    echo(f"Hello, {style(name, fg='red')}!")
```

```{click:run}
from textwrap import dedent
result = invoke(hello_world, args=["--help"])
assert result.exit_code == 0
assert result.stdout.startswith(dedent(
    """\
    \x1b[94m\x1b[4mUsage:\x1b[0m \x1b[1mhello-world\x1b[0m \x1b[36m\x1b[2m\x1b[3m[OPTIONS]\x1b[0m

      Simple program that greets NAME.

    \x1b[94m\x1b[4mOptions:\x1b[0m
      \x1b[36m\x1b[1m--name\x1b[0m \x1b[36m\x1b[2m\x1b[3mTEXT\x1b[0m                  The person to greet.
      \x1b[36m\x1b[1m-h\x1b[0m, \x1b[36m\x1b[1m--help\x1b[0m                   Show this message and exit."""
))
```

This is perfect for documentation, as it shows both the source code of the CLI and its results.

Notice how the CLI code is properly rendered as a Python code block with syntax highlighting. And how the invocation of that CLI renders into a terminal session with ANSI coloring of output.

You can then invoke that CLI again with its `--name` option:

``````{tab-set}
`````{tab-item} MyST Markdown
:sync: myst
````{code-block} markdown
:emphasize-lines: 2
```{click:run}
invoke(hello_world, args=["--name", "Joe"])
```
````
`````

`````{tab-item} reStructuredText
:sync: rst
```{code-block} rst
:emphasize-lines: 3
.. click:run::

    invoke(hello_world, args=["--name", "Joe"])
```
`````
``````

Which renders in Sphinx as if it was executed in a terminal code block:

```{click:run}
result = invoke(hello_world, args=["--name", "Joe"])
assert result.exit_code == 0
assert "Hello, " in result.output
assert "Joe" in result.output
```

```{hint}
The `click:source` and `click:run` directives work well with standard vanilla `click`-based CLIs.

The example above imports its CLI primitives from the `click-extra` module instead, to demonstrate the coloring of terminal session outputs: `click-extra` provides [fancy coloring of help screens](colorize.md) by default.
```

```{tip}
Need to run arbitrary Python that isn't a Click CLI? See [`python:run`](python-directives.md#python-directives) and the rest of the `python:*` family for general-purpose build-time execution and live-content generation.
```

```{seealso}
Click Extra's own documentation uses the `click:source` and `click:run` directives extensively. [Look around in its Markdown source files](https://github.com/kdeldycke/click-extra/tree/main/docs) for advanced examples and inspiration.
```

### Options

You can pass options to both the `click:source` and `click:run` directives to customize their behavior:

| Option                                                                                                                                         | Description                                                                                                                                                                                                             | Example                              |
| ---------------------------------------------------------------------------------------------------------------------------------------------- | ----------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- | ------------------------------------ |
| [`:linenos:`](https://www.sphinx-doc.org/en/master/usage/restructuredtext/directives.html#directive-option-code-block-linenos)                 | Display line numbers.                                                                                                                                                                                                   | `:linenos:`                          |
| [`:lineno-start:`](https://www.sphinx-doc.org/en/master/usage/restructuredtext/directives.html#directive-option-code-block-lineno-start)       | Specify the starting line number.                                                                                                                                                                                       | `:lineno-start: 10`                  |
| [`:emphasize-lines:`](https://www.sphinx-doc.org/en/master/usage/restructuredtext/directives.html#directive-option-code-block-emphasize-lines) | Highlight specific lines in the source block.                                                                                                                                                                           | `:emphasize-lines: 2,4-6`            |
| `:emphasize-result-lines:`                                                                                                                     | Highlight specific lines in the captured output block. Same syntax as `:emphasize-lines:`. Only applies to `click:run`; ignored by `click:source`.                                                                      | `:emphasize-result-lines: 1,3`       |
| [`:force:`](https://www.sphinx-doc.org/en/master/usage/restructuredtext/directives.html#directive-option-code-block-force)                     | Ignore minor errors on highlighting.                                                                                                                                                                                    | `:force:`                            |
| [`:caption:`](https://www.sphinx-doc.org/en/master/usage/restructuredtext/directives.html#directive-option-code-block-caption)                 | Set a caption for the code block.                                                                                                                                                                                       | `:caption: My Code Example`          |
| [`:name:`](https://www.sphinx-doc.org/en/master/usage/restructuredtext/directives.html#directive-option-code-block-name)                       | Set a name for the code block (useful for cross-referencing).                                                                                                                                                           | `:name: example-1`                   |
| [`:class:`](https://www.sphinx-doc.org/en/master/usage/restructuredtext/directives.html#directive-option-code-block-class)                     | Set a CSS class for the code block.                                                                                                                                                                                     | `:class: highlight`                  |
| [`:dedent:`](https://www.sphinx-doc.org/en/master/usage/restructuredtext/directives.html#directive-option-code-block-dedent)                   | Specify the number of spaces to remove from the beginning of each line.                                                                                                                                                 | `:dedent: 4`                         |
| [`:language:`](https://www.sphinx-doc.org/en/master/usage/restructuredtext/directives.html#directive-option-literalinclude-language)           | Specify the programming language for syntax highlighting. This can be used as an alternative to [passing the language as an argument](#syntax-highlight-language).                                                      | `:language: sql`                     |
| `:show-source:`/`:hide-source:`                                                                                                                | Flags to force the source code within the directive to be rendered or not.                                                                                                                                              | `:show-source:` or `:hide-source:`   |
| `:show-results:`/`:hide-results:`                                                                                                              | Flags to force the results of the CLI invocation to be rendered or not. Only applies to `click:run`. Is silently ignored in `click:source`.                                                                             | `:show-results:` or `:hide-results:` |
| `:show-prompt:`/`:hide-prompt:`                                                                                                                | Flags to force the shell prompt drawn above the results to be rendered or not. Only applies to `click:run`. Hiding it also drops the prompt from the SVG written by `:screenshot:`, which is drawn from the same lines. | `:show-prompt:` or `:hide-prompt:`   |

#### `code-block` options

Because the `click:source` and `click:run` directives produce code blocks, they inherit the [same options as the Sphinx `code-block` directive](https://www.sphinx-doc.org/en/master/usage/restructuredtext/directives.html#directive-code-block).

For example, you can highlight some lines with the `:emphasize-lines:` option, display line numbers with the `:linenos:` option, and set a caption with the `:caption:` option:

``````{tab-set}
`````{tab-item} MyST Markdown
:sync: myst
````{code-block} markdown
:emphasize-lines: 2-4
```{click:source}
:caption: A magnificent ✨ Hello World CLI!
:linenos:
:emphasize-lines: 4,7
from click_extra import echo, command, option, style

@command
@option("--name", prompt="Your name", help="The person to greet.")
def hello_world(name):
    """Simple program that greets NAME."""
    echo(f"Hello, {style(name, fg='red')}!")
```
````
`````

`````{tab-item} reStructuredText
:sync: rst
```{code-block} rst
:emphasize-lines: 2-4
.. click:source::
   :caption: A magnificent ✨ Hello World CLI!
   :linenos:
   :emphasize-lines: 4,7

   from click_extra import echo, command, option, style

   @command
   @option("--name", prompt="Your name", help="The person to greet.")
   def hello_world(name):
       """Simple program that greets NAME."""
       echo(f"Hello, {style(name, fg='red')}!")
```
`````
``````

Which renders to:

```{click:source}
:caption: A magnificent ✨ Hello World CLI!
:linenos:
:emphasize-lines: 4,7
from click_extra import echo, command, option, style

@command
@option("--name", prompt="Your name", help="The person to greet.")
def hello_world(name):
    """Simple program that greets NAME."""
    echo(f"Hello, {style(name, fg='red')}!")
```

#### Display options

You can also control the display of the source code and the results of the CLI invocation with the `:show-source:`/`:hide-source:` and `:show-results:`/`:hide-results:` options.

By default:

- `click:source` displays the source code of the CLI. Because its content is not executed, no results are displayed. This is equivalent to having both `:show-source:` and `:hide-results:` options.
- `click:run` displays the results of the CLI invocation, but does not display the source code. This is equivalent to having both `:hide-source:` and `:show-results:` options.

Explicit options override this behavior. To [display only the result](https://github.com/kdeldycke/click-extra/issues/719) of the CLI invocation, without the source code defining that CLI, add `:hide-source:` to the `click:source` directive:

``````{tab-set}
`````{tab-item} MyST Markdown
:sync: myst
````{code-block} markdown
:emphasize-lines: 2
```{click:source}
:hide-source:
from click_extra import echo, command, style

@command
def simple_print():
    echo(f"Just a {style('string', fg='blue')} to print.")
```

```{click:run}
invoke(simple_print)
```
````
`````

`````{tab-item} reStructuredText
:sync: rst
```{code-block} rst
:emphasize-lines: 2
.. click:source::
   :hide-source:

   from click_extra import echo, command, style

   @command
   def simple_print():
       echo(f"Just a {style('string', fg='blue')} to print.")

.. click:run::

   invoke(simple_print)
```
`````
``````

Which only renders the `click:run` directive, as the `click:source` doesn't display anything:

```{click:source}
:hide-source:
from click_extra import echo, command, style

@command
def simple_print():
    echo(f"Just a {style('string', fg='blue')} to print.")
```

```{click:run}
result = invoke(simple_print)
assert result.exit_code == 0
```

If you want to display the source code used to invoke the CLI in addition to its results, you can add the `:show-source:` option to the `click:run` directive:

``````{tab-set}
`````{tab-item} MyST Markdown
:sync: myst
````{code-block} markdown
:emphasize-lines: 2
```{click:run}
:show-source:
result = invoke(simple_print)

# Some inline tests.
assert result.exit_code == 0, "CLI execution failed"
assert not result.stderr, "Found error messages in <stderr>"
```
````
`````

`````{tab-item} reStructuredText
:sync: rst
```{code-block} rst
:emphasize-lines: 2
.. click:run::
   :show-source:

   result = invoke(simple_print)

   # Some inline tests.
   assert result.exit_code == 0, "CLI execution failed"
   assert not result.stderr, "Found error messages in <stderr>"
```
`````
``````

In this particular mode the `click:run` produced two code blocks, one for the source code, and one for the results of the invocation:

```{click:run}
:show-source:
result = invoke(simple_print)

# Some inline tests.
assert result.exit_code == 0, "CLI execution failed"
assert not result.stderr, "Found error messages in <stderr>"
```

```{caution}
`:show-results:`/`:hide-results:` options have no effect on the `click:source` directive and will be ignored. That's because this directive does not execute the CLI: it only displays its source code.
```

### Hiding the prompt

A `click:run` block opens its results with the invocation that produced them, drawn as a shell prompt:

```{click:run}
result = invoke(simple_print)
assert result.exit_code == 0
assert result.output.endswith(" to print.\n")
```

`:hide-prompt:` drops that line and leaves the output on its own. Reach for it when the surrounding prose already names the command, or when the block exists to show what a CLI prints rather than how to call it:

```{click:run}
:hide-prompt:
result = invoke(simple_print)
assert result.exit_code == 0
assert result.output.endswith(" to print.\n")
```

Environment variables handed to `invoke()` are rendered as assignments on the invocation itself, which is how the runner applies them: they are scoped to that one call and are not inherited by the blocks below.

```{click:source}
:hide-source:
from click_extra import command, echo, option

@command
@option("--unit", envvar="WEATHER_UNITS", default="celsius")
def forecast(unit):
    echo(f"Paris: 18 {unit}.")
```

```{click:run}
result = invoke(forecast, env={"WEATHER_UNITS": "fahrenheit"})
assert result.exit_code == 0
assert result.output == "Paris: 18 fahrenheit.\n"
```

A variable mapped to `None` is removed from the environment for that call. An assignment cannot say that, so the line opens on `env -u` and the name of the variable:

```{click:run}
result = invoke(forecast, env={"WEATHER_UNITS": None})
assert result.exit_code == 0
assert result.output == "Paris: 18 celsius.\n"
```

The prompt is one line prepended to the captured output, so it is part of the results rather than a block of its own. It is rendered by {func}`~click_extra.execution.format_cli_prompt`, the same helper that draws it onto an SVG [capture](#committed-captures): a block combining `:hide-prompt:` with `:screenshot:` therefore writes an image without one either.

### Committed captures

Inside these pages a `click:run` block renders live, so none of them needs a screenshot. A README on GitHub or PyPI, a slide, or a social post cannot run code, and those surfaces need a captured image. Two options let a block maintain one without giving up its live rendering:

- `:screenshot: <name>` writes the block's output to `<name>.svg`, in the directory the `click_extra_screenshot_dir` `conf.py` value names (`assets` by default, relative to the documentation source root). Nothing about the page changes: the results code block stays, being selectable, searchable and theme-aware where an image is none of those. Every build draws the capture again, so it cannot drift from the CLI, and writes the file only when its bytes change, so an unchanged capture keeps its modification time.

- `:mirror:` puts the image on the page as well, by keeping a Markdown link to it in the source `.md`, between `<!-- screenshot -->` and `<!-- screenshot-end -->` markers directly below the fence. That region is refreshed by `click-extra refresh-directives`. Holding a link rather than generated data, it goes stale only when the capture is renamed.

- `:screenshot-columns:` lays the capture out at a width of its own, or at `auto` for the one its longest line asks for. Click wraps the CLI's own text at its fixed width either way: what this decides is the picture, so a line the CLI never wrapped (a prompt, a wide table, a machine-readable dump) stops folding mid-word. See [width](screenshots.md#width) for the CLI-side flag.

- `:screenshot-border:`, `:screenshot-border-width:`, `:screenshot-radius:`, `:screenshot-shadow:`, `:screenshot-backdrop:`, `:screenshot-margin:`, `:screenshot-opacity:`, `:screenshot-padding:` and `:screenshot-title:` restate the window the capture is drawn in, each mirroring the command-line option of the same name. Left out, each takes what the chrome asks for. See [the window](screenshots.md#the-window). `:screenshot-line-numbers:` is a flag, numbering the block's captured lines in a gutter, and `:screenshot-emphasize-lines:` bands the lines it names with the same `1,3-5` specification `:emphasize-lines:` takes, open-ended ranges included. Both count the prompt as line 1, and both reach an animated capture as readily as a still. Quote a hex color (`:screenshot-backdrop: "#1f6feb"`): a directive's options are read as YAML, where an unquoted `#` opens a comment and leaves the option empty.

- `:screenshot-preset:` draws the capture as a named terminal, from its window decorations down to the sigil its shell prompts with. A block naming none falls back to the `click_extra_screenshot_preset` `conf.py` value, so a project drawing every capture as the same desktop states it once. See [terminal presets](screenshots.md#terminal-presets).

- `:screenshot-palette:` and `:screenshot-font:` replace the colors and the font the preset brings, as [`--palette` and `--font`](screenshots.md#your-own-colors-and-font) do. `:screenshot-palette:` names a scheme file relative to the page, or to the source root when the path opens on `/`, and a change to that file rebuilds the page. A `click:source` capture takes its colors from `:screenshot-syntax-style:`, so it takes the font option alone.

- `:screenshot-watermark:` credits the image in its bottom-right corner, with `:screenshot-watermark-color:` for the ink. Unlike the `screenshot` command, which credits click-extra on every image it writes, a block draws none unless asked: the page around it already says what drew it. `click_extra_screenshot_watermark` in `conf.py` turns it on for the whole project. See [the credit line](screenshots.md#the-credit-line).

- `:screenshot-background: light` draws the capture on white chrome, with the ANSI palette to match, for a block rendering a light-background theme. Defaults to `dark`, what a terminal and this package's default theme both look like. Only the image answers to it: the page's own results block is styled by the site's stylesheet and follows the reader's theme either way. See [light and dark chrome](screenshots.md#light-and-dark-chrome) for the CLI-side flag.

- `:screenshot-animate:` draws an [animated capture](screenshots.md#animated-captures) instead of a still. It is a Python expression, read in the same namespace the block's own source runs in, so a `click:source :hide-source:` block above can build the subject. Naming a `Spinner` takes its frames and its interval as they stand; any other sequence of strings is one captured text per frame, and states how long each is shown with `:screenshot-interval:`. An animated block pictures its frames rather than its results, which still render on the page as any other block's do.

  The frames come from a declared subject and not from a timing, so the same expression composes the same lines on every build. The committed asset keeps the same bytes: the `@generated` stamp names no release, so a new Click Extra version does not rewrite it. See [picturing a spinner](spinner.md#picturing-a-spinner) for a worked example.

- `:screenshot-record:` is the same option for frames that were *recorded* rather than declared, and it is written once. A recording cannot be reproduced: which spinner glyph pairs with which screen is settled by the scheduler, so the same command records a different set of frames every other run, and regenerating would dirty the working tree for nothing anyone did. The expression is therefore not even evaluated once the asset exists, which also keeps the command it records off every later build's clock. To take a fresh recording, delete the file and build again. `:screenshot-quantum:` rounds the recorded durations onto a grid, in seconds, and `:screenshot-start:` and `:screenshot-end:` keep the slice between two times of the recording. `:screenshot-hold:` states how long the last frame stays up, `:screenshot-blank:` how long the cycle then closes on an empty screen, and `:screenshot-speed:` how much faster to replay than was recorded. A recording defaults to an `auto` hold, which [scales to the closing frame](screenshots.md#animated-captures), and a six-tenths blank; a declared animation cycles in place with no end to mark, so it defaults to neither. See [printing while spinning](spinner.md#printing-while-spinning) for a worked example, and [keeping a recording committable](screenshots.md#keeping-a-recording-committable) for why the two options differ.

````{code-block} markdown
:emphasize-lines: 2-3
```{click:run}
:screenshot: greet-screen
:mirror:
result = invoke(greet)
```
````

Which, once refreshed, keeps this below the fence, so the capture shows wherever the raw Markdown is read:

```{code-block} markdown
<!-- screenshot -->

![greet-screen](assets/greet-screen.svg)

<!-- screenshot-end -->
```

The name doubles as the image's alt text, so pick one that reads as a description.

#### Both renderings, side by side

The two come from one execution, so a tab set can hold them together. Take a CLI leaning on color:

```{click:source}
from click_extra import command, echo, style

@command
def forecast():
    """Report tomorrow's weather."""
    echo(f"Lisbon   {style('22°C', fg='yellow')}   {style('sunny', fg='bright_yellow')}")
    echo(f"Bergen   {style('11°C', fg='cyan')}   {style('rain', fg='blue')}")
    echo(f"Nairobi  {style('26°C', fg='red')}   {style('clear', fg='bright_yellow')}")
```

``````{tab-set}
`````{tab-item} Live text
:sync: live-text
```{click:run}
:screenshot: forecast-screen
result = invoke(forecast)
assert result.exit_code == 0
assert "Bergen" in result.output
```
`````

`````{tab-item} Captured image
:sync: captured-image
![forecast-screen](assets/forecast-screen.svg)
`````
``````

The first tab is what the page renders on its own: real text, selectable and searchable, its colors resolved by the site's stylesheet, so it follows a reader switching to the light theme. The second is the file that same run wrote, framed in terminal chrome and identical wherever it is embedded, theme included. That immutability is the point on a surface that cannot run code, and the drawback on one that can.

```{note}
`:mirror:` puts its region directly below the fence, which inside a tab set means inside that tab. A layout like this one references the image by hand instead: the link only ever changes when the capture is renamed, and Sphinx warns if the two fall out of step.
```

```{tip}
The two are independent on purpose. `:screenshot:` alone maintains an image some *other* surface embeds, which is how the before/after screens opening this project's [readme](https://github.com/kdeldycke/click-extra#example) are produced: they come from the [tutorial](tutorial.md)'s own blocks, and no one has to remember to reshoot them.
```

```{caution}
Captures are written into the documentation *source* tree, not the build output, since that is where a README finds them. A build therefore leaves them refreshed in your working copy: commit what changed. See [screenshots](screenshots.md) for the surfaces this serves, and for capturing a CLI outside a documentation build.
```

```{warning}
Pick what you capture with the committed file in mind, because whatever the command prints is what gets checked into the repository. Verbose output is the trap: a single `--verbosity DEBUG` run echoes the configuration search, which means absolute paths, the host's `pyproject.toml`, git hashes and kernel details, all frozen into an image and pushed. A live block gets away with it, being regenerated per build and never committed.

Two rules of thumb: prefer a command whose output depends only on the CLI, and read the image once before committing it. This project [pins the application directory](https://github.com/kdeldycke/click-extra/blob/main/docs/conf.py) in `conf.py` for the same reason: `click.get_app_dir()` otherwise answers per platform, so a `--config` default would render one way on macOS and another on Linux, and every capture of a help screen would flip with its author's laptop.
```

### Standalone `click:run` blocks

You can also use the `click:run` directive without a preceding `click:source` block. This is useful when you want to demonstrate the usage of a CLI defined elsewhere, for example in your package's source code.

In the example below, we import the `click_extra.cli.demo` function, which is defined in the [`click_extra/cli.py`](https://github.com/kdeldycke/click-extra/blob/main/click_extra/cli.py) source file:

``````{tab-set}
`````{tab-item} MyST Markdown
:sync: myst
````{code-block} markdown
```{click:run}
from click_extra.cli import demo
invoke(demo, args=["--help"])
```
````
`````

`````{tab-item} reStructuredText
:sync: rst
```{code-block} rst
.. click:run::

   from click_extra.cli import demo
   invoke(demo, args=["--help"])
```
`````
``````

The execution of that CLI renders as well:

```{click:run}
from click_extra.cli import demo
result = invoke(demo, args=["--help"])
assert result.exit_code == 0
assert "Usage:" in result.stdout
```

```{note}
`--version` is safe in a live `click:run` block, and each block resolves it for itself. `VersionOption` finds the owning package by walking the call stack and memoizes the answer, which suits a CLI: one invocation, one process. A build renders many commands in one process, and a render carrying no `CliRunner.invoke` frame (`click_extra_manpages` writing roff before any page is read, on this project's own docs) resolves the chain from a stack the walk cannot read. So the runner clears the memo before each invocation, and a documented `--version` reads as a reader's own shell would render it.

`{package_name}` is a separate matter and still reports `click_extra.sphinx` for a CLI a page defines inline: such a command belongs to no importable module, so the walk correctly names the runner's. The [version page](version.md#get-metadata-values) shows it.
```

```{note}
Log records print in a `click:run` block as in a reader's own shell: once, and from the `WARNING` level up. A build shares its process with Sphinx, its extensions and its theme, and any of them can set the `root` logger up: the Furo theme gives it a handler and the `INFO` level, through `accessible-pygments`. The runner takes that handler and that level off the `root` logger while a documented command runs, then puts them back. A handler the code of the page attaches itself, or a level it sets, stays in place.
```

### Capture mode

`click:run` and `click:tree` execute the documented CLI through Click's test runner. The output is captured at the file-descriptor level (Click's `capture="fd"` mode), so a block also shows what a subprocess, a C extension or a direct write to descriptor `1` prints, after what the CLI wrote to `sys.stdout`.

In this mode, `sys.stdout.fileno()` does not raise `io.UnsupportedOperation`: it returns a copy of the stdout descriptor of the build. A CLI that opens a stream on it, for example to force UTF-8 output, writes past the capture, and its output goes to the build log instead of the page. Write to `sys.stdout` instead, as {func}`~click_extra.output.prep_path` does for `-`.

Select the capture mode with the `click_extra_run_capture` value in `conf.py`:

```{code-block} python
:caption: `conf.py`
click_extra_run_capture = "fd"  # "fd" (default) or "sys"
```

Set it to `"sys"` to use Click's in-memory capture, which exposes no file descriptor. Windows has no file-descriptor capture, so a build there uses `"sys"` whatever the value says.

### Inline tests

The `click:run` directive also embeds tests in your documentation.

Tests written there run at build time. They catch regressions early and keep the documentation up to date with the CLI, in the spirit of [`doctest`](https://docs.python.org/3/library/doctest.html) and [Docs as Tests](https://www.docsastests.com/docs-as-tests/concept/2024/01/09/intro-docs-as-tests.html).

For example, here is a simple CLI:

``````{tab-set}
`````{tab-item} MyST Markdown
:sync: myst
````{code-block} markdown
```{click:source}
from click import echo, command

@command
def yo_cli():
    echo("Yo!")
```
````
`````

`````{tab-item} reStructuredText
:sync: rst
```{code-block} rst
.. click:source::

   from click import echo, command

   @command
   def yo_cli():
       echo("Yo!")
```
`````
``````

Put the code above in a `click:source` directive, and the following Python code in a `click:run` block:

``````{tab-set}
`````{tab-item} MyST Markdown
:sync: myst
````{code-block} markdown
:emphasize-lines: 6
```{click:run}
result = invoke(yo_cli, args=["--help"])

assert result.exit_code == 0, "CLI execution failed"
assert not result.stderr, "Found error messages in <stderr>"
assert "Usage: yo-cli [OPTIONS]" in result.stdout, "Usage line not found in help screen"
```
````
`````

`````{tab-item} reStructuredText
:sync: rst
```{code-block} rst
:emphasize-lines: 7
.. click:run::

   result = invoke(yo_cli, args=["--help"])

   assert result.exit_code == 0, "CLI execution failed"
   assert not result.stderr, "Found error messages in <stderr>"
   assert "Usage: yo-cli [OPTIONS]" in result.stdout, "Usage line not found in help screen"
```
`````
``````

The block collects the `result` of the `invoke` call, then inspects its `exit_code`, `stderr` and `stdout` with `assert` statements.

If the CLI changes and its help screen is no longer what the test expects, the build breaks with a message similar to:

```{code-block} text
:emphasize-lines: 23
Versions
========

* Platform:         darwin; (macOS-15.5-arm64-64bit)
* Python version:   3.11.11 (CPython)
* Sphinx version:   8.2.3
* Docutils version: 0.21.2
* Jinja2 version:   3.1.6
* Pygments version: 2.19.2

Loaded Extensions
=================

(...)
* myst_parser (5.2.0)
* click_extra.sphinx (10.6.0)

Traceback
=========

      File "(...)/click_extra/sphinx/click_runner.py", line 422, in run_cli
        raise _locate_assertion(error, directive, source_code, location) from error
    AssertionError: (...)/docs/index.md:16: click:run assertion failed: assert "Usage: yo-cli [OPTIONS]" in result.stdout, "Usage line not found in help screen" (Usage line not found in help screen)

The full traceback has been saved in:
/var/folders/gr/1frk79j52flczzs2rrpfnkl80000gn/T/sphinx-err-5l6axu9g.log
```

The error names the page and the line of the failed assertion, and quotes that line. A parallel build, like one with `--jobs auto`, shows no frame of the page, so this line alone locates the failure.

Having your build fail when something unexpected happens is a great signal to catch regressions early.

On the other hand, if the build succeeds, the `click:run` block will render as usual with the result of the invocation:

```{click:source}
:hide-source:
from click import echo, command

@command
def yo_cli():
    echo("Yo!")
```

```{click:run}
:emphasize-result-lines: 2
result = invoke(yo_cli, args=["--help"])

assert result.exit_code == 0, "CLI execution failed"
assert not result.stderr, "Found error messages in <stderr>"
assert "Usage: yo-cli [OPTIONS]" in result.stdout, "Usage line not found in help screen"
```

### Syntax highlight language

By default, code blocks produced by the directives are automatically highlighted with these languages:

- `click:source`: [`python`](https://pygments.org/docs/lexers/#pygments.lexers.python.PythonLexer)
- `click:run`: [`ansi-shell-session`](pygments.md#lexer-variants)

To override these defaults, pass the language as an optional parameter to the directive.

Take a CLI that only prints SQL queries:

```{click:source}
:emphasize-lines: 6
from click_extra import echo, command, option

@command
@option("--name")
def sql_output(name):
    sql_query = f"SELECT * FROM users WHERE name = '{name}';"
    echo(sql_query)
```

Then you can force the SQL Pygments highlighter on its output by passing the [short name of that lexer (`sql`)](https://pygments.org/docs/lexers/#pygments.lexers.sql.SqlLexer) as the first argument to the directive:

````{code-block} markdown
:emphasize-lines: 1
```{click:run} sql
invoke(sql_output, args=["--name", "Joe"])
```
````

And renders to:

```{click:run} sql
:force:
:emphasize-result-lines: 2
result = invoke(sql_output, args=["--name", "Joe"])
assert result.exit_code == 0
assert result.output == "SELECT * FROM users WHERE name = 'Joe';\n"
```

See how the output (the second line above) is now rendered with the `sql` Pygments lexer, which is more appropriate for SQL queries. But of course it also parse and renders the whole block as if it is SQL code, which mess up the rendering of the first line, as it is a shell command.

The SQL lexer cannot parse that first line, so without the `:force:` option below, Sphinx logs a warning about it:

```{code-block} text
.../docs/sphinx.md:257: WARNING: Lexing literal_block "$ sql-output --name Joe\nSELECT * FROM users WHERE name = 'Joe';" as "sql" resulted in an error at token: '$'. Retrying in relaxed mode. [misc.highlighting_failure]
```

To highlight the block without that warning, add `:force:`. This option of Sphinx's `code-block` directive, which `click:run` passes on, lexes the block in relaxed mode from the start. A build under `--fail-on-warning` needs it, so the block above carries it:

````{code-block} markdown
:emphasize-lines: 2
```{click:run} sql
:force:
invoke(sql_output, args=["--name", "Joe"])
```
````

```{hint}
Alternatively, you can force syntax highlight with the `:language:` option, which takes precedence over the default language of the directive.
```

### CLI reference tree

The `click:tree` directive walks a Click command group at build time and expands into a full CLI reference page: a summary table on top, then one `--help` capture per command, nested by depth. It is meant to replace per-project hand-rolled scripts that generate the same scaffolding (a summary table, anchors, one `click:run` per command) by hand.

The directive finds the subcommands the way the [`--tree` flag](tree.md) does: in the order the group lists them, lazily-registered ones included and hidden ones left out.

The required argument is a Python expression evaluated in the per-document runner namespace; it must resolve to a {py:class}`click.Command`. The optional body is Python preamble that runs in the same namespace before the expression is evaluated, so you can either rely on a prior `click:source` import or inline the import in the directive's body.

Here is a small recipe CLI to demonstrate:

```{click:source}
from click_extra import echo, command, group, option

@group()
def kitchen():
    """Manage kitchen tools and recipes."""

@kitchen.command()
@option("--minutes", type=int, default=5)
def boil(minutes):
    """Boil water for tea."""
    echo(f"Boiling for {minutes} minutes.")

@kitchen.group()
def pantry():
    """Inspect pantry contents."""

@pantry.command()
def jars():
    """List jars on the shelf."""
    echo("Olives, honey, pickles.")

@pantry.command()
@option("--fruit", default="apple")
def count(fruit):
    """Count fruits in the basket."""
    echo(f"Three {fruit}s.")
```

A single `click:tree` invocation expands into a summary table plus one `--help` capture for `kitchen`, `kitchen boil`, `kitchen pantry`, `kitchen pantry count`, and `kitchen pantry jars`:

````{code-block} markdown
```{click:tree} kitchen
:root-label: kitchen --help
```
````

Which renders as:

```{click:tree} kitchen
:root-label: kitchen --help
```

#### Tree options

| Option             | Description                                                                                                        | Default                                                                        |
| ------------------ | ------------------------------------------------------------------------------------------------------------------ | ------------------------------------------------------------------------------ |
| `:max-depth:`      | Maximum recursion depth into nested groups.                                                                        | `10`                                                                           |
| `:heading-offset:` | Shift all generated headings down by N levels. Override when the auto-detected depth is wrong for the page layout. | Surrounding section depth (root nested one level below the enclosing section). |
| `:anchor-prefix:`  | Slug prefix for every generated anchor.                                                                            | Slug of the CLI name.                                                          |
| `:label-prefix:`   | Display prefix for the command labels in the table and headings.                                                   | The CLI name.                                                                  |
| `:root-label:`     | Heading text for the root `--help` block.                                                                          | `"Help screen"`                                                                |
| `:no-table:`       | Skip the summary table.                                                                                            | Table is rendered.                                                             |
| `:no-root:`        | Skip the root `--help` block.                                                                                      | Root block is rendered.                                                        |

#### Inline import in the directive body

If the CLI lives in your package, you can skip the seed `click:source` block and import directly in the body:

````{code-block} markdown
```{click:tree} demo
from click_extra.cli import demo
```
````

The rendered output is identical to the kitchen example above: a summary table and one `--help` block per (sub)command. The only difference is where the CLI comes from: a package import instead of a preceding `click:source` block.

```{note}
`click:tree` is currently MyST-only because the expanded scaffolding uses MyST's `(label)=` anchor syntax and pipe tables. An rST equivalent would emit `.. _label:` targets and `list-table::` directives instead; it has not been implemented yet.
```

### Configuration reference

The `click:config` directive documents a CLI's [`config_schema`](config.md) at build time: a summary table linking each option to its section, then one heading per option with its docstring, type, default, and a TOML example pinned to the default value. Like `click:tree`, it replaces per-project hand-rolled generators that produce the same reference from the schema dataclass by hand.

The required argument is a Python expression evaluated in the per-document runner namespace. It accepts either a {py:class}`click.Command` whose `config_schema` is wired (the schema is pulled off its `ConfigOption`), or a schema dataclass directly. The optional body is Python preamble, same as `click:tree`.

Click Extra's own CLI declares a `config_schema`, so a single invocation documents its `[tool.click-extra]` section:

````{code-block} markdown
```{click:config} demo
from click_extra.cli import demo
```
````

Which renders as:

```{click:config} demo
from click_extra.cli import demo
```

#### Config options

| Option             | Description                                                                                                        | Default                                                                           |
| ------------------ | ------------------------------------------------------------------------------------------------------------------ | --------------------------------------------------------------------------------- |
| `:heading-offset:` | Shift all generated headings down by N levels. Override when the auto-detected depth is wrong for the page layout. | Surrounding section depth (options nested one level below the enclosing section). |
| `:section:`        | TOML table header shown in the per-option examples. An explicitly empty value suppresses the header.               | `tool.{cli-name}` when the argument is a CLI; no header for a bare schema.        |
| `:no-table:`       | Skip the summary table.                                                                                            | Table is rendered.                                                                |
| `:no-examples:`    | Skip the TOML example blocks.                                                                                      | Examples are rendered.                                                            |

Option metadata comes from the `schema_field_infos()` introspection helper, which is also part of the public API for CLIs that render their own configuration reference (a `show-config` table, say): dotted kebab-case keys, type annotations, defaults from a pristine schema instance, and attribute docstrings. Docstrings are parsed as the host document's markup, and their first paragraph doubles as the option's summary in the table.

```{caution}
Attribute docstrings are recovered from the schema's source file. A schema defined inline in a `click:source` block was born in an `exec` call, has no source file, and therefore documents its options without descriptions. Import the schema from a real module instead, as in the example above.
```

A heading in a docstring becomes a section of the page, and a level-1 heading becomes a top-level section of the document. A line wrap that leaves a lone `=` or `-` under a paragraph is enough to make one. So `click:config` reports each heading as a warning of type `click_extra.config_docstring_heading`, at the line of the directive, with the option and the line of its docstring. To fail the build on it, list it in [`click_extra_fail_on_warnings`](#failing-on-chosen-warnings):

```{code-block} python
:caption: `conf.py`
click_extra_fail_on_warnings = ["click_extra.config_docstring_heading"]
```

```{note}
`click:config` is currently MyST-only: place it in a `.md` document with `myst_parser` enabled. Like `click:tree`, an rST equivalent has not been implemented yet.
```

## GitHub alerts

A [GitHub-flavored Markdown alert](https://docs.github.com/en/get-started/writing-on-github/getting-started-with-writing-and-formatting-on-github/basic-writing-and-formatting-syntax#alerts) is a blockquote GitHub renders as a colored callout. `myst-parser` renders it as an admonition through its [`alert` syntax extension](https://myst-parser.readthedocs.io/en/latest/syntax/optional.html), so the same source renders on GitHub and in the built documentation. Enable it in your Sphinx configuration:

```{code-block} python
:caption: `conf.py`
myst_enable_extensions = ["alert"]
```

```{versionchanged} 10.0.0
Click Extra no longer converts alerts itself. The `sphinx` extra requires `myst-parser` `5.2.0` or newer, which carries the `alert` extension that `5.1.0` introduced.
```

Write alerts using GitHub's blockquote syntax:

```{code-block} markdown
> [!NOTE]
> This is a note that will render as an admonition in Sphinx.

> [!WARNING]
> Reader discretion is strongly advised.
```

These render in Sphinx as:

> [!NOTE]
> This is a note that will render as an admonition in Sphinx.

> [!WARNING]
> Reader discretion is strongly advised.

## Todo-list deduplication

[`sphinx.ext.todo`](https://www.sphinx-doc.org/en/master/usage/extensions/todo.html) collects doctree nodes, not documented objects. A `{todo}` written once in a docstring therefore lands on the `todolist` page once per *rendering* of that docstring, and two conventions common to autodoc projects render one docstring several times:

- **A full-API page plus per-feature pages.** A project that documents every module on one page, then documents the same modules again next to the prose explaining them, renders each docstring twice. Marking the second block `:no-index:` does not help: that option suppresses the cross-reference target and the search-index entry, and leaves the docstring rendered in full.
- **A package that re-exports its members.** `automodule` documents the imported names a package lists in `__all__`, so a symbol shows up once under the package and once under the module defining it. Both renderings can land on the same page. autodoc labels a re-exported attribute with a different path under each, so the hook compares the objects the two paths import.

The two multiply, so a single `{todo}` can land on the [todo-list](todolist.md) four times.

Nothing upstream deduplicates, so `click_extra.sphinx` trims the surplus nodes just before the list is rendered. No configuration is needed, and a project that enables neither the extension nor a `todolist` never notices the hook.

Among the renderings of one directive, the surviving entry is the first in *(reached through a defining module, document name, position in the document)* order. So a symbol reached through both its package and its module keeps the module's attribution, and a reader following the *original entry* backlink lands on the same page from one build to the next.

Set the flag to get Sphinx's raw output back, one entry per rendering:

```{code-block} python
:caption: `conf.py`
click_extra_dedupe_todos = False
```

## Todos missing from the todo-list

A docstring that no page renders never reaches `sphinx.ext.todo`, so the `todolist` page misses every `{todo}` written in it. This is the case for the docstring of a private module, of a private member that `:members:` skips, and of a nested function.

`click_extra.sphinx` reports each of these todos as a warning of type `click_extra.todo_unrendered`, at the file and line of the directive. To fix one, move the `{todo}` into a docstring that a page renders, or into a page of the documentation.

The check reads the source of every module in a package that `automodule` documents, private modules included. It finds the MyST fences (```` ```{todo} ```` and `:::{todo}`) and the reST directives (`.. todo::`), and skips the ones quoted in a code block. A docstring that autodoc renders under a re-exported path counts as rendered. Like the consistency checks of Sphinx, the check runs only on a build that reads at least one page, and only with `sphinx.ext.todo` and `todo_include_todos = True`.

To fail the build on the warning, list it in [`click_extra_fail_on_warnings`](#failing-on-chosen-warnings):

```{code-block} python
:caption: `conf.py`
click_extra_fail_on_warnings = ["click_extra.todo_unrendered"]
```

To silence it, list it in `suppress_warnings` instead.

## Todo-list in page order

The `todolist` page lists its entries page by page, in the order `sphinx.ext.todo` holds them. A serial read fills that order page by page, in name order. A parallel read, started with `--jobs`, fills it in the order its workers finish, so the list changes from one build to the next: [sphinx-doc/sphinx#14809](https://github.com/sphinx-doc/sphinx/pull/14809). `click_extra.sphinx` sorts the entries by page once the read is over, so both reads give the same list. It is inert on a project that does not enable `sphinx.ext.todo`.

A serial read breaks the links of the entries instead. It keeps the doctree of each page in memory for the write, and `sphinx.ext.todo` holds the very nodes of its todos. Writing the page of a todo resolves its cross-references against that page, so the `todolist`, written after it, links a bare fragment like `#ripen`, which none of its own anchors matches. The extension gives `sphinx.ext.todo` copies of the todos once the read is over, so each link of the `todolist` leads to the page of its target, as after a parallel read.

## Failing on chosen warnings

Sphinx fails a build on warnings all or nothing: `--fail-on-warning` counts every warning, and [`suppress_warnings`](https://www.sphinx-doc.org/en/master/usage/configuration.html#confval-suppress_warnings) can hide a type but never make one fatal. A project that lives with some warnings, like unresolved references to third-party names, then cannot stop the build on the ones it does not accept.

List those types in `click_extra_fail_on_warnings`, with the syntax of `suppress_warnings`: `myst` covers every subtype, `myst.xref_missing` only that one.

```{code-block} python
:caption: `conf.py`
click_extra_fail_on_warnings = ["myst.xref_missing"]
```

The build still runs to its end and reports every warning. Then it exits with status `1`, after one error that names the types it matched. A type that `suppress_warnings` also covers stays silent and never fails the build. The list is empty by default, which leaves Sphinx's behavior as it is.

`myst.xref_missing` is the case this was written for. myst-parser resolves every link to an anchor, on the same page or on another one, against what the build produced. For a link it cannot place, it logs that warning and ships the link as written anyway, so a dead fragment reaches the published site behind a green build. Before you list it:

- Set `myst_heading_anchors`. Without it, myst-parser registers no heading as a target, so it warns on every link to a heading, even one that works because docutils emits a matching HTML `id`.
- A raw-HTML anchor like `<a name="...">` is invisible to myst-parser on any page, so a link to one warns. To keep such a link without suppressing the whole type, add its target to `nitpick_ignore` as `("myst", "{target}")`.

Sphinx has an open request for this feature: [sphinx-doc/sphinx#7949](https://github.com/sphinx-doc/sphinx/issues/7949).

## Stable changelog anchors

docutils builds the ID of a section from its title, minus its leading digits and punctuation. Nothing is left of a release title like `1.4.2 (2026-03-15)`, so each release section takes the next value of a counter: `#id1` for the newest release, `#id2` for the one before it. Each new release shifts them all, and a saved link to `#id40` lands on another release.

Set `click_extra_release_anchors` to anchor each release on its version instead, like `#v1-4-2`:

```{code-block} python
:caption: `conf.py`
click_extra_release_anchors = True
```

The extension renames each section titled like a release, on every page. The release in preparation, titled `1.5.0.dev0 (unreleased)`, takes the anchor of the version it ships as, `#v1-5-0`, so a link to it still works once it is released. A Markdown link like `[1.4.2](changelog.md#v1-4-2)` resolves against the new anchor.

The value is `False` by default, because the version anchors replace the `#idN` ones: a published link to one of those stops working once.

## Crosshair on two-axis tables

In a [two-axis table](table.md#two-axis-tables), the extension highlights the row and the column of the cell under the pointer, headers included, and outlines the cell itself. A reader of a wide grid can then trace a cell to its row label and its column header without counting columns. Move the pointer over this table to see it:

| ↓ City \\ Month → | Jan | Apr | Jul | Oct |
| :---------------- | --: | --: | --: | --: |
| Paris             |   7 |  16 |  25 |  16 |
| Oslo              |   0 |  10 |  22 |  10 |
| Lima              |  26 |  25 |  19 |  20 |

A cell whose whole content is one link becomes clickable over its full area, like a check mark that links to its evidence.

Both apply only to the tables whose top-left cell opens on the `↓` arrow. A table with a merged cell keeps its full-cell links but gets no crosshair, since its cells no longer line up with its columns. The extension writes the stylesheet and the script into the build. The colors come from the theme variables of [Furo](https://github.com/pradyunsg/furo), with a fallback for other themes.

## Vertical tab-sets

A [sphinx-design](https://sphinx-design.readthedocs.io) `tab-set` with many tabs, like the install channels of a project, wraps its labels into a strip that is hard to read. sphinx-design `0.8.0` stacks the labels down a left rail, with the selected pane on the right, for a tab-set that sets `:orientation: vertical`. The [install page](install.md#installation-methods) sets it.

The extension lays out a tab-set marked with the `tabs-vertical` class the same way, for a project on an older sphinx-design. On a screen narrower than `50em`, the tab-set falls back to the horizontal layout. A tab-set nested inside a pane keeps the horizontal layout too. The class is inert on a project that does not load sphinx-design.

```{warning}
The `tabs-vertical` class is deprecated and stops working in click-extra `11.0.0`. Each tab-set that carries it gets a `click_extra.tabs_vertical` warning, which `--fail-on-warning` turns into a failed build.
```

Replace the class with the option:

``````{code-block} diff
 `````{tab-set}
-:class: tabs-vertical
+:orientation: vertical
 ````{tab-item} Apple
``````

To keep the class on a sphinx-design older than `0.8.0`, list `click_extra.tabs_vertical` in `suppress_warnings`.

## Viewcode pages nothing links to

[`sphinx.ext.viewcode`](https://www.sphinx-doc.org/en/master/usage/extensions/viewcode.html) publishes the highlighted source of each module that a documented object comes from, and gives the object a `[source]` link to it. It also reads modules where it finds none of the objects it looks for: for a documented constant, it looks in the module of the value's class, like `re` for a compiled pattern. Each such module becomes a page that only the `_modules/` index links to.

A serial read publishes such a page only for the last document it reads. A parallel read, started with `--jobs`, publishes all of them: [sphinx-doc/sphinx#14675](https://github.com/sphinx-doc/sphinx/issues/14675). The extension drops these modules once the read is over, so both reads publish the same pages. It is inert on a project that does not enable `sphinx.ext.viewcode`.

viewcode also keeps a module whose source it cannot read. An attribute set to a builtin class, like a `group_class` set to `type`, sends it to `builtins`, which has no source. viewcode publishes no page for such a module, but its `_modules/` index links one. The extension drops these modules too, so the index links only pages that exist.

## Viewcode links that reach their object

Each page of `sphinx.ext.viewcode` links every documented object of its module back to the description of the object, through a `[docs]` link. viewcode builds all the links of a page from one module path: the path of the first signature that made it read the module. A documented instance reports the module of its class, so an instance documented before its class gives the page of that class's module the module path of the instance. The links then lead to anchors that do not exist: [sphinx-doc/sphinx#14815](https://github.com/sphinx-doc/sphinx/pull/14815). Which signature comes first follows the read order, so a parallel read can change the links from one build to the next. The extension points each link at the anchor of its object. It is inert on a project that does not enable `sphinx.ext.viewcode`.

To find that anchor, the extension reads where the Python domain indexes each object. A parallel read merges the index of each worker over the entries already merged. So the alias that a page re-exporting an object declares with `:canonical:` can replace the definition that the page of its module registered, and the links of that module then miss their anchors. A serial read keeps the definition. The extension puts each replaced definition back, so the cross-references to that object also lead to the page of its module, as in a serial read. This part applies with or without `sphinx.ext.viewcode`.

## Autodoc members in any read order

autodoc lists as a member each name of the `__annotations__` of a module or a class. To find the type of a documented attribute, it also copies there the annotations that only the source holds, like the names of an `if TYPE_CHECKING:` block or the `self.x: T` of an `__init__`. It makes that copy only when it documents an attribute of the same module, so a page lists those names only after a page read before it documented such an attribute. In a parallel read, a worker can read the page first, and the published API then leaves those names out. The extension copies the annotations before autodoc lists the members of a module or a class, so every read lists the same members. It is inert on a project that does not enable `sphinx.ext.autodoc`.

## Dead internal links

Sphinx warns about a cross-reference it cannot resolve, but writes a raw HTML link, or a link that an extension builds, as it is. Such a link can lead to a page the build does not write, or to an anchor its page lost. Once the build is over, the extension reads each HTML page of the build and warns about each `<a href>` that leads to no file of the output folder, or to a fragment that its target page does not define. A page gets one warning for each dead link, however many times it holds it. A page that an older build left in the output folder, like the page of a deleted document, is read as a link target alone: its own links can lead to pages that went away with its source. The check skips a link with a scheme or a host, which leaves the build, and a link that opens on `/`, which depends on where the site is served.

Each warning has the `click_extra.dead_link` type, so `--fail-on-warning` fails the build on it. List the type in `suppress_warnings` to turn the check off, or in `click_extra_fail_on_warnings` to fail the build on dead links alone: see [failing on chosen warnings](#failing-on-chosen-warnings). A builder that writes no HTML skips the check.

## Build markers out of a published tree

The HTML builder writes `.buildinfo` into the output folder, and `.buildinfo.bak` when the configuration changed, whatever the settings: they record the configuration of the build. It also creates `_sources/` before it reads `html_copy_source`, so a project that turns that setting off gets an empty folder. A deploy that uploads dot files, like `wrangler deploy`, publishes the two markers with the site.

Set `click_extra_prune_build_artifacts` to delete an empty `_sources/` folder once a build ends:

```{code-block} python
:caption: `conf.py`
click_extra_prune_build_artifacts = True
```

In a GitHub Actions build, the extension also deletes the two markers. A local build keeps them: an incremental build needs `.buildinfo` to see a changed setting of the HTML output.

## Lean doctrees for `{eval-rst}` pages

Sphinx pickles the doctree of each page it reads, and leaves the build environment out of the pickle. myst-parser parses an [`{eval-rst}` block](https://myst-parser.readthedocs.io/en/latest/syntax/roles-and-directives.html#how-directives-parse-content) into a separate document, which holds the environment, and the nodes it moves into the page keep a reference to that document. Without a fix, each page with such a block pickles the whole environment with its doctree: on a project with an API reference, these doctrees weigh megabytes each, which costs disk space, memory and build time.

The extension points every node at its own page before Sphinx pickles it, which leaves the environment out. The `python:render-rst` and `python:render-myst` [directives](python-directives.md) move nodes the same way, and get the same fix.

## Class diagrams that let the page scroll

With [sphinxcontrib-mermaid](https://github.com/mgaitan/sphinxcontrib-mermaid) loaded and its d3 zoom on, the mouse wheel scrolls the page over the class diagrams of `autoclasstree`, instead of zooming them:

```{code-block} python
:caption: `conf.py`
extensions = [
    ...
    "click_extra.sphinx",
    "sphinxcontrib.mermaid",
]
mermaid_d3_zoom = True
```

`mermaid_d3_zoom` makes sphinxcontrib-mermaid attach the wheel and drag handlers of d3 to every diagram of a page. It has no per-diagram opt-out, and the zoom of its fullscreen viewer needs the same option. A class inheritance tree is often taller than the screen, and the wheel then zooms the tree where the reader wants to scroll. The extension wraps each `autoclasstree` diagram in a container whose inline diagram ignores the pointer. Other diagrams keep their zoom, and so does the fullscreen viewer, which copies the diagram out of the container.

The fix is inert on a project that does not load sphinxcontrib-mermaid, or that leaves `mermaid_d3_zoom` off.

## GitHub link checks with a token

Set `GITHUB_TOKEN` in the environment of the `linkcheck` builder, and the extension signs each of its requests to github.com with that token:

```{code-block} yaml
:caption: `.github/workflows/docs.yaml`
- name: Check links
  run: sphinx-build --builder linkcheck docs docs/_linkcheck
  env:
    GITHUB_TOKEN: ${{ secrets.GITHUB_TOKEN }}
```

GitHub throttles anonymous requests to about one a minute, which overruns the link check of a site with many links to github.com. A local build has no token, so its requests stay anonymous.

Release downloads stay anonymous too: with an `Authorization` header, github.com redirects them to a signed URL that answers 401. The extension adds its entry to [`linkcheck_auth`](https://www.sphinx-doc.org/en/master/usage/configuration.html#confval-linkcheck_auth) after the entries of `conf.py`. Sphinx signs a request with the first entry whose pattern matches its URL, so an entry of the project keeps precedence.

## Years in an announcement banner

{func}`~click_extra.sphinx.announcement.years_since` counts the whole years from a date to the day of the build, so the figure of a banner like "maintained for 5+ years" stays current:

```{code-block} python
:caption: `conf.py`
from datetime import date

from click_extra.sphinx.announcement import years_since

orchard_years = years_since(date(2019, 4, 1))
html_theme_options = {
    "announcement": f"This orchard has grown pears for {orchard_years}+ years.",
}
```

The count goes up on each anniversary of the date, never before it. A count of days divided by 365 would run a day ahead for each leap day in between.

## Social card titles without an icon gap

A page title that opens on an icon, like `` # {octicon}`flame` Recipes `` with [sphinx-design](https://sphinx-design.readthedocs.io), renders as the SVG of the icon, a space and the text. [sphinxext-opengraph](https://github.com/sphinx-doc/sphinxext-opengraph) copies that text into the `og:title` of the page with its leading space, so the social card reads `" Recipes"`: [sphinx-doc/sphinxext-opengraph#150](https://github.com/sphinx-doc/sphinxext-opengraph/pull/150). The extension removes the space for sphinxext-opengraph alone, and gives the theme the title unchanged. It is inert on a project that does not enable sphinxext-opengraph.

## ANSI shell sessions

The extension registers Click Extra's [ANSI-capable lexers](pygments.md#ansi-language-lexers) with Sphinx's highlighter. Name one as the language of a code block, and the escape sequences render as colors instead of raw bytes:

``````{tab-set}
`````{tab-item} MyST Markdown
:sync: myst
````{code-block} markdown
:emphasize-lines: 1
```{code-block} ansi-shell-session
$ my-cli --help
[1mUsage:[0m [1mmy-cli[0m [36m[2m[OPTIONS][0m [36m[2mCOMMAND[0m [36m[2m[ARGS][0m...

  Manage recipes and shopping lists.

[1mOptions:[0m
  [36m--name[0m [36m[2mTEXT[0m    Your name.
  [36m--help[0m          Show this message and exit.
```
````
`````

`````{tab-item} reStructuredText
:sync: rst
```{code-block} rst
:emphasize-lines: 1
.. code-block:: ansi-shell-session

    $ my-cli --help
    [1mUsage:[0m [1mmy-cli[0m [36m[2m[OPTIONS][0m [36m[2mCOMMAND[0m [36m[2m[ARGS][0m...

      Manage recipes and shopping lists.

    [1mOptions:[0m
      [36m--name[0m [36m[2mTEXT[0m    Your name.
      [36m--help[0m          Show this message and exit.
```
`````
``````

Either form renders in full color:

```{code-block} ansi-shell-session
$ my-cli --help
[1mUsage:[0m [1mmy-cli[0m [36m[2m[OPTIONS][0m [36m[2mCOMMAND[0m [36m[2m[ARGS][0m...

  Manage recipes and shopping lists.

[1mOptions:[0m
  [36m--name[0m [36m[2mTEXT[0m    Your name.
  [36m--help[0m          Show this message and exit.
```

The [lexer variants](pygments.md#lexer-variants) table lists every language these lexers cover, and [lexers usage](pygments.md#lexers-usage) shows what the same block looks like without them.

## Legacy MyST + reStructuredText syntax

A project mixing MyST and reStructuredText can keep its reStructuredText snippets inside a MyST page.

This relies on MyST's ability to embed reStructuredText within MyST documents, via the [`{eval-rst}` directive](https://myst-parser.readthedocs.io/en/latest/syntax/roles-and-directives.html#how-directives-parse-content).

So instead of using the `{click:source}` and `{click:run}` MyST directive, you can wrap your reStructuredText code blocks with `{eval-rst}`:

````{code-block} markdown
:emphasize-lines: 1
```{eval-rst}
.. click:source::

   from click import echo, command

   @command
   def yo_cli():
       echo("Yo!")

.. click:run::

    invoke(yo_cli)
```
````

Which renders to:

```{eval-rst}
.. click:source::

   from click import echo, command

   @command
   def yo_cli():
       echo("Yo!")

.. click:run::

    invoke(yo_cli)
```

````{warning}
CLI states and references are lost as soon as an `{eval-rst}` block ends. So a `.. click:source::` directive needs to have all its associated `.. click:run::` calls within the same rST block.

If not, you are likely to encounter execution tracebacks such as:
```pytb
  File ".../click-extra/docs/sphinx.md:372", line 1, in <module>
NameError: name 'yo_cli' is not defined
```
````
