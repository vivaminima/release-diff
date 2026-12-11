# Changelog

## 2.0.0 — full version released free on GitHub (2026-12-11)

The full version, formerly sold separately, is now free and MIT-licensed in this repository.

### Earlier notes for 2.0.0 (2026-11-14)

First release of Release Diff. Built on the Release Diff 1.0.0 engine (`engine/releasediff.py`,
unchanged).

- `--draft`: a CHANGELOG draft for the new version, written to a separate file. The heading follows the
  style of the changelog it extends; each changed file gets line counts and, for Python and Markdown,
  the new functions, classes, options and sections. The release's own CHANGELOG is never touched.
- Manifest check: hashes in `SHA256SUMS` files, `*.sha256`, `checksums.txt` and JSON manifests are
  compared with the real files. `--verify RELEASE` runs it on one release.
- `--format html --out FILE`: a one-page report with no script in it.
- `--format json` carries the manifest check and the draft.
- 31 tests.
