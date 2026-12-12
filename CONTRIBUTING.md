# Contributing to the palaia finance add-on

This repository holds palaia's finance add-on: a container image that
palaia's add-on supervisor runs and that gives the owner's AI market data,
an integrated portfolio with watchlists and read-only access to
their bank accounts and depots. The plan is in [docs/plan.md](docs/plan.md).
palaia itself, including the supervisor and the add-on index, lives in
[byte5ai/palaia](https://github.com/byte5ai/palaia); the browser add-on in
[byte5ai/palaia-browser](https://github.com/byte5ai/palaia-browser) shows the
layout an add-on repository follows.

## Development setup

Needs Java 21 (JDK for the bridge tests) and [uv](https://docs.astral.sh/uv/); it brings Python 3.13 if missing.

```bash
git clone https://github.com/byte5ai/palaia-finance.git
cd palaia-finance
script/setup                     # locked dependencies and the git hooks in .hooks/
script/test-bank-bridge          # checksummed jars, actual Java parsers/read-only proof
uv run pytest -q                 # tests, against invented fixture answers; no bank network
uv run ruff check . && uv run ruff format --check .
uv run script/check-catalog-entry
uv run script/check-catalog-entry palaia-main   # palaia's entry is the released one
```

The image builds and is smoke-tested in CI (`ci.yml`, required check
`ci-required`); locally `docker build -t palaia-finance:dev .` and
`smoke/smoke-test.sh palaia-finance:dev` do the same.

## Adding a market data service

One pull request per service: the adapter in `src/palaia_finance/adapters/`
(the steps `<tool>_params`, `<tool>_fetch`, `<tool>_transform` per tool), its
tests against made-up answers in the real API's documented shape (`tests/fixtures/`, see the README there; never recorded provider responses), its
terms check in `docs/providers/` (admission rules in section 3 of the plan),
and its settings in `catalog-entry.json`.

## Branches and pull requests

`main` is protected: every change goes through a pull request, the required
checks must pass, and the branch must be up to date with `main`. Nobody
pushes to `main` directly; the pre-push hook in `.hooks/` refuses it.

- Work on a branch with a conventional prefix (`feat/`, `fix/`, `chore/`,
  `docs/`) and conventional commit messages.
- One logical change per pull request.

## Versions and releases

`VERSION` follows SemVer (fix = patch, feature = minor;
a major only after the maintainers agreed) and is bumped together with
`CHANGELOG.md` in the same commit. A release is a tag `v<version>` on `main`,
set by a maintainer.

## Issues

Every issue has a **Type** (Bug, Feature or Task), open issues have exactly
one **Progress** value, optionally a **Priority** (Urgent, High, Medium,
Low) and any number of tags (labels).

- Bug: behaves differently than intended, regressions included.
  Feature: changes what the product can do. Task: everything else.
- Progress: Needs triage (from outside, not looked at yet), Accepted,
  Needs info (waits for the reporter), In progress, Needs maintainer (waits
  for a decision or approval), Blocked (external).
- Whoever sets Needs info, Needs maintainer or Blocked says in a comment
  what is missing.
- Blocked by another issue: set the "blocked by" dependency.
- An issue is declined by closing it as "Not planned" or "Duplicate", with a
  comment.
- Set field values through the API only with `POST …/issue-field-values`,
  never with `PUT`.

Details: engineering-standards, `skills/repo-setup/reference/issues.md`.

## Security

Report a vulnerability privately through GitHub's "Report a vulnerability"
on this repository, not in a public issue.
