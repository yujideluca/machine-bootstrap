# ADR-0006: A secrets backup saves only files and folders, and names everything it leaves out

- **Status:** proposed
- **Date:** 2026-12-23
- **Type (ISO/IEC/IEEE 14764):** corrective
- **Decided by:** proposed by Claude Code (issue #2 named two fixes and left the choice to Giovanni; he has not reviewed this one)

## Context

`secrets-backup` stored a symbolic link (a name that points to another path) as a link entry and reported "written and
verified". `secrets-restore` accepts only files and folders, so it refused that whole archive. The same happened for a
second name of a hard-linked file and for a named pipe; a socket was dropped without a word.

## Decision

The archive holds only files and folders. A hard-linked file is saved in full under each name. Links are never
followed. Every entry left out (link, pipe, socket, device) is named, the archive is still written and copied, and the
command does not say "verified" and exits 1. The verification applies the same entry rule as the restore. A `[secrets]`
path that restore would refuse (absolute, `..`, the home folder itself) stops the backup before anything is written.
`secrets-restore` still refuses any archive with a link in it.

## Alternatives considered

- **Let restore recreate links that stay inside the restored folder**: the backup would be complete for such links, but
  restore would gain link-creating code whose safety check (chains of links, links already on the target) is easy to get
  wrong. It can still be added later.
- **Follow links and save what they point to**: could put files from outside the listed paths into the archive without
  anybody asking for them.
- **Write nothing when a link is found**: a link would then leave Giovanni with no new backup at all.

## Consequences

A secrets folder that holds a link makes every backup incomplete (exit 1) until the link is replaced by the real file.
An archive written earlier that already holds a link is still refused by restore: make a new one. Kept true by the
MB-9 tests in `tests/test_secrets.py`.
