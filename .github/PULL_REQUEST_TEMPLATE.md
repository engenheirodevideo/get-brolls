> **This repository does not accept outside code.** A pull request from someone other than the maintainer is closed without a merge. To report a bug or suggest something, [open an issue](https://github.com/engenheirodevideo/get-brolls/issues/new/choose); to add a source, a command or an exporter, write a plugin. [CONTRIBUTING.md](https://github.com/engenheirodevideo/get-brolls/blob/main/CONTRIBUTING.md) explains both.

The rest of this template is for the maintainer.

## What changes

Describe the change and the problem it solves. Reference the issue (`Closes #N`) when there is one.

## Verification

Run these and write the real result of each one: the exit code, `ready`, the names in `summary.missing` and the total of tests. Leave out the paths of the machine (AGENTS.md, Verification section).

```sh
bash scripts/install.sh --check
python3 scripts/gb.py doctor
python3 -m unittest discover -s tests -v
```

In Windows PowerShell, replace the first command with `powershell -ExecutionPolicy RemoteSigned -File scripts/install.ps1 -Check` and use `python` in the next two.

- [ ] The full suite passed locally (give the total number of tests).
- [ ] A regression test was added for the defect fixed or for the new behavior.
- [ ] `bash scripts/check.sh` (or `./scripts/check.ps1`) passed: `ruff`, `pyright`, skill mirror, anchors and suite.
- [ ] The affected documentation is updated (GUIDE, README/README.pt-BR, SKILL, QUALITY). The mirror in `skills/get-brolls/SKILL.md` is generated: run `python3 scripts/gen_skill_mirror.py`, never edit it by hand.
- [ ] No key, session, signed URL, original or client project in the diff.

`--check` validates the installer's prerequisites; it does not install libraries or test the session/network. `doctor` reports availability. None of them replaces a real run of the affected source: describe below what was tested live, if anything.

## Evidence
