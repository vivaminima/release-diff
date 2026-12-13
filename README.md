# Release Diff

*Part of the [Vivaminima tools](https://github.com/vivaminima) for Claude Code users.*

**Want every Pro tool?** [Pro - Everything](https://vivastory4.gumroad.com/l/pro-everything?utm_source=github-readme&utm_campaign=bundle) puts all 16 in one bundle for $49, one payment.

What changed between two releases, whether the hashes you wrote down still match the files, and a CHANGELOG entry drafted from the difference - before the new ZIP goes out.

**Now the full version, free and MIT-licensed.**

## New to this? Start here

**Who it is for.** You sell or share a downloadable package and put out a new ZIP for every version - a
single tool, or a bundle that holds other ZIPs - and you want to know which files
changed.

**The problem.** Knowing what changed is half the job. The other half is the paperwork: the CHANGELOG
entry nobody wants to write (so the ZIP ships without one), and the `SHA256SUMS.txt` that was made for
the last version and still holds the old hashes. Both are found by a buyer, or not at all.

**Four steps in the Claude desktop app, Code tab.**

1. Download this repository (green **Code** button → **Download ZIP**) and unzip it. In the Code tab, choose the unzipped folder as the working folder.
2. Type the sentence below.
3. Claude asks to run two `python` commands. Allow them. (Python 3.8 or newer must be installed; nothing else.)
4. Claude tells you what to fix before the sample's 1.0.1 ships and shows you the drafted CHANGELOG
   entry. Then point it at your own two ZIPs.

**Say this to Claude.**

> Run `python make_sample.py`, then run `python engine/releasediff_pro.py sample-out/acme-notes-1.0.0.zip sample-out/acme-notes-1.0.1.zip --draft`. Tell me what to fix before 1.0.1 ships and show me the CHANGELOG draft.

**What you get back.** This is what the second command printed. The sample is a made-up product, "Acme
Notes"; `make_sample.py` builds both releases on your machine, the same bytes every time.

```
Release Diff Pro 2.0.0 (engine 1.0.0)
Old: acme-notes-1.0.0.zip   zip, 6 files, 1,385 bytes unpacked
     the ZIP itself: 1,691 bytes, sha256 1e7aa0852d9d
New: acme-notes-1.0.1.zip   zip, 5 files, 1,630 bytes unpacked
     the ZIP itself: 1,592 bytes, sha256 b196424231b3
(top folders acme-notes-1.0.0/ and acme-notes-1.0.1/ are left out of the paths)

Files: 1 changed, 0 added, 1 removed, 4 same
  removed    CHANGELOG.md  71 bytes                 d450c07189a4
  changed    notes.py      566 -> 882 bytes (+316)  8ed2363aa7e6 -> cbb5f4a92785
  (4 unchanged files not listed; --all lists them)

ZIPs inside (opened one level, nothing extracted)
  same       templates.zip  same bytes in both releases; 2 files inside

Version check - the new release should say 1.0.1 (from the file name)
  -         README.md title       no version number in the title
  MISMATCH  notes.py __version__  1.0.0
  MISSING   CHANGELOG             CHANGELOG.md is in the old release, not in the new one

Manifest check (hashes written in the release against the real files)
  SHA256SUMS.txt  (2 listed)
    MISMATCH  notes.py       the manifest says 8ed2363aa7e6, the file is cbb5f4a92785
    ok        templates.zip
    not listed in it: LICENSE, README.md

CHANGELOG draft written: CHANGELOG-draft.md
  It is CHANGELOG.md in the old release with a new entry on top. The release itself was not changed.

Result: 2 version problems; 1 manifest problem; 2 of 6 files differ.
```

And this is the file it wrote, `CHANGELOG-draft.md`, in the folder you ran it from (the date is the day
you run it):

```
# Changelog

## 1.0.1 - 2026-11-14

<!-- Draft written by Release Diff Pro from the comparison acme-notes-1.0.0.zip -> acme-notes-1.0.1.zip.
     It says which files changed, not why. Rewrite it in your own words, then delete this comment.
     The new release has no CHANGELOG; the older entries below come from CHANGELOG.md in the old release. -->

- Changed `notes.py`: 9 lines added, 0 removed; new function `export_notes`.

## 1.0.0 - 2026-10-01

- First release: `add` and `list`.
```

Three things to fix in the sample, then: bump `__version__`, put a CHANGELOG back into the ZIP (the draft
is a start), and rebuild `SHA256SUMS.txt` - it still holds the hash of the old `notes.py`. What Claude says
about the result is Claude's own wording; the lines above are the tool's.

The second command ends with exit code 1 on purpose: that is how the tool says "there is something to
fix". It is not a crash.

## What it does

- Every file: added / removed / changed / same, with size and SHA-256.
- ZIPs inside opened one level: same / repacked / changed.
- Version check: README title, `__version__`, `version` fields, CHANGELOG top entry.
- **CHANGELOG draft** for the new version, in a separate file.
- **Manifest check**: `SHA256SUMS` files and JSON manifests against the real files.
- **`--verify`**: the manifest check on one release (for bundles).
- **HTML report**, one page, no script.

## Use

```
python engine/releasediff_pro.py old.zip new.zip
python engine/releasediff_pro.py old.zip new.zip --draft
python engine/releasediff_pro.py old.zip new.zip --draft-out notes/CHANGELOG-1.4.0.md --date 2026-12-01
python engine/releasediff_pro.py old.zip new.zip --format html --out release-diff.html
python engine/releasediff_pro.py old.zip new.zip --format json --out release-diff.json
python engine/releasediff_pro.py --verify my-bundle-1.2.0.zip
```

(`python3` on macOS and Linux.) `OLD` and `NEW` are ZIP files or folders, in any mix.

| Option | Meaning |
|---|---|
| `--draft` | Write the CHANGELOG draft to `CHANGELOG-draft.md` in the folder you run the tool from |
| `--draft-out FILE` | Write the draft to this file instead |
| `--date YYYY-MM-DD` | The date in the draft's heading. Default: today |
| `--format text` / `json` / `html` | `html` needs `--out` |
| `--out FILE` | Write the report to a file |
| `--force` | Let `--out` and the draft replace a file that already exists |
| `--verify RELEASE` | Manifest check of one release, without a comparison. `--format json` works here too |
| `--new-version`, `--all`, `--full-hash`, `--zip-names` | Version to expect, list every file, full hashes, ZIP file names (see `--help`) |

Neither the report nor the draft is ever written into one of the two releases, and an existing file is
kept unless you pass `--force`.

Exit codes: `0` nothing wrong, `1` a version problem or a manifest problem (with `--verify`: also when
there was no manifest to check), `2` a release or a file in it could not be read, or bad usage.

## The CHANGELOG draft

The draft is a complete changelog file: the changelog of the new release - or, when the new release has
none, the one from the old release - with one new entry on top. You read it, rewrite the entry in your
own words, and save it as the release's CHANGELOG yourself.

- **The heading copies the style already in use.** `## [1.3.0] - 2026-01-05` gives `## [1.4.0] - <date>`;
  `## v1.3.0 (2026-01-05)` gives `## v1.4.0 (<date>)`; a heading without a date gets none. With no changelog
  anywhere, the draft starts a new one with `## 1.4.0 - <date>`.
- **Sub-headings are used when the changelog uses them.** If earlier entries have `### Added`,
  `### Changed` and so on, the new entry does too; otherwise it is a flat list (`- Changed ...`).
- **Each changed file gets a few words.** For text files: lines added and removed. For Python files also
  new and removed top-level functions and classes, and new `--options`. For Markdown: new and removed
  sections. For a ZIP inside: what changed inside it, or "repacked". For other files: old and new size.
- **Moved files are called moved**, when a removed file and an added file have the same bytes.
- The changelog itself and manifest files are left out of the list.
- No draft is written when the new release's changelog already starts with an entry for the new version,
  or when nothing but the changelog and manifests changed. The tool says which.

The draft says *which files* changed. It does not know *why*, and it cannot tell a fix from a new feature.
That part is yours.

## The manifest check

Every file in the new release that looks like a list of hashes is read, and each listed hash is compared
with the SHA-256 of the real file:

- `SHA256SUMS`, `SHA256SUMS.txt` and other names starting with `sha256sums`; `checksums.txt`; `*.sha256`
- `manifest.json` and `*.manifest.json` / `*-manifest.json`

Line formats that are read: `<hash>  <file>` and `<hash> *<file>` (what `sha256sum` writes),
`SHA256 (<file>) = <hash>`, and any line holding one 64-character hash and a file name (table rows,
`file: hash`). In JSON: any object, at any depth, with a file name (`path`, `file`, `filename`, `zip` or
`name`) and a hash (a key containing `sha`, or `hash`, `digest`, `checksum`); a size next to them
(`size`, `bytes`, or a key ending in `bytes` or `size`) is checked too. An object that maps file names to
hashes is read as well.

| Word | Meaning |
|---|---|
| `ok` | The file is there and its hash is the listed one |
| `MISMATCH` | The file is there with another hash. The first 12 characters of both are shown; JSON has them in full |
| `MISSING` | Listed, but not in the release - or the line points outside the release |
| `SIZE` | The hash matches but the size written next to it does not |
| `SHORT` | Fewer than 64 characters are written; they match the start of the real hash. Not counted as a problem |

`MISMATCH`, `MISSING` and `SIZE` count as problems. Under a `SHA256SUMS`-style file the tool also names
the files that sit next to it but are not listed - information, not a problem.

Paths are read relative to the manifest's own folder, then to the top of the release.

**For bundles**, `--verify my-bundle-1.2.0.zip` answers one question: are the ZIPs inside this bundle the
ones its `SHA256SUMS.txt` promises?

## The HTML report

`--format html --out release-diff.html` writes one page: the two releases, the counts, the file table
with full hashes, the ZIPs inside, the version check, the manifest check and, with `--draft`, the drafted
entry. Light and dark follow the system setting.

The page has no script and loads nothing: its Content-Security-Policy is
`default-src 'none'; style-src 'unsafe-inline'`. It holds file names, sizes and hashes - no file contents
apart from the drafted entry, and no path of your machine.

## What it does not do

- It does not change either release. Both are read in place: nothing is extracted to disk, no temporary
  files are made. The only files it writes are the report you name with `--out` and the draft.
- It runs nothing from the releases, and neither file in `engine/` has network code. Standard library only.
- It does not edit your CHANGELOG, bump your version or rebuild your manifest. It tells you; you do it.
- It compares bytes. A clean result means "the version strings agree and the listed hashes match" - not
  that the release works or is safe to ship.

## What we ran it on

- Windows 11, Python 3.10.11. 31 tests here.
- The draft: five heading styles, sub-headings, no changelog anywhere, no version in the name, Python and
  Markdown hints, binary files, a ZIP inside, a moved file, and the cases where no draft is written.
- The manifest check: the line formats above, JSON objects with and without sizes, a JSON name-to-hash
  map, a shortened hash, a manifest in a sub-folder, paths that start with the top folder, a line
  pointing outside the release.
- The HTML page: the policy line is there; no script, no link, no image; file names with `<` and `&` are
  escaped; no path of the machine.
- The releases are unchanged after every kind of run; the temporary folder stays empty; a draft or a
  report aimed into a release is refused.
- Output encoded as cp949 and as ascii, with Korean and Thai file names.
- The manifest check was also run on two real bundles of ours; it is not part of the test suite.

## Limits

- The draft's hints come from simple pattern matching: a function is a line starting with `def`, an
  option is an `add_argument("--name"`, a section is a Markdown heading. Other languages get line counts only.
- Line counts are worked out for text files up to 200 KB; larger ones get sizes.
- A JSON file is treated as a manifest only by its name (see the list above).
- One level of ZIPs inside. A manifest inside a ZIP inside is not read.
- The limits of the base engine apply too: bytes are compared, not meaning.

`engine/releasediff.py` is the comparison engine (1.0.0); `engine/releasediff_pro.py` adds the draft, the manifest check and the reports; `make_sample.py` builds the sample.

Release Diff is made by Vivaminima. It is not affiliated with, endorsed by or sponsored by Anthropic.
MIT licence - see LICENSE. Changes - see CHANGELOG.md.

## More from Vivaminima

- **Token Audit Kit ($19)** — see how many tokens your CLAUDE.md and its @imports cost before your first prompt, and a step-by-step guide to split it. Free script: https://github.com/vivaminima/context-file-audit · Paid kit: https://vivastory4.gumroad.com/l/token-audit-kit?utm_source=github-readme&utm_campaign=release-diff
- **Pro - Everything ($49)**: all 16 Pro tools in one bundle, one payment: https://vivastory4.gumroad.com/l/pro-everything?utm_source=github-readme&utm_campaign=bundle
- Free tools: [skill-audit-kit](https://github.com/vivaminima/skill-audit-kit) · [secret-map](https://github.com/vivaminima/secret-map) · [inbox-ledger](https://github.com/vivaminima/inbox-ledger) · [release-gate](https://github.com/vivaminima/release-gate) · [release-diff](https://github.com/vivaminima/release-diff) · [skill-install-gate](https://github.com/vivaminima/skill-install-gate) · [console-safe](https://github.com/vivaminima/console-safe) · [checklist-stop](https://github.com/vivaminima/checklist-stop) · [handoff-check](https://github.com/vivaminima/handoff-check) · [llm-budget-router-lite](https://github.com/vivaminima/llm-budget-router-lite) · [go-no-go-verdict-skill](https://github.com/vivaminima/go-no-go-verdict-skill) · [ai-company-starter-kit](https://github.com/vivaminima/ai-company-starter-kit) · [beginner-readme-section](https://github.com/vivaminima/beginner-readme-section)
