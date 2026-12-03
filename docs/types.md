# {octicon}`multi-select` Types

A collection of custom Click parameter types for common use-cases.

## `Duration`

Click has no type for time quantities: `--max-age 7 days`, `--cooldown P7D` and `--timeout 30s` all land on the CLI author as strings to parse by hand. `Duration` turns them into a [`datetime.timedelta`](https://docs.python.org/3/library/datetime.html#timedelta-objects), accepting three input shapes:

- Friendly durations: `7 days`, `1 week`, `12h`, `30m`, `45s`, or a bare number of days like `7`.
- ISO 8601 durations: `P7D`, `PT12H`, `P1WT6H`.
- RFC 3339 timestamps: `2024-05-01T00:00:00Z`, converted at parse time to their age (`now - timestamp`).

```{click:source}
from click import command, echo, option
from click_extra import Duration

@command
@option(
    "--max-age",
    type=Duration(),
    help="Ignore entries newer than this.",
)
def prune_cli(max_age):
    echo(f"Cutoff: {max_age!r}")
```

All three shapes resolve to the same `timedelta` value:

```{click:run}
result = invoke(prune_cli, args=["--max-age", "7 days"])
assert result.exit_code == 0
assert result.output == "Cutoff: datetime.timedelta(days=7)\n"
```

```{click:run}
result = invoke(prune_cli, args=["--max-age", "P7D"])
assert result.exit_code == 0
assert result.output == "Cutoff: datetime.timedelta(days=7)\n"
```

Some inputs parse to `None` instead of a `timedelta`: a zero duration, an empty string, and a timestamp in the future. Cutoff options (cooldowns, timeouts, retention windows, cache TTLs) read `None` as "no cutoff", so a `0` on the command line disables the gate and overrides a value set in a configuration file:

```{click:run}
result = invoke(prune_cli, args=["--max-age", "0"])
assert result.exit_code == 0
assert result.output == "Cutoff: None\n"
```

Unparsable input fails at parse time with a `BadParameter`:

```{click:run}
result = invoke(prune_cli, args=["--max-age", "2 fortnights"])
assert result.exit_code == 2
assert "'2 fortnights' is not a valid duration" in result.stderr
```

Durations resolve to a fixed number of seconds, assuming a day is 24 hours: the local time zone, DST transitions, and calendar boundaries are ignored. Calendar units are rejected for the same reason, as their length is ambiguous (months span 28-31 days, years 365-366):

```{click:run}
result = invoke(prune_cli, args=["--max-age", "3 months"])
assert result.exit_code == 2
assert "calendar units (months, years) are rejected" in result.stderr
```

## `EnumChoice`

`click.Choice` is supporting `Enum`s, but naively: the [`Enum.name` property](https://docs.python.org/3/library/enum.html#enum.Enum.name) of each members is used for choices. It [was designed that way to simplify the implementation](https://github.com/pallets/click/issues/2911#issuecomment-2891534372), because it is the part of `Enum` that is guaranteed to be unique strings.

But this is not always what we want, especially when the `Enum`'s names are not user-friendly: they may contain underscores, uppercase letters, etc. This custom `EnumChoice` type solve this issue by allowing you to select which part of the `Enum` members to use as choice strings.

### Limits of `click.Choice`

A simple example demonstrates the limitations of `click.Choice`. Starting with this `Format` definition:

```{code-block} python
from enum import Enum

class Format(Enum):
    TEXT = "text"
    HTML = "html"
    OTHER_FORMAT = "other-format"
```

This `Format` gets standard names for each member:

```{code-block} pycon
>>> Format.TEXT.name
'TEXT'

>>> Format.HTML.name
'HTML'

>>> Format.OTHER_FORMAT.name
'OTHER_FORMAT'
```

But we made its values more user-friendly:

```{code-block} pycon
>>> Format.TEXT.value
'text'

>>> Format.HTML.value
'html'

>>> Format.OTHER_FORMAT.value
'other-format'
```

Now let's combine this `Enum` with `click.Choice` into a simple CLI:

```{click:source}
:emphasize-lines: 15,17
from enum import Enum

from click import command, option, echo, Choice


class Format(Enum):
    TEXT = "text"
    HTML = "html"
    OTHER_FORMAT = "other-format"


@command
@option(
    "--format",
    type=Choice(Format),
    show_choices=True,
    default=Format.HTML,
    show_default=True,
    help="Select format.",
)
def cli(format):
    echo(f"Selected format: {format!r}")
```

All Enum’s members are properly registered and recognized when using their `name`:

```{click:run}
result = invoke(cli, args=["--format", "TEXT"])
assert result.exit_code == 0
assert result.output == "Selected format: <Format.TEXT: 'text'>\n"
```

```{click:run}
result = invoke(cli, args=["--format", "HTML"])
assert result.exit_code == 0
assert result.output == "Selected format: <Format.HTML: 'html'>\n"
```

```{click:run}
result = invoke(cli, args=["--format", "OTHER_FORMAT"])
assert result.exit_code == 0
assert result.output == "Selected format: <Format.OTHER_FORMAT: 'other-format'>\n"
```

However, using the `value` fails:

```{click:run}
:emphasize-result-lines: 5
result = invoke(cli, args=["--format", "text"])
assert result.exit_code == 2
assert "'text' is not one of 'TEXT', 'HTML', 'OTHER_FORMAT'." in result.stderr
```

```{click:run}
:emphasize-result-lines: 5
result = invoke(cli, args=["--format", "html"])
assert result.exit_code == 2
assert "'html' is not one of 'TEXT', 'HTML', 'OTHER_FORMAT'." in result.stderr
```

```{click:run}
:emphasize-result-lines: 5
result = invoke(cli, args=["--format", "other-format"])
assert result.exit_code == 2
assert "'other-format' is not one of 'TEXT', 'HTML', 'OTHER_FORMAT'." in result.stderr
```

This preference for `Enum.name` is also reflected in the help message, both for choices and default value:

```{click:run}
:emphasize-result-lines: 5-6
result = invoke(cli, args=["--help"])
assert result.exit_code == 0
assert "--format [TEXT|HTML|OTHER_FORMAT]" in result.stdout
assert "[default: HTML]" in result.stdout
```

To change this behavior, we need `EnumChoice`.

### Usage

Use `click_extra.EnumChoice` instead of `click.Choice`, and override the `__str__` method of the `Enum`:

```{click:source}
:emphasize-lines: 4,12-13,19
from enum import Enum

from click import command, option, echo
from click_extra import EnumChoice


class Format(Enum):
    TEXT = "text"
    HTML = "html"
    OTHER_FORMAT = "other-format"

    def __str__(self):
        return self.value


@command
@option(
    "--format",
    type=EnumChoice(Format),
    show_choices=True,
    help="Select format.",
)
def cli(format):
    echo(f"Selected format: {format!r}")
```

This renders into much better help messages:

```{click:run}
:emphasize-result-lines: 5
result = invoke(cli, args=["--help"])
assert result.exit_code == 0
assert "--format [text|html|other-format]" in result.stdout
```

User inputs are now matched against the `str()` representation:

```{click:run}
result = invoke(cli, args=["--format", "other-format"])
assert result.exit_code == 0
assert result.output == "Selected format: <Format.OTHER_FORMAT: 'other-format'>\n"
```

And not the `Enum.name`:

```{click:run}
:emphasize-result-lines: 5
result = invoke(cli, args=["--format", "OTHER_FORMAT"])
assert result.exit_code == 2
assert "'OTHER_FORMAT' is not one of 'text', 'html', 'other-format'." in result.stderr
```

By customizing the `__str__` method of the `Enum`, you have full control over how choices are displayed and matched.

### Case-sensitivity

`EnumChoice` is case-insensitive by default, unlike `click.Choice`, so random casing are recognized:

```{click:run}
result = invoke(cli, args=["--format", "oThER-forMAt"])
assert result.exit_code == 0
```

If you want to restore case-sensitive matching, you can enable it by setting the `case_sensitive` parameter to `True`:

```{click:source}
:emphasize-lines: 19
from enum import Enum

from click import command, option, echo
from click_extra import EnumChoice


class Format(Enum):
    TEXT = "text"
    HTML = "html"
    OTHER_FORMAT = "other-format"

    def __str__(self):
        return self.value


@command
@option(
    "--format",
    type=EnumChoice(Format, case_sensitive=True),
    show_choices=True,
    help="Select format.",
)
def cli(format):
    echo(f"Selected format: {format!r}")
```

```{click:run}
:emphasize-result-lines: 5
result = invoke(cli, args=["--format", "oThER-forMAt"])
assert result.exit_code == 2
assert "'oThER-forMAt' is not one of 'text', 'html', 'other-format'." in result.stderr
```

### Choice source

`EnumChoice` use the `str()` representation of each member by default. But you can configure it to select which part of the members to use as choice strings.

That's done by setting the `choice_source` parameter to one of:

- `ChoiceSource.KEY` or `ChoiceSource.NAME` to use the key (the [`Enum.name` property](https://docs.python.org/3/library/enum.html#enum.Enum.name)),
- `ChoiceSource.VALUE` to use the [`Enum.value`](https://docs.python.org/3/library/enum.html#enum.Enum.value), or
- `ChoiceSource.STR` to use the [`str()` string representation](https://docs.python.org/3/library/enum.html#enum.Enum.__str__) (which is the default behavior).

Here is an example using `ChoiceSource.KEY`, which is equivalent to `click.Choice` behavior:

```{click:source}
:emphasize-lines: 4,19
from enum import Enum

from click import command, option, echo
from click_extra import EnumChoice, ChoiceSource


class Format(Enum):
    TEXT = "text"
    HTML = "html"
    OTHER_FORMAT = "other-format"

    def __str__(self):
        return self.value


@command
@option(
    "--format",
    type=EnumChoice(Format, choice_source=ChoiceSource.KEY),
    show_choices=True,
    help="Select format.",
)
def cli(format):
    echo(f"Selected format: {format!r}")
```

So even though we still override the `__str__` method, user inputs are now matched against the `name`:

```{click:run}
result = invoke(cli, args=["--format", "OTHER_FORMAT"])
assert result.exit_code == 0
assert result.output == "Selected format: <Format.OTHER_FORMAT: 'other-format'>\n"
```

And not the `str()` representation:

```{click:run}
:emphasize-result-lines: 5
result = invoke(cli, args=["--format", "other-format"])
assert result.exit_code == 2
assert "'other-format' is not one of 'text', 'html', 'other_format'." in result.stderr
```

Still, as you can see above, the choice strings are [lower-cased, as per `EnumChoice` default](#case-sensitivity). And this is also reflected in the help message:

```{click:run}
:emphasize-result-lines: 5
result = invoke(cli, args=["--help"])
assert result.exit_code == 0
assert "--format [text|html|other_format]" in result.stdout
```

````{tip}
If you don't want to import `ChoiceSource`, you can also pass the string values `"key"`, `"name"`, `"value"`, or `"str"` to the `choice_source` parameter:

```{code-block} pycon
:emphasize-lines: 1
>>> choice_type = EnumChoice(Format, choice_source="key")

>>> choice_type
EnumChoice('TEXT', 'HTML', 'OTHER_FORMAT')
```
````

### Custom choice source

In addition to the [built-in choice sources](#choice-source) detailed above, you can also provide a custom callable to the `choice_source` parameter. This callable should accept an `Enum` member and return the corresponding string to use as choice.

This is practical when you want to use a specific attribute or method of the `Enum` members as choice strings. Here's an example:

```{click:source}
:emphasize-lines: 12-13,19
from enum import Enum

from click import command, option, echo
from click_extra import EnumChoice


class Format(Enum):
    TEXT = "text"
    HTML = "html"
    OTHER_FORMAT = "other-format"

    def display_name(self):
        return f"custom-{self.value}"


@command
@option(
    "--format",
    type=EnumChoice(Format, choice_source=getattr(Format, "display_name")),
    show_choices=True,
    help="Select format.",
)
def cli(format):
    echo(f"Selected format: {format!r}")
```

```{click:run}
:emphasize-result-lines: 5
result = invoke(cli, args=["--help"])
assert result.exit_code == 0
assert "--format [custom-text|custom-html|custom-other-format]" in result.stdout
```

### Choice transform

Every choice source above reads its string off the `Enum` member. When the spelling you are after is a reshaping of that string rather than a different source, pass a callable to the `transform` parameter. It runs on the string the source produced, and composes with all of them:

```{click:source}
:emphasize-lines: 15-17
from enum import Enum

from click import command, option, echo
from click_extra import EnumChoice


class Format(Enum):
    PLAIN_TEXT = "plain_text"
    RICH_HTML = "rich_html"


@command
@option(
    "--format",
    type=EnumChoice(
        Format, choice_source="name", transform=lambda c: c.lower().replace("_", "-")
    ),
    show_choices=True,
    help="Select format.",
)
def cli(format):
    echo(f"Selected format: {format!r}")
```

```{click:run}
:emphasize-result-lines: 5
result = invoke(cli, args=["--help"])
assert result.exit_code == 0
assert "--format [plain-text|rich-html]" in result.stdout
```

Members keep round-tripping through the transformed spelling, so defaults declared as `Enum` members still resolve:

```{click:run}
result = invoke(cli, args=["--format", "rich-html"])
assert result.exit_code == 0
assert result.output == "Selected format: <Format.RICH_HTML: 'rich_html'>\n"
```

A transform that maps two members onto the same string raises a `ValueError` at declaration time, rather than silently dropping one of them from the help screen.

### Default value

Another limit of `click.Choice` is how the default value is displayed in help messages. Click is [hard-coded to use the `Enum.name` in help messages](https://github.com/pallets/click/pull/3004) for the default value.

To fix this limitation, you have to use `EnumChoice` with `@click_extra.option` or `@click_extra.argument` decorators, which override Click's default help formatter to properly display the default value according to the choice strings.

For example, using `@click_extra.option`:

```{click:source}
:emphasize-lines: 17,19,21-22
from enum import Enum

import click
import click_extra


class Format(Enum):
    TEXT = "text"
    HTML = "html"
    OTHER_FORMAT = "other-format"

    def __str__(self):
        return self.value


@click.command
@click_extra.option(
    "--format",
    type=click_extra.EnumChoice(Format),
    show_choices=True,
    default=Format.HTML,
    show_default=True,
    help="Select format.",
)
def cli(format):
    click.echo(f"Selected format: {format!r}")
```

This renders into much better help messages, where the default value is displayed using the choice strings:

```{click:run}
:emphasize-result-lines: 6
result = invoke(cli, args=["--help"])
assert result.exit_code == 0
assert "--format [text|html|other-format]" in result.stdout
assert "[default: html]" in result.stdout
```

````{warning}
Without Click Extra's `@option` or `@argument`, Click's default help formatter is used, which always displays the default value using the `Enum.name`, even when using `EnumChoice`:

```{click:source}
:emphasize-lines: 17,19
from enum import Enum

import click
import click_extra


class Format(Enum):
    TEXT = "text"
    HTML = "html"
    OTHER_FORMAT = "other-format"

    def __str__(self):
        return self.value


@click.command
@click.option(
    "--format",
    type=click_extra.EnumChoice(Format),
    show_choices=True,
    default=Format.HTML,
    show_default=True,
    help="Select format.",
)
def cli(format):
    click.echo(f"Selected format: {format!r}")
```

See the unmatched default value in the help message:

```{click:run}
:emphasize-result-lines: 6
result = invoke(cli, args=["--help"])
assert "--format [text|html|other-format]" in result.stdout
assert "[default: HTML]" in result.stdout
```

You can still work around this limitation by forcing the default value:

```{click:source}
:emphasize-lines: 21
from enum import Enum

import click
import click_extra


class Format(Enum):
    TEXT = "text"
    HTML = "html"
    OTHER_FORMAT = "other-format"

    def __str__(self):
        return self.value


@click.command
@click.option(
    "--format",
    type=click_extra.EnumChoice(Format),
    show_choices=True,
    default=str(Format.HTML),
    show_default=True,
    help="Select format.",
)
def cli(format):
    click.echo(f"Selected format: {format!r}")
```

```{click:run}
:emphasize-result-lines: 6
result = invoke(cli, args=["--help"])
assert "--format [text|html|other-format]" in result.stdout
assert "[default: html]" in result.stdout
```
````

### Aliases

`EnumChoice` also supports aliases on both names and values.

````{note}
The example below adds its aliases after the class is created, with
[`Enum._add_alias_()`](https://docs.python.org/3/library/enum.html#enum.Enum._add_alias_)
and `Enum._add_value_alias_()`. Both are Python 3.13+.

On older versions, declare the alias in the class body instead, by pointing it at the member it duplicates. That form works on every Python version click-extra supports:

```python
class State(Enum):
    IN_PROGRESS = "in_progress"
    ONGOING = IN_PROGRESS  # Alias for IN_PROGRESS
```
````

Here's an example using aliases:

```{click:source}
:emphasize-lines: 10,14-15,20,25,30
from enum import Enum

from click import command, option, echo
from click_extra import EnumChoice


class State(Enum):
    NEW = "new"
    IN_PROGRESS = "in_progress"
    ONGOING = "in_progress"  # Alias for IN_PROGRESS
    COMPLETED = "completed"

# Dynamiccally add names and values aliases.
State.NEW._add_alias_("fresh")  # Alias for NEW
State.COMPLETED._add_value_alias_("done")  # Alias for COMPLETED

@command
@option(
    "--state",
    type=EnumChoice(State, choice_source="name"),
    show_choices=True,
)
@option(
    "--state-name",
    type=EnumChoice(State, choice_source="name", show_aliases=True),
    show_choices=True,
)
@option(
    "--state-value",
    type=EnumChoice(State, choice_source="value", show_aliases=True),
    show_choices=True,
)
def cli(state, state_name, state_value):
    echo(f"Selected state:       {state!r}")
    echo(f"Selected state-name:  {state_name!r}")
    echo(f"Selected state-value: {state_value!r}")
```

You can now see the name aliases `ongoing` and `fresh` are now featured in the help message if `show_aliases=True`, as well as the value alias `done`:

```{click:run}
:emphasize-result-lines: 6-7
result = invoke(cli, args=["--help"])
assert result.exit_code == 0
assert "--state [new|in_progress|completed]" in result.stdout
assert "--state-name [new|in_progress|ongoing|completed|fresh]" in result.stdout
assert "--state-value [new|in_progress|completed|done]" in result.stdout
```

And both names and values aliases are properly recognized, and normalized to their corresponding canonocal `Enum` members:

```{click:run}
result = invoke(cli, args=["--state", "in_progress", "--state-name", "ongoing", "--state-value", "done"])
assert result.exit_code == 0
assert result.output == (
    "Selected state:       <State.IN_PROGRESS: 'in_progress'>\n"
    "Selected state-name:  <State.IN_PROGRESS: 'in_progress'>\n"
    "Selected state-value: <State.COMPLETED: 'completed'>\n"
)
```

#### Aliases and choice spelling

`show_aliases` is restricted to `ChoiceSource.KEY`, `ChoiceSource.NAME` and `ChoiceSource.VALUE`, and raises a `RuntimeError` on `ChoiceSource.STR` or a callable source. This is not an arbitrary limit: an alias *is* the very same object as the member it points to, so `str(member)` and any callable taking a member return the canonical string for both spellings. Aliases only exist as distinct keys of the name and value maps, which is what those three sources read.

The consequence is that `show_aliases` hands you raw Python identifiers, as `in_progress` above shows. Use [`transform`](#choice-transform) to spell them the way your CLI wants:

```{click:source}
:emphasize-lines: 8-9,18-19
from enum import Enum

from click import command, option, echo
from click_extra import EnumChoice


class Strategy(Enum):
    SELECT_OLDER = 1
    DISCARD_NEWEST = SELECT_OLDER  # Alias for SELECT_OLDER


@command
@option(
    "--strategy",
    type=EnumChoice(
        Strategy,
        choice_source="name",
        show_aliases=True,
        transform=lambda c: c.lower().replace("_", "-"),
    ),
    show_choices=True,
    help="Selection strategy.",
)
def cli(strategy):
    echo(f"Selected strategy: {strategy!r}")
```

```{click:run}
:emphasize-result-lines: 5
result = invoke(cli, args=["--help"])
assert result.exit_code == 0
assert "--strategy [select-older|discard-newest]" in result.stdout
```

```{click:run}
result = invoke(cli, args=["--strategy", "discard-newest"])
assert result.exit_code == 0
assert result.output == "Selected strategy: <Strategy.SELECT_OLDER: 1>\n"
```

## `MultiChoice`

`click.Choice` is the canonical Click type for "pick one of these values". For the pick-*many* case, the recommended Click idiom is `multiple=True` paired with `click.Choice`, requiring the flag to be repeated:

```{code-block} shell-session
$ my-cli --tag alpha --tag beta --tag gamma
```

`MultiChoice` ships the SQL `SELECT a, b, c`-style alternative: a single, comma-separated token validated against a fixed set of values. The rendered metavar is `[a,b,c]`, parallel to `click.Choice`'s `[a|b|c]`, and click-extra's help colorizer highlights each value individually in both shapes.

```{click:source}
from click import command, echo, option
from click_extra import MultiChoice

@command
@option(
    "--tags",
    type=MultiChoice(("alpha", "beta", "gamma")),
    default=(),
    help="Comma-separated tags to apply.",
)
def tag_cli(tags):
    echo(f"Selected tags: {tags!r}")
```

```{click:run}
result = invoke(tag_cli, args=["--tags", "alpha,gamma"])
assert result.exit_code == 0
assert result.output == "Selected tags: ('alpha', 'gamma')\n"
```

The metavar enumerates the accepted values inline, parallel to `click.Choice`:

```{click:run}
result = invoke(tag_cli, args=["--help"])
assert result.exit_code == 0
assert "[alpha,beta,gamma]" in result.stdout
```

Unknown values fail at parse time with a `BadParameter`:

```{click:run}
result = invoke(tag_cli, args=["--tags", "alpha,delta"])
assert result.exit_code == 2
assert "Unknown value(s): 'delta'" in result.stderr
assert "Accepted: alpha, beta, gamma" in result.stderr
```

Tokens match the choices regardless of case, as with `EnumChoice`, and surrounding whitespace is trimmed. The returned tuple holds the canonical, original-case values from `choices`. Pass `case_sensitive=True` to require an exact match:

```{click:run}
result = invoke(tag_cli, args=["--tags", "AlPhA, BETA"])
assert result.exit_code == 0
# Matching ignores case, and normalizes back to the canonical case from `choices`:
assert result.output == "Selected tags: ('alpha', 'beta')\n"
```

Skip the `choices` argument entirely to use `MultiChoice` as a pure comma-separated parser, with no validation. The consumer is then responsible for checking the values, and the metavar falls back to Click's default rendering.

### Upstream Click status

Click does not ship an equivalent type. The closest idiom is `click.Choice` plus `multiple=True`, and Pallets has historically pushed back on adding a separator-based variant. Two open/closed discussions on the topic:

- [pallets/click#2771](https://github.com/pallets/click/issues/2771) (open): proposes `nargs=-1` with a non-whitespace separator, the exact feature `MultiChoice` provides.
- [pallets/click#2537](https://github.com/pallets/click/issues/2537) (closed as not planned): earlier request for space-separated multi-values on a single flag.

The maintainers' position has been roughly: `multiple=True` already does the job, separator conventions vary across communities (`,` vs `:` vs `;`), and escaping breaks when a value contains the separator. `MultiChoice` opts into the convention anyway, because SQL-style `SELECT a, b, c` is the dominant mental model for the table-rendering use cases click-extra supports. `click_extra.table_options.ColumnsOption` is the headline consumer (see [the `--columns` documentation](parameters.md#columns-selection)).
