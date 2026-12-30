---
type: documentation
status: current
created: 2026-12-27
updated: 2026-12-27
tags: [get-brolls, documentation]
---

# Releasing

How a version goes out, and what to do when something goes wrong. For the maintainer, and for a fork that publishes its own package.

GitHub Actions builds and publishes everything, from a tag on `main`. Nothing is published from a personal computer: no `twine upload`, no `npm publish`.

## Settings that this depends on

The workflow cannot protect itself: a tag runs the workflow file of its own commit. These settings are the real barrier. Check them before each release.

| Where | What must be there |
|---|---|
| GitHub → Settings → Environments → `pypi` and `npm` | The maintainer as required reviewer, with "Prevent self-review" off; no bypass for administrators; deployment only from tags `v*`. GitHub creates a missing environment by itself, with no rule at all. |
| GitHub → Settings → Rules → Rulesets, branch `main` | No deletion, no force push, changes only through a pull request with green checks. |
| GitHub → Settings → Rules → Rulesets, tags `v*` | No update and no deletion. |
| GitHub → Settings → General → Releases | Release immutability on. |
| GitHub → Settings → Secrets and variables | No secret at all, in the repository and in the two environments. |
| GitHub → Settings → Advanced Security | Secret scanning and push protection on. |
| PyPI → `getbrolls` → Publishing | Only this repository, `release.yml`, environment `pypi`. |
| npm → `getbrolls` → Settings → Trusted publisher | Only this repository, `release.yml`, environment `npm`, with `npm publish` among the allowed actions. A new trusted publisher expires if its first publication does not happen within 2 days. |
| npm → `getbrolls` → Settings → Publishing access | Two-factor authentication required and tokens disallowed. |

## Steps

1. On a branch, run `python3 scripts/bump_version.py X.Y.Z`, move the "Unreleased" section of [CHANGELOG](../CHANGELOG.md) under the new version and its date, and run `bash scripts/preflight.sh --version X.Y.Z`.
2. Open the pull request. Merge it only after every check is green.
3. Wait for the Tests workflow of the merge commit on `main`, about an hour. The release stops if this run has not passed. Until step 4, the install commands on `main` name a version that does not exist yet: merge only when you can stay for the tag.
4. Tag that commit and push only that tag: `git tag vX.Y.Z COMMIT`, then `git push origin vX.Y.Z`.
5. The release workflow checks the tag, drafts the release, builds and tests the files, attests them and publishes the GitHub release. Tests, signature and publication are separate jobs: a job that runs code of the project or installs tools can only read, and the jobs that write to the release, sign or publish run nothing of the project and check the SHA-256 of the tested files before they send them.
6. Approve the `pypi` environment. The job uploads the tested files and checks what PyPI serves.
7. Approve the `npm` environment. The job publishes the launcher and checks its provenance.
8. The last job runs `npx getbrolls@X.Y.Z` on Linux, macOS and Windows.
9. Edit the text of the release, and update the pages outside this repository that name a version.

## When something fails

| What happened | What to do |
|---|---|
| A job failed for an outside reason (network, registry, a missing setting) | Fix the reason and use "Re-run failed jobs". Each job skips what is already published and refuses different content under the same version. GitHub allows this for 30 days, and the tested files stay with the run for that time. |
| The tag points to the wrong commit, or the code of the tag is broken | Leave the tag. Fix it on `main` and release the next number. A version on PyPI or npm can never be replaced. |
| A published version is broken | Do all three: yank it on PyPI (Manage → Releases → Options), run `npm deprecate getbrolls@X.Y.Z "Use A.B.C"`, and move npm back with `npm dist-tag add getbrolls@A.B.C latest`. A yank alone is not enough: the launcher asks for one exact version, and PyPI still serves a yanked file to whoever asks for it by number. |
| A published version is dangerous | The same, but delete the files on PyPI instead of the yank. Then release a fixed version and publish an advisory in the Security tab of the repository. |

## When an account may be compromised

1. Secure the mailbox behind the accounts first: new password, other sessions closed.
2. On GitHub, PyPI and npm: close the other sessions and revoke every token, SSH key and application that is not recognized.
3. Remove the trusted publishers on PyPI and npm, so that nothing else goes out.
4. Compare the published versions with the tags, as [SECURITY](SECURITY.md#check-where-a-package-came-from) shows. A version without a matching tag was not published by this project.
5. Treat each strange version as dangerous, as in the table above, and publish an advisory.
6. Create the trusted publishers again only after all of this.
