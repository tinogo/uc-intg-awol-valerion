# Code Style

- Code line length: 120
- Use double quotes as default (don't mix and match for simple quoting).

## Tooling

The repository uses `ruff` to lint and format the code. `ruff` gets installed automatically via:

```shell
uv sync --locked
```

### Verify

The following tests are run as GitHub Action for each push on the main branch and for pull requests.
They can also be run anytime on a local developer machine:

```shell
uv run ruff check
```

### Format Code
```shell
uv run ruff format
```
