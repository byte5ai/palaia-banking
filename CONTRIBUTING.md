# Contributing to the palaia finance add-on

This repository will hold palaia's finance add-on: a container image that
palaia's add-on supervisor runs and that gives the owner's AI market data,
an integrated portfolio with watchlists, and read-only access to their bank
accounts and depots. The plan is in [docs/plan.md](docs/plan.md). palaia itself, including the supervisor and the add-on
index, lives in [byte5ai/palaia](https://github.com/byte5ai/palaia); the
browser add-on in [byte5ai/palaia-browser](https://github.com/byte5ai/palaia-browser)
shows the layout an add-on repository follows.

The code does not exist yet. The first feature pull request brings it
together with its build, its smoke test and the `ci.yml` workflow whose
`ci-required` job then becomes the required check.

## Development setup

```bash
git clone https://github.com/byte5ai/palaia-finance.git
cd palaia-finance
script/setup      # the git hooks in .hooks/
```

## Branches and pull requests

`main` is protected: every change goes through a pull request, the required
checks must pass, and the branch must be up to date with `main`. Nobody
pushes to `main` directly; the pre-push hook in `.hooks/` refuses it.

- Work on a branch with a conventional prefix (`feat/`, `fix/`, `chore/`,
  `docs/`) and conventional commit messages.
- One logical change per pull request.

## Versions and releases

Once there is code, `VERSION` follows SemVer (fix = patch, feature = minor;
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
