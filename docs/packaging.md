# {octicon}`package-dependents` Downstream packaging

This page is for distribution packagers building `click-extra` from source, either a PyPI sdist or a Git tag. To install it on your own system, use `uv pip install click-extra` or your distribution's package.

## Dependencies

This is a graph of the Python package's dependencies. Boxes hold the dependencies it declares directly, drawn as hexagons: one box for the primary set, and one for each [extra](install.md#extra-dependencies). Transitive dependencies render outside the boxes, as ovals:

```mermaid assets/dependencies.mmd
:align: center
```

## Building

The wheel is built with [`uv_build`](https://docs.astral.sh/uv/), declared as the `[build-system]` backend. Distributions that do not yet package `uv-build` can fall back to `setuptools`. The `[tool.setuptools]` table is a compatibility shim for that case: it declares `click_extra`'s `py.typed` marker as `package-data` so a `setuptools.build_meta` build ships it, which `setuptools` otherwise drops when it installs only `*.py`. `uv_build` ignores the table entirely.

## Test suite

Since `click-extra` `8.6.1`, the PyPI sdist ships `tests/`, `docs/` and the `.github/` files the tests read, so the suite runs straight from the sdist. Earlier releases shipped no tests; those builds must start from [a Git tag tarball](https://github.com/kdeldycke/click-extra/tags) instead.

The suite is friendly to a hermetic build sandbox:

- **Network tests are marked.** Exclude them with `-m "not network"`: the build sandbox has no outbound network.
- **The local HTTP server binds an address, not a name.** The configuration tests serving a config file over HTTP run against `pytest-httpserver`, whose `httpserver_listen_address` fixture `tests/conftest.py` pins to `127.0.0.1`. Its `localhost` default would need a resolver, which a sandbox is entitled to deny: on macOS the Nix one does, and every such test then errored with `socket.gaierror`. Whether your sandbox also gates the loopback socket itself is a separate question, and may still call for an exemption.
- **Configuration-discovery tests are `HOME`-independent.** The `runner` fixture pins `HOME` (and its platform equivalents) to an isolated directory, so the handful of tests asserting on the config-search debug output stay deterministic even where `HOME=/homeless-shelter` (Guix, Nixpkgs).
- **The MkDocs tests self-skip when their extras are missing.** `tests/mkdocs/` needs the MkDocs documentation extras (`mkdocs`, `mkdocs-click`, `pymdown-extensions`); `tests/mkdocs/conftest.py` skips the whole tree through `collect_ignore_glob` when any of them is absent, so no `--ignore=tests/mkdocs` is needed.
- **The Sphinx tests self-skip too**, when `sphinx` or `myst-parser` is absent, the few outside `tests/sphinx/` included.
- **The tests that run `git` self-skip where no `git` command runs.** These are the tests that request the `git_repository` fixture of `click_extra.pytest`, the tests of the `run_git` helper, and `tests/sphinx/test_sphinx_matrix.py`. That module walks the tags of throwaway repositories it builds with `git init`. Adding `git` to the build inputs runs them; leaving it out costs only those.

So a hermetic builder needs one flag, to leave the network tests out:

```{code-block} shell-session
$ pytest -m "not network"
```

Run it against the package you just built, not the one the system already carries. `[tool.pytest] addopts` sets `--import-mode=importlib`, and the `pytest` console script puts no working directory on `sys.path`, so a bare `pytest` in the source tree imports `click_extra` from the system `site-packages`: the tests then check the installed version, or fail to collect when the two disagree. Install the wheel into a virtual environment and call that environment's interpreter:

```{code-block} shell-session
$ python -m venv --system-site-packages test-env
$ test-env/bin/python -m installer dist/*.whl
$ test-env/bin/python -m pytest -m "not network"
```

Several test modules import optional libraries at collection time (`hjson`, `jsonschema`, `pygments` and others) to exercise the matching features. Install them to run the full suite, as the [project's own CI](https://github.com/kdeldycke/click-extra/actions) does.

## Test helpers for downstream projects

`click_extra.pytest` (installed with the `[pytest]` extra) provides fixtures reused by projects built on click-extra, notably the `runner`/`invoke` fixtures that pin `HOME`, and `assert_output_regex`. Platform-skip decorators such as `@skip_hermetic_build` come from [`extra-platforms`](https://kdeldycke.github.io/extra-platforms/pytest.html).
