# Automated bug-finding tests: machine-bootstrap

Last reviewed: 03f223e 2026-12-14
Created by the skill `gerar-teste-automatizado` (create mode) in the first monthly review. Until then this file was an unedited copy of the project template's. The commit that adds this file is the one after 03f223e; the next review starts from there.

Marking used below: **observed** = a command was run and its output read; **inferred** = read from the code, not run; **hypothesis** = not shown.

## Analysis summary

- Language and tools: Python 3.14 standard library only (`unittest`), Bash (`bootstrap.sh`, `tools/*.sh`), `shellcheck`. Run by `tools/quality_gate.sh`; every test carries `REQ MB-n` (checked by `pipeline-check --traceability`).
- Modules (`mb/`): `plan.py` (pure planner + executor), `capture.py` (allow-list copy, drift), `facts.py` (the only code that asks the system), `secrets_backup.py` (tar + gpg), `databackup.py` (rsync to the drive), `scan.py` (secret scanner), `notify.py`, `config.py`, `cli.py`.
- Critical risks named in CLAUDE.md: a wrong restore, a leaked secret, an untested recipe. Test rule: tests never run real install commands and never read the real home; they use `FakeFacts`, temporary folders, canned tool output, or harmless real commands (`true`, `rsync` and `gpg` on temporary folders only).
- Not covered by unit tests on purpose: the recipes and download URLs, `bootstrap.sh`, `sudo`/`apt`/`snap`/`flatpak` themselves. Only `tools/vm-test.sh` (QEMU, clean Ubuntu image, MB-15) proves them. Last VM proof: 2026-10-25 (DESIGN.md). It was NOT run in this review (an hour, downloads an image); recipes have not changed since, `mb.toml` last changed on 2026-11-06 for a capture rule.

## Test matrix (requirement, scenarios, files, priority)

| Requirement | Scenarios (expected result from the requirement text) | File | Priority |
|---|---|---|---|
| MB-1 capture lists | sorted, stable package lists; two captures identical | test_capture | high |
| MB-2 allow-list | unlisted file never copied; skip globs for files and for folders; size cap exact boundary (1000 ok, 1001 skipped); a removed file leaves state; links kept as links; a linked folder is not followed | test_capture | high |
| MB-3 no secrets | scanner kinds and false positives; file with a secret refused; report names kind not value; line numbers of hits; `state/` holds no secret | test_scan, test_capture, test_state_clean | high |
| MB-4, MB-5 plan and idempotency | dry run changes nothing; done steps skipped; snaps and flatpaks present or not; symlink done only on equal target; root file install script (backup, mode 644/755); new apt sources first then update, none when present; second pass only when sources were added; no daemon-reload when units exist; clone creates parent folder; real exit codes from `run_step` | test_plan | high |
| MB-6 root only where needed | root steps marked | test_plan, test_config | medium |
| MB-7 backups before overwrite | differing file saved as `.mb-bak` first | test_plan | high |
| MB-8 repositories | cloned when missing, left when present; capture lists repos with a remote and reports those without | test_plan, test_capture | medium |
| MB-9 secrets backup | encrypted, no plaintext left, round trip, wrong passphrase, target must exist, passphrase length boundary 12/11, identical copies, checksum helper; links, pipes, sockets named and left out; hard links saved in full; refused paths; with a link the file name ends in `-INCOMPLETE`, the command says INCOMPLETE and exits 1; a pipe or socket alone does not; verification rejects a link entry | test_secrets | high |
| MB-10 secrets restore | owner-only permissions, tightens an existing loose `.ssh`, refuses overwrite unless forced, unsafe names and links refused before anything is written, names returned | test_secrets | high |
| MB-11 data backup | refuses non-mount and too little space (exact limit 1016 for 1005 bytes), never deletes, keeps the old version of an overwritten file, verify mode compares and repairs nothing, an rsync error is raised (real `rsync` on temp folders) | test_databackup | high |
| MB-12 status | drift reports new, removed, changed; none right after capture; a new recent-file entry is not drift | test_capture | medium |
| MB-13 recipes | check decides; early recipes before snaps; classic snap flag; parsers of `snap list`, `apt-cache policy` (200-name chunks), `flatpak list` | test_plan, test_facts | high |
| MB-14 bare system | a missing command is "nothing installed"; `check` exit codes and PATH | test_facts, test_bootstrap | medium |
| MB-15 VM proof | the decision log records it | test_vm_proof | high |
| MB-16 notification | none when current; first five changes and "... and N more" boundary; weekly timer units | test_notify | medium |
| MB-17 recent lists | `[Recent Files]` sections, `Recent Files`/`Recent URLs` keys and last-saved folders are left out, all other lines kept byte for byte, mode kept, non-settings files untouched, non-UTF-8 copied as is; the committed `state/` holds none | test_capture, test_state_clean | high |

## Run commands and results (observed, 2026-12-14)

- `tools/quality_gate.sh`: 101 tests, 0 failures; `shellcheck bootstrap.sh` clean; `mb scan` clean; traceability 17 requirements all covered; gate 20 s. Before the review: 62 tests. Added: 39 tests (and requirement MB-17).
- `tools/pipeline-check.sh` (local mode): 0 falha, 0 aviso, 0 pulado.
- Coverage (coverage.py 7.18, installed outside the project, `python3 -m coverage run --branch --source=mb -m unittest discover -s tests -t .`): lines 76 % overall; `plan` 98 %, `databackup` 98 %, `scan`/`config` 100 %, `secrets_backup` 94 %, `capture` 94 %, `notify` 94 %, `facts` 91 %; `cli.py` and `__main__.py` 0 % (before the review `facts` was 53 % and `plan` 92 %). Coverage is not proof of correctness.
- Mutation testing: no mutation tool for Python is installed, so a small AST mutator was used (scratch tool, not in the repository; operators: comparison, and/or, arithmetic, constants, `not`, returns, `if` condition) run against each module with its own tests. First run, 353 mutants: 220 caught, 133 survived (`facts` 43, `plan` 29, `databackup` 23, `secrets_backup` 15, `capture` 8, `scan` 4, `config` 4, `notify` 2). Tests were added for every survivor that was a real gap. Second run: `facts` 39/47 caught, `plan` 91/102, `secrets_backup` 53/62, `databackup` 33/35, `capture` 49/53, `scan` 4/5, `notify` 9/9. Survivors left, classified: constants with no behaviour (`parents=True`, `exist_ok`, 30 s timeout value, class attribute `is_root`), the final `.ssh`/`.gnupg` chmod in `restore` (equivalent: the folder entries of the archive already set 0700), the `m.mode & 0700 or 0700` fallback for a folder saved with mode 0 (rare), `config.max_file_bytes` default (equivalent: `load` always passes the value).
- Tests are deterministic; the whole suite was run several times in a row with the same result.

## Defects found

1. **Privacy (certain, fixed, test first).** The public repository held lists of recently opened files (names of personal documents and pictures) in four settings files under `state/home/.config/` (`okularrc`, `gwenviewrc`, `spectaclerc`, `arkrc`). Evidence: `grep` of the committed files by key name; 21, 22, 4 and 2 lines. Impact: personal file names published. Fix: `capture` now strips those lists (MB-17); the four committed files were cleaned with the same function. Not fixed: the two earlier commits (4af8b1b, e939c01) still hold the lists (issue #7).
2. **Backup that cannot be restored (certain, fixed 2026-12-23, test first, issue #2, ADR-0006).** `secrets-backup` accepted a symbolic link inside a secrets folder and said "written and verified"; `secrets-restore` refused the whole archive with "unsafe entry". The same held for hard-linked files and named pipes; a socket was dropped silently; a read-only folder made restore stop half way; a `..` path in `[secrets]` was accepted. The six tests for these failed before the fix. A review of the fix then led to the `-INCOMPLETE` file name and to sockets and pipes not counting as incomplete (three tests changed, failing first), and to a test for the verification rule itself, which had none (it fails when the rule is switched off). Whether a real secrets path holds a link was not checked.
3. No other failing behaviour was found by the added tests; all new tests passed on the first run after the code fix, so they are regression and boundary guards, not defect finders.

## Limitations and residual risks

- `cli.py` is untested (issue #3): argument parsing, exit codes, upload to Drive, `sudo -v`.
- `bootstrap.sh`, recipes, `systemctl`, `apt`, `snap`, `flatpak` execution and `rclone` upload are proven only by the VM run of 2026-10-25 (inferred still valid: recipe text unchanged). Not re-run today.
- The `facts` parsers are tested with canned text in the format of Ubuntu 24.04/26.04 tools, not against every future format.
- Real `gpg` is used with a temporary `GNUPGHOME`; real `rsync` only between temporary folders.
- `state/` is 26 days behind the machine (issue #4).

## Recommendations

Decide issue #2 first (P1). Then give `cli.py` a seam and tests (#3). Re-run `tools/vm-test.sh` whenever a recipe changes and at the latest in January 2027; it is the only proof of a restore.
