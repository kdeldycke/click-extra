# {octicon}`log` Logging

The Python's standard library [`logging` module](https://docs.python.org/3/library/logging) is a bit tricky to use. Click Extra provides pre-configured helpers with sane defaults to simplify the logging configuration.

## Colored verbosity

`@command` and `@group` add a colored `--verbosity` option out of the box. Crank it to `DEBUG` and you see exactly which loggers were touched, at which level, when:

```{click:source}
:emphasize-lines: 3
from click_extra import command, echo

@command
def my_cli():
    echo("It works!")
```

```{click:run}
:emphasize-result-lines: 1
result = invoke(my_cli, args=["--verbosity", "DEBUG"])
assert result.exit_code == 0
assert "Set <Logger click_extra (DEBUG)> to DEBUG." in result.stderr, "missing DEBUG message"
assert "Set <RootLogger root (DEBUG)> to DEBUG." in result.stderr, "missing DEBUG message"
```

Each logger's level prints as a debug message. They are set to `DEBUG` at the start of the command, and get the level they had before back at the end: `WARNING` here. The `--verbosity` flag also surfaces in `--help`:

```{click:run}
:emphasize-result-lines: 35-36
result = invoke(my_cli, args=["--help"])
assert result.exit_code == 0
assert "--verbosity" in result.stdout, "missing --verbosity option"
```

Default behavior of the option:

- print to `<stderr>`,
- send messages to the `root` logger,
- show `WARNING`-level messages and above,
- use `{`-style format strings,
- render logs with the `{levelname}: {message}` format,
- start a message spanning several lines on the line below its `{levelname}:` prefix, so a block like a command's output keeps its columns,
- color the log's `{levelname}` variable.

```{tip}
The log level reconciled from `--verbosity`, `-v`, `-q` and `--debug` is published on `ctx.meta` as `VERBOSITY_LEVEL`, alongside the raw `VERBOSITY`, `VERBOSE`, `QUIET` and `DEBUG` values from each option. See the [available keys](context.md#available-keys) table to read them from your own callbacks.
```

```{important}
Besides `--verbosity`, there are the [`-v`/`--verbose`](#click_extra.logging.VerboseOption) and [`-q`/`--quiet`](#click_extra.logging.QuietOption) options. They both work relative to `--verbosity`: `-v` raises the level in steps and `-q` lowers it, simply by repeating them.

A fourth, [`--debug`](#click_extra.logging.DebugOption), is shorthand for `--verbosity DEBUG`.

The rest of this documentation focuses on the canonical `--verbosity` option, to keep things simple.
```

### Standalone option

The verbosity option can be used independently of `@command`, and you can attach it to a vanilla Click command:

```{click:source}
:emphasize-lines: 6
import logging
import click
import click_extra

@click.command
@click_extra.verbosity_option
def vanilla_command():
    click.echo("It works!")
    logging.info("We're printing stuff.")
```

```{click:run}
:emphasize-result-lines: 5
result = invoke(vanilla_command, args=["--help"])
assert result.exit_code == 0
assert "--verbosity LEVEL  Either CRITICAL, ERROR, WARNING, INFO, DEBUG." in result.stdout, "missing --verbosity option"
```

```{click:run}
result = invoke(vanilla_command)
assert result.exit_code == 0
assert result.stdout == "It works!\n"
assert not result.stderr
```

```{click:run}
result = invoke(vanilla_command, args=["--verbosity", "INFO"])
assert result.exit_code == 0
assert result.stdout == "It works!\n"
assert "We're printing stuff." in result.stderr
```

The `-v`/`--verbose` option can also be used as a standalone option:

```{click:source}
import logging
import click
import click_extra

@click.command
@click_extra.verbose_option
def verbose_command():
    click.echo("It works!")
    logging.info("We're printing stuff.")
```

```{click:run}
result = invoke(verbose_command, args=["--help"])
assert result.exit_code == 0
assert "-v, --verbose" in result.stdout
assert "--verbosity" not in result.stdout
```

```{click:run}
result = invoke(verbose_command)
assert result.exit_code == 0
assert result.stdout == "It works!\n"
assert not result.stderr
```

```{click:run}
result = invoke(verbose_command, args=["-v"])
assert result.exit_code == 0
assert result.stdout == "It works!\n"
assert "We're printing stuff." in result.stderr
```

### Symmetric `-q`/`--quiet`

`-q`/`--quiet` is the mirror image of `-v`/`--verbose`: each repetition lowers the verbosity one level instead of raising it. Both flags share a single counter centered on the default `WARNING` level, so passing both cancels out.

```{click:source}
import logging
import click
from click_extra import quiet_option, verbose_option

@click.command
@verbose_option
@quiet_option
def weather():
    logging.critical("Storm warning issued.")
    logging.error("Sensor offline.")
    logging.warning("Strong winds expected.")
    logging.info("Sky is clear.")
    logging.debug("Humidity at 47%.")
```

By default the command reports `WARNING` and above:

```{click:run}
result = invoke(weather)
assert result.exit_code == 0
assert "Strong winds expected." in result.stderr
assert "Sky is clear." not in result.stderr
```

A single `-q` drops the level one step to `ERROR`, hiding the warning:

```{click:run}
result = invoke(weather, args=["-q"])
assert result.exit_code == 0
assert "Sensor offline." in result.stderr
assert "Strong winds expected." not in result.stderr
```

Repeat it to go quieter still; `-qq` keeps only `CRITICAL`:

```{click:run}
result = invoke(weather, args=["-qq"])
assert result.exit_code == 0
assert "Storm warning issued." in result.stderr
assert "Sensor offline." not in result.stderr
```

Since `-v` and `-q` form a single signed counter, mixing them nets out. `-v -q` leaves the level untouched:

```{click:run}
result = invoke(weather, args=["-v", "-q"])
assert result.exit_code == 0
assert "Strong winds expected." in result.stderr
assert "Sky is clear." not in result.stderr
```

```{note}
`-q` stops at `CRITICAL`, the quietest level: it never suppresses `CRITICAL` messages themselves. It also does not silence regular `echo` output, apart from the [status lines](config.md#get-configuration-values) of `--config` and `--no-config`, which follow the level.
```

### Shorthand `--debug`

`--debug` is `--verbosity DEBUG` under the name people reach for. It is the one level worth a flag of its own: the quiet end of the scale is already served by `-q`, repeatably, and nobody types `--critical` to be told less.

```{click:source}
import logging
import click
from click_extra import debug_option, verbosity_option

@click.command
@verbosity_option
@debug_option
def kettle():
    logging.debug("Element drawing 2.4 kW.")
    logging.warning("Descaling due.")
```

```{click:run}
result = invoke(kettle)
assert result.exit_code == 0
assert "Descaling due." in result.output
assert "Element" not in result.output
```

```{click:run}
result = invoke(kettle, args=["--debug"])
assert result.exit_code == 0
assert "Element drawing 2.4 kW." in result.output
```

Unlike `-v` and `-q`, it does not join their arithmetic. It asks for the loudest level there is, so no combination of the other three can ask for more, and it wins outright whichever order the options are given in:

```{click:run}
for args in (
    ["--verbosity", "CRITICAL", "--debug"],
    ["--debug", "--verbosity", "CRITICAL"],
):
    result = invoke(kettle, args=args)
    assert result.exit_code == 0
    assert "Element drawing 2.4 kW." in result.output, args
```

### Default logger

The `--verbosity` option is by default attached to the [global `root` logger](https://github.com/python/cpython/blob/3.14/Lib/logging/__init__.py#L1997).

Module-level helpers like [`logging.debug`](https://docs.python.org/3/library/logging.html?highlight=logging#logging.Logger.debug) then work directly, with no logger setup and minimal code:

```{click:source}
:emphasize-lines: 1, 9-13
import logging
import click
import click_extra

@click.command
@click_extra.verbosity_option
def my_cli():
    # Print a message for each level.
    logging.critical("Complete meltdown!")
    logging.error("Does not compute.")
    logging.warning("Mad scientist at work!")
    logging.info("This is a message.")
    logging.debug("We're printing stuff.")
```

The `--verbosity` option print by default all messages at the `WARNING` level and above:

```{click:run}
from textwrap import dedent
result = invoke(my_cli)
assert result.exit_code == 0
assert result.stderr == dedent("""\
    \x1b[31m\x1b[1mcritical\x1b[0m: Complete meltdown!
    \x1b[31merror\x1b[0m: Does not compute.
    \x1b[33mwarning\x1b[0m: Mad scientist at work!
    """
)
```

But each level can be selected with the option:

```{click:run}
from textwrap import dedent
result = invoke(my_cli, args=["--verbosity", "CRITICAL"])
assert result.exit_code == 0
assert result.stderr == "\x1b[31m\x1b[1mcritical\x1b[0m: Complete meltdown!\n"
```

```{click:run}
from textwrap import dedent
result = invoke(my_cli, args=["--verbosity", "ERROR"])
assert result.exit_code == 0
assert result.stderr == dedent("""\
    \x1b[31m\x1b[1mcritical\x1b[0m: Complete meltdown!
    \x1b[31merror\x1b[0m: Does not compute.
    """
)
```

```{click:run}
from textwrap import dedent
result = invoke(my_cli, args=["--verbosity", "WARNING"])
assert result.exit_code == 0
assert result.stderr == dedent("""\
    \x1b[31m\x1b[1mcritical\x1b[0m: Complete meltdown!
    \x1b[31merror\x1b[0m: Does not compute.
    \x1b[33mwarning\x1b[0m: Mad scientist at work!
    """
)
```

```{click:run}
from textwrap import dedent
result = invoke(my_cli, args=["--verbosity", "INFO"])
assert result.exit_code == 0
assert result.stderr == dedent("""\
    \x1b[31m\x1b[1mcritical\x1b[0m: Complete meltdown!
    \x1b[31merror\x1b[0m: Does not compute.
    \x1b[33mwarning\x1b[0m: Mad scientist at work!
    info: This is a message.
    """
)
```

```{click:run}
from textwrap import dedent
result = invoke(my_cli, args=["--verbosity", "DEBUG"])
assert result.exit_code == 0
assert result.stderr == dedent("""\
    \x1b[34mdebug\x1b[0m: Set <Logger click_extra (DEBUG)> to DEBUG.
    \x1b[34mdebug\x1b[0m: Set <RootLogger root (DEBUG)> to DEBUG.
    \x1b[31m\x1b[1mcritical\x1b[0m: Complete meltdown!
    \x1b[31merror\x1b[0m: Does not compute.
    \x1b[33mwarning\x1b[0m: Mad scientist at work!
    info: This is a message.
    \x1b[34mdebug\x1b[0m: We're printing stuff.
    \x1b[34mdebug\x1b[0m: Reset <RootLogger root (DEBUG)> to WARNING.
    \x1b[34mdebug\x1b[0m: Reset <Logger click_extra (DEBUG)> to WARNING.
    """
)
```

````{caution}
`root` is the default logger associated with `--verbosity`. Which means that, if not configured, **all loggers will be printed at the verbosity level set by the option**:

```{click:source}
:emphasize-lines: 1, 9, 14
import logging
import click
import click_extra

@click.command
@click_extra.verbosity_option
def multiple_loggers_cli():
    # Use the default root logger.
    root_logger = logging.getLogger()
    root_logger.warning("Root warning message")
    root_logger.info("Root info message")

    # Create a custom logger and use it.
    my_logger = logging.getLogger("my_logger")
    my_logger.warning("My warning message")
    my_logger.info("My info message")
```

In that case, a normal invocation will only print the default `WARNING` messages:

```{click:run}
from textwrap import dedent
result = invoke(multiple_loggers_cli)
assert result.stderr == dedent("""\
    \x1b[33mwarning\x1b[0m: Root warning message
    \x1b[33mwarning\x1b[0m: My warning message
    """
)
```

And calling `--verbosity INFO` will print both `root` and `my_logger` messages of that level:

```{click:run}
from textwrap import dedent
result = invoke(multiple_loggers_cli, args=["--verbosity", "INFO"])
assert result.stderr == dedent("""\
    \x1b[33mwarning\x1b[0m: Root warning message
    info: Root info message
    \x1b[33mwarning\x1b[0m: My warning message
    info: My info message
    """
)
```

To prevent this behavior, you can associate the `--verbosity` option with your own custom logger. This is explained in the next section.
````

### Custom logger

The preferred way to customize log messages is to create your own logger and attach it to the `--verbosity` option.

{py:func}`~click_extra.logging.new_logger` does that. Here is how to change the format of the log messages:

```{click:source}
:emphasize-lines: 5-8, 11, 18
import logging
from click import command
from click_extra import new_logger, verbosity_option

new_logger(
    name="app_logger",
    format="{levelname} | {name} | {message}"
)

@command
@verbosity_option(default_logger="app_logger")
def custom_logger_cli():
    # Default root logger.
    logging.warning("Root logger warning")
    logging.info("Root logger info")

    # Use our custom logger.
    my_logger = logging.getLogger("app_logger")
    my_logger.warning("Custom warning")
    my_logger.info("Custom info")
```

That way the `root` logger keeps its default format, while the custom logger uses the new one:

```{click:run}
from textwrap import dedent
result = invoke(custom_logger_cli)
assert result.exit_code == 0
assert dedent("""\
    \x1b[33mwarning\x1b[0m: Root logger warning
    \x1b[33mwarning\x1b[0m | app_logger | Custom warning
    """
) in result.output
```

And changing the verbosity level will only affect the custom logger:

```{click:run}
from textwrap import dedent
result = invoke(custom_logger_cli, args=["--verbosity", "INFO"])
assert result.exit_code == 0
assert dedent("""\
    \x1b[33mwarning\x1b[0m: Root logger warning
    \x1b[33mwarning\x1b[0m | app_logger | Custom warning
    info | app_logger | Custom info
    """
) in result.output
```

Now if we don't explicitly pass the custom logger to the `--verbosity` option, the default `root` logger will be tied to it instead:

```{click:source}
:emphasize-lines: 11
import logging
from click import command
from click_extra import new_logger, verbosity_option

new_logger(
    name="app_logger",
    format="{levelname} | {name} | {message}"
)

@command
@verbosity_option
def root_verbosity_cli():
    # Default root logger.
    logging.warning("Root logger warning")
    logging.info("Root logger info")

    # Use our custom logger.
    my_logger = logging.getLogger("app_logger")
    my_logger.warning("Custom warning")
    my_logger.info("Custom info")
```

In that case the default behavior doesn't change and messages are rendered in their own logger's format, at the default `WARNING` level:

```{click:run}
from textwrap import dedent
result = invoke(root_verbosity_cli)
assert result.exit_code == 0
assert dedent("""\
    \x1b[33mwarning\x1b[0m: Root logger warning
    \x1b[33mwarning\x1b[0m | app_logger | Custom warning
    """
) in result.output
```

Changing the verbosity level now reaches both loggers. `app_logger` has no level of its own, so like any logger it works at the level of `root`:

```{click:run}
from textwrap import dedent
result = invoke(root_verbosity_cli, args=["--verbosity", "INFO"])
assert result.exit_code == 0
assert dedent("""\
    \x1b[33mwarning\x1b[0m: Root logger warning
    info: Root logger info
    \x1b[33mwarning\x1b[0m | app_logger | Custom warning
    info | app_logger | Custom info
    """
) in result.output
```

````{important}
By design, [new loggers are always created as sub-loggers](https://github.com/python/cpython/blob/3.14/Doc/library/logging.rst?plain=1#L112-L113) of `root`. And as such, their messages are propagated back to it.

But {py:func}`~click_extra.logging.new_logger` always creates new loggers by setting their `propagate` attribute to `False`. This means that messages of new loggers won't be propagated to their parents.

This is the reason why, in the examples above, a message of `app_logger` prints once, in its own format.

To see that property at work, set the `propagate` attribute to `True`:

```{click:source}
:emphasize-lines: 7
import logging
from click import command
from click_extra import new_logger, verbosity_option

new_logger(
    name="app_logger",
    propagate=True,
    format="{levelname} | {name} | {message}"
)

@command
@verbosity_option
def logger_propagation_cli():
    # Default root logger.
    logging.warning("Root logger warning")
    logging.info("Root logger info")

    # Use our custom logger.
    my_logger = logging.getLogger("app_logger")
    my_logger.warning("Custom warning")
    my_logger.info("Custom info")
```

```{click:run}
from textwrap import dedent
result = invoke(logger_propagation_cli)
assert dedent("""\
    \x1b[33mwarning\x1b[0m: Root logger warning
    \x1b[33mwarning\x1b[0m | app_logger | Custom warning
    \x1b[33mwarning\x1b[0m: Custom warning
    """
) in result.output
```

Here you can immediately spot the issue with propagation: `app_logger`'s **messages are displayed twice**. Once in their custom format, and once in the format of the `root` logger.

```{seealso}
The reason for that hierarchycal design is to allow for [dot-separated logger names](https://docs.python.org/3/library/logging.html#logger-objects), like `foo.bar.baz`. Which allows for even more [granular control of loggers by filtering](https://docs.python.org/3/library/logging.html#filter-objects).
```
````

````{tip}
You can creatively configure loggers to produce any kind of messages, like this JSON-like format:

```{click:source}
:emphasize-lines: 7
import logging
from click import command
from click_extra import new_logger, verbosity_option

new_logger(
    name="json_logger",
    format='{{"time": "{asctime}", "name": "{name}", "level": "{levelname}", "msg": "{message}"}}',
)

@command
@verbosity_option(default_logger="json_logger")
def json_logs_cli():
    my_logger = logging.getLogger("json_logger")
    my_logger.info("This is an info message.")
```

```{click:run}
from textwrap import dedent
result = invoke(json_logs_cli, args=["--verbosity", "INFO"])
assert result.output.endswith(
    '", "name": "json_logger", "level": "info", "msg": "This is an info message."}\n'
)
```
````

````{hint}
Because loggers are registered in a global registry, you can set them up in one place and use them in another. That is the idiomatic approach, which consist in [always referring to them by name](https://docs.python.org/3/library/logging.html#logging.getLogger), as in all examples above.

But for convenience, you can pass the logger object directly to the option:

```{click:source}
:emphasize-lines: 5, 8
import logging
from click import command
from click_extra import new_logger, verbosity_option

my_logger = new_logger(name="app_logger")

@command
@verbosity_option(default_logger=my_logger)
def logger_object_cli():
    # Default root logger.
    logging.warning("Root warning message")
    logging.info("Root info message")

    # My custom logger.
    my_logger.warning("My warning message")
    my_logger.info("My info message")
```

```{click:run}
from textwrap import dedent
result = invoke(logger_object_cli, args=["--verbosity", "INFO"])
assert dedent("""\
    \x1b[33mwarning\x1b[0m: Root warning message
    \x1b[33mwarning\x1b[0m: My warning message
    info: My info message
    """
) in result.output
```
````

### Global configuration

If you want to change the global configuration of all loggers, you can rely on `new_logger`. Because the latter defaults to the `root` logger, any default logger propagating their messages to it will be affected:

```{warning}
{py:func}`~click_extra.logging.new_logger` removes and closes every handler of the logger it sets up, the ones Click Extra did not attach included. Left without a name, it sets up the `root` logger, which the whole process shares.

In a module another program imports, call it from the entry point instead of at import time. With `force=False` the handlers stay, and nothing is set up on a logger that already has one.
```

```{click:source}
:emphasize-lines: 5, 8
import logging
from click import command
from click_extra import new_logger, verbosity_option

root_logger = new_logger(format="{levelname} | {name} | {message}")

@command
@verbosity_option(default_logger=root_logger)
def root_format_cli():
    # Default root logger.
    logging.warning("Root logger warning")
    logging.info("Root logger info")

    # Use our custom logger.
    my_logger = logging.getLogger("my_logger")
    my_logger.warning("Custom warning")
    my_logger.info("Custom info")
```

```{click:run}
from textwrap import dedent
result = invoke(root_format_cli)
assert result.exit_code == 0
assert dedent("""\
    \x1b[33mwarning\x1b[0m | root | Root logger warning
    \x1b[33mwarning\x1b[0m | my_logger | Custom warning
    """
) in result.output
```

```{click:run}
from textwrap import dedent
result = invoke(root_format_cli, args=["--verbosity", "INFO"])
assert result.exit_code == 0
assert dedent("""\
    \x1b[33mwarning\x1b[0m | root | Root logger warning
    info | root | Root logger info
    \x1b[33mwarning\x1b[0m | my_logger | Custom warning
    """
) in result.output

# The root logger keeps the handler new_logger() gave it. Take it off, so the
# examples below print in the default format again.
for handler in root_logger.handlers[:]:
    root_logger.removeHandler(handler)
```

### Handlers of your application

A CLI is not always alone on the `root` logger. An application that embeds the command has its own handlers there, and so does a test runner that captures log records.

Click Extra never removes one of these handlers. Nothing happens to the `root` logger when a command is defined. When the command runs, its options add the handler of Click Extra beside the others, and take it off when the run ends:

```{click:source}
:emphasize-lines: 6-12
import logging
from click_extra import command

notebook = []

class Notebook(logging.Handler):
    """The handler of an application: it keeps every message."""

    def emit(self, record):
        notebook.append(record.getMessage())

logging.getLogger().addHandler(Notebook())

@command
def forecast():
    logging.warning("Frost tonight.")
```

```{click:run}
import logging
from click_extra.logging import StreamHandler

result = invoke(forecast)
assert result.exit_code == 0
assert result.stderr == "\x1b[33mwarning\x1b[0m: Frost tonight.\n"

# The handler of the application is still attached, and received the record.
root = logging.getLogger()
handler_types = [type(handler) for handler in root.handlers]
assert Notebook in handler_types
assert notebook == ["Frost tonight."]

# The handler of Click Extra left with the run.
assert StreamHandler not in handler_types

# Leave the root logger of the build as this example found it.
for handler in root.handlers[:]:
    if isinstance(handler, Notebook):
        root.removeHandler(handler)
```

The handler of the application receives each record too. If it also prints to the console, a record shows twice during a run. To keep the handler of Click Extra off the `root` logger, set that logger up yourself with `new_logger(handlers=[...])`: a command adds nothing to a logger that `new_logger()` or `basicConfig()` set up.

Levels follow the same rule. The verbosity options give each logger the level it had before the run back when the run ends, so an application that set the `root` logger to `INFO` finds it at `INFO` again.

```{note}
Any option of Click Extra brings that handler, not only the verbosity ones: a plain Click command with a standalone `@config_option` prints its configuration errors the same way.
```

### Verbose base level

When both `--verbosity` and `-v`/`--verbose` are present on the same command, `-v` increments from the default level of `--verbosity`. If you change that default, the base level of `-v` shifts accordingly:

```{click:source}
import logging
import click
from click_extra import LogLevel, verbose_option, verbosity_option

@click.command
@verbosity_option(default=LogLevel.ERROR)
@verbose_option
def shifted_cli():
    logging.critical("critical message")
    logging.error("error message")
    logging.warning("warning message")
    logging.info("info message")
```

Without `-v`, only `CRITICAL` and `ERROR` messages are shown:

```{click:run}
result = invoke(shifted_cli)
assert result.exit_code == 0
assert "critical message" in result.output
assert "error message" in result.output
assert "warning message" not in result.output
```

With `-v`, the level increases by one step from `ERROR` to `WARNING`:

```{click:run}
result = invoke(shifted_cli, args=["-v"])
assert result.exit_code == 0
assert "critical message" in result.output
assert "error message" in result.output
assert "warning message" in result.output
assert "info message" not in result.output
```

The help message reflects the custom base level:

```{click:run}
result = invoke(shifted_cli, args=["--help"])
assert result.exit_code == 0
assert "Increase the default ERROR verbosity" in result.stdout
```

```{caution}
You can attach several `@verbose_option` decorators to the same command, each targeting a different logger via `default_logger`. Individual options work in isolation, but combining them on the same invocation (like `-d -H`) does not work as expected: an internal reconciliation mechanism shares a single verbosity level across all options, so the second option may be silently skipped if its target level is equal to or less verbose than the first's.

Until this limitation is resolved, prefer a single `@verbosity_option` with a shared logger if you need to control multiple loggers from the CLI.
```

### Get verbosity level

You can get the name of the current verbosity level from the context or the logger itself:

```{click:source}
:emphasize-lines: 9, 11
import logging
from click import command, echo, pass_context
from click_extra import verbosity_option

@command
@verbosity_option
@pass_context
def vanilla_command(ctx):
    level_from_context = ctx.meta["click_extra.verbosity_level"]

    level_from_logger = logging._levelToName[logging.getLogger().getEffectiveLevel()]

    echo(f"Level from context: {level_from_context!r}")
    echo(f"Level from logger: {level_from_logger!r}")
```

```{click:run}
from textwrap import dedent
result = invoke(vanilla_command, args=["--verbosity", "INFO"])
assert result.exit_code == 0
assert dedent("""\
    Level from context: <LogLevel.INFO: 20>
    Level from logger: 'INFO'
    """
) in result.output
```

## Internal `click_extra` logger

Click Extra has its own logger, named `click_extra`, which is used to print debug messages to inspect its own internal behavior.
