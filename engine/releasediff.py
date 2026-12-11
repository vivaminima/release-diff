#!/usr/bin/env python3
"""Release Diff - compare two releases of the same package.

    python releasediff.py OLD NEW

OLD and NEW are ZIP files or folders (one of each is fine). For every file the tool says
added / removed / changed / same, with size and SHA-256. ZIP files inside the package are
opened one level deep and compared file by file. Version strings in the new release (README
title, __version__, CHANGELOG top entry ...) are checked against the new version number.

Both releases are read in place. Nothing is extracted, nothing is written unless you pass
--out, no temporary files are made, nothing from the packages is run, and there is no
network code in this file. Standard library only, Python 3.8 or newer.
"""
from __future__ import annotations

import argparse
import hashlib
import io
import json
import os
import re
import sys
import zipfile

__version__ = "1.0.0"
TOOL = "Release Diff"

CHUNK = 1 << 20
MAX_FILES = 50000                      # per release; more than this is refused
MAX_INNER = 64 * 1024 * 1024           # a ZIP inside larger than this is hashed, not opened
TEXT_LIMIT = 1024 * 1024               # version strings are looked for in files up to this size
ARCHIVE_SUFFIXES = (".zip", ".skill", ".whl", ".jar", ".vsix", ".nupkg")
CHANGELOG_STEMS = ("CHANGELOG", "CHANGES", "HISTORY", "RELEASES", "NEWS")
VERSION_JSON = ("package.json", "manifest.json", "plugin.json", ".claude-plugin/plugin.json")

VERSION_RX = re.compile(
    r"(?<![0-9.])v?(\d+(?:\.\d+){1,3}(?:[-.]?(?:alpha|beta|rc|dev|pre|a|b)\.?\d*(?![A-Za-z]))?)(?![0-9])", re.I)
DUNDER_RX = re.compile(r"^__version__\s*(?::\s*str\s*)?=\s*[\"']([^\"']+)[\"']", re.M)
TOML_RX = re.compile(r"^version\s*=\s*[\"']([^\"']+)[\"']", re.M)
FRONT_RX = re.compile(r"^\s*version:\s*[\"']?([0-9][\w.\-]*)", re.M)


class ReadError(Exception):
    """A release could not be read at all."""


def clean(name):
    """A name that is safe to print: control characters become '?'."""
    return "".join(c if 32 <= ord(c) != 127 else "?" for c in name)


def zip_entry_name(info, zip_names=None):
    """The entry name as the packer meant it. Names not marked UTF-8 are tried as UTF-8 first."""
    name = info.filename
    if not info.flag_bits & 0x800 and any(ord(c) > 127 for c in name):
        try:
            raw = name.encode("cp437")
        except UnicodeEncodeError:
            return name
        try:
            return raw.decode("utf-8")
        except UnicodeDecodeError:
            if zip_names:
                return raw.decode(zip_names, "replace")
    return name


class Package:
    """One release, read in place: a ZIP file, a folder, or the bytes of a ZIP inside another."""

    def __init__(self, path=None, data=None, label=None, zip_names=None):
        self.path = path
        self.label = clean(label or os.path.basename(os.path.normpath(path)) or str(path))
        self.kind = "zip"
        self.root = ""                 # single top folder left out of the paths
        self.notes = []
        self.zip_bytes = None
        self.zip_sha256 = None
        self._zip = None
        self._source = {}              # path as shown -> ZipInfo or file path
        self._digest = {}
        if data is not None:
            self._open_zip(io.BytesIO(data), zip_names)
        elif os.path.isdir(path):
            self.kind = "folder"
            self._walk(path)
        elif os.path.isfile(path):
            try:
                with open(path, "rb") as handle:
                    self.zip_bytes, self.zip_sha256 = _hash_stream(handle)
                self._open_zip(path, zip_names)
            except OSError as error:
                raise ReadError("%s: cannot be read (%s)" % (self.label, type(error).__name__))
        else:
            raise ReadError("%s: no such file or folder" % self.label)
        self._drop_root()
        self.names = sorted(self._source, key=lambda n: (n.lower(), n))

    # -- reading ---------------------------------------------------------------------------
    def _open_zip(self, source, zip_names):
        try:
            self._zip = zipfile.ZipFile(source)
        except (zipfile.BadZipFile, OSError, ValueError):
            raise ReadError("%s: not a ZIP file and not a folder" % self.label)
        seen_twice = 0
        for info in self._zip.infolist():
            if info.is_dir():
                continue
            name = clean(zip_entry_name(info, zip_names).replace("\\", "/"))
            while name.startswith("./"):
                name = name[2:]
            if name in self._source:
                seen_twice += 1
            self._source[name] = info
            if len(self._source) > MAX_FILES:
                raise ReadError("%s: more than %d files" % (self.label, MAX_FILES))
        if seen_twice:
            self.notes.append("%s: %d entry name(s) appear twice in the ZIP; the last one is used"
                              % (self.label, seen_twice))

    def _walk(self, folder):
        links = 0
        for base, dirs, files in os.walk(folder, followlinks=False):
            dirs.sort()
            for name in sorted(files):
                full = os.path.join(base, name)
                if os.path.islink(full):
                    links += 1
                    continue
                rel = clean(os.path.relpath(full, folder).replace(os.sep, "/"))
                self._source[rel] = full
                if len(self._source) > MAX_FILES:
                    raise ReadError("%s: more than %d files" % (self.label, MAX_FILES))
        if links:
            self.notes.append("%s: %d symbolic link(s) were not followed" % (self.label, links))

    def _drop_root(self):
        names = list(self._source)
        if names and all("/" in n for n in names):
            tops = {n.split("/", 1)[0] for n in names}
            if len(tops) == 1:
                self.root = tops.pop()
                cut = len(self.root) + 1
                self._source = {n[cut:]: s for n, s in self._source.items()}

    def _stream(self, name):
        source = self._source[name]
        if isinstance(source, zipfile.ZipInfo):
            return self._zip.open(source)
        return open(source, "rb")

    def digest(self, name):
        """(size, sha256 hex, error). On a file that cannot be read the hash is None."""
        if name not in self._digest:
            try:
                with self._stream(name) as handle:
                    size, sha = _hash_stream(handle)
                self._digest[name] = (size, sha, None)
            except Exception as error:      # encrypted entry, bad CRC, unknown method, I/O error
                source = self._source[name]
                size = source.file_size if isinstance(source, zipfile.ZipInfo) else None
                self._digest[name] = (size, None, type(error).__name__)
        return self._digest[name]

    def read(self, name, limit):
        """The bytes of one file, or None when it is larger than `limit` or cannot be read."""
        if name not in self._source:
            return None
        try:
            with self._stream(name) as handle:
                data = handle.read(limit + 1)
        except Exception:
            return None
        return None if len(data) > limit else data

    def text(self, name):
        data = self.read(name, TEXT_LIMIT)
        if data is None:
            return None
        if data.startswith(b"\xef\xbb\xbf"):
            data = data[3:]
        return data.decode("utf-8", "replace")

    def total_bytes(self):
        return sum(self.digest(n)[0] or 0 for n in self.names)

    def close(self):
        if self._zip is not None:
            self._zip.close()
            self._zip = None

    def describe(self):
        out = {"name": self.label, "kind": self.kind, "files": len(self.names), "bytes": self.total_bytes(),
               "top_folder": self.root}
        if self.zip_sha256:
            out["zip_bytes"] = self.zip_bytes
            out["zip_sha256"] = self.zip_sha256
        return out


def _hash_stream(handle):
    digest = hashlib.sha256()
    size = 0
    while True:
        block = handle.read(CHUNK)
        if not block:
            break
        size += len(block)
        digest.update(block)
    return size, digest.hexdigest()


# -- comparing ---------------------------------------------------------------------------------
def is_archive(name):
    return name.lower().endswith(ARCHIVE_SUFFIXES)


def open_inner(package, name):
    """(Package, None) for a ZIP inside `package`, or (None, why it was not opened)."""
    size = package.digest(name)[0]
    if size is not None and size > MAX_INNER:
        return None, "larger than %d MB" % (MAX_INNER // (1024 * 1024))
    data = package.read(name, MAX_INNER)
    if data is None:
        return None, "could not be read"
    try:
        return Package(data=data, label=name), None
    except ReadError:
        return None, "not a readable ZIP"


def compare(old, new, depth=0):
    """One row per file name found in either release."""
    rows = []
    in_old, in_new = set(old.names), set(new.names)
    for name in sorted(in_old | in_new, key=lambda n: (n.lower(), n)):
        o = old.digest(name) if name in in_old else None
        n = new.digest(name) if name in in_new else None
        if o is None:
            status = "added"
        elif n is None:
            status = "removed"
        elif o[1] is None or n[1] is None:
            status = "unreadable"
        else:
            status = "same" if o[1] == n[1] else "changed"
        if (o and o[2]) or (n and n[2]):
            status = "unreadable"
        row = {"path": name, "status": status,
               "old_size": o[0] if o else None, "new_size": n[0] if n else None,
               "old_sha256": o[1] if o else None, "new_sha256": n[1] if n else None}
        if depth == 0 and is_archive(name) and status != "unreadable":
            row["inside"] = inside(old, new, name, status)
        rows.append(row)
    removed = {}
    for row in rows:
        if row["status"] == "removed" and row["old_sha256"]:
            removed.setdefault(row["old_sha256"], row["path"])
    for row in rows:
        if row["status"] == "added" and row["new_sha256"] in removed and row["new_size"]:
            row["same_content_as"] = removed[row["new_sha256"]]
    return rows


def inside(old, new, name, status):
    """What is in a ZIP inside the package: opened one level, compared file by file."""
    out = {"state": status, "opened": True}
    old_inner = new_inner = None
    try:
        if status in ("removed", "changed"):
            old_inner, why = open_inner(old, name)
            if old_inner is None:
                return {"state": status, "opened": False, "reason": why}
            out["files_old"] = len(old_inner.names)
        if status in ("added", "changed", "same"):
            new_inner, why = open_inner(new, name)
            if new_inner is None:
                return {"state": status, "opened": False, "reason": why}
            out["files_new"] = len(new_inner.names)
            if status == "same":
                out["files_old"] = out["files_new"]
        if status == "changed":
            rows = compare(old_inner, new_inner, depth=1)
            out["counts"] = count(rows)
            out["files"] = [r for r in rows if r["status"] != "same"]
            if not out["files"]:
                out["state"] = "repacked"
            notes = old_inner.notes + new_inner.notes
            if notes:
                out["notes"] = notes
    finally:
        for inner in (old_inner, new_inner):
            if inner is not None:
                inner.close()
    return out


def count(rows):
    out = {"changed": 0, "added": 0, "removed": 0, "same": 0, "unreadable": 0}
    for row in rows:
        out[row["status"]] += 1
    return out


# -- versions ----------------------------------------------------------------------------------
def version_key(text):
    match = re.match(r"v?(\d+(?:\.\d+)*)(.*)$", text.strip(), re.I)
    if not match:
        return None
    numbers = [int(x) for x in match.group(1).split(".")]
    while len(numbers) > 1 and numbers[-1] == 0:
        numbers.pop()
    return tuple(numbers), match.group(2).lower().lstrip("-.")


def same_version(a, b):
    ka, kb = version_key(a), version_key(b)
    return ka is not None and ka == kb


def version_in_name(name):
    lowered = name.lower()
    for suffix in ARCHIVE_SUFFIXES:
        if lowered.endswith(suffix):
            name = name[:-len(suffix)]
            break
    found = VERSION_RX.findall(name)
    return found[-1] if found else None


def package_version(package):
    """(version, where it was read) from the file or folder name, then from the top folder inside."""
    for text, where in ((package.label, "the %s name" % ("file" if package.kind == "zip" else "folder")),
                        (package.root, "the top folder name")):
        found = version_in_name(text) if text else None
        if found:
            return found, where
    return None, None


def top_file(package, stems):
    """The top-level file whose name starts with one of `stems` (README, CHANGELOG ...)."""
    hits = [n for n in package.names if "/" not in n and n.upper().split(".")[0] in stems]
    hits.sort(key=lambda n: (not n.lower().endswith(".md"), n.lower()))
    return hits[0] if hits else None


def changelog_versions(text):
    """Version numbers in the headings of a changelog, top first."""
    lines = text.splitlines()
    found = []
    for index, line in enumerate(lines):
        stripped = line.strip()
        following = lines[index + 1].strip() if index + 1 < len(lines) else ""
        heading = (stripped.startswith("#") or re.match(r"(?:\[?v?\d+\.\d|version\b)", stripped, re.I)
                   or (stripped and len(following) >= 3 and set(following) <= set("=-")))
        if heading:
            match = VERSION_RX.search(stripped)
            if match:
                found.append(match.group(1))
    return found


def check_versions(old, new, target, source, differ):
    """Rows for the version check of the new release. `target` may be None (then nothing is judged)."""
    rows = []

    def judge(where, found):
        if target is None:
            rows.append({"where": where, "status": "found", "found": found, "detail": ""})
        elif same_version(found, target):
            rows.append({"where": where, "status": "ok", "found": found, "detail": ""})
        else:
            rows.append({"where": where, "status": "MISMATCH", "found": found, "detail": ""})

    readme = top_file(new, ("README",))
    if readme:
        text = new.text(readme) or ""
        title = next((l.strip() for l in text.splitlines() if l.strip()), "")
        versions = VERSION_RX.findall(title)
        if not versions:
            rows.append({"where": readme + " title", "status": "-", "found": "",
                         "detail": "no version number in the title"})
        elif target is not None and any(same_version(v, target) for v in versions):
            rows.append({"where": readme + " title", "status": "ok", "found": target, "detail": ""})
        else:
            judge(readme + " title", versions[-1])

    dunder = []
    for name in new.names:
        if name.lower().endswith(".py"):
            match = DUNDER_RX.search(new.text(name) or "")
            if match:
                dunder.append((name, match.group(1)))
    one_matches = target is not None and any(same_version(v, target) for _n, v in dunder)
    for name, found in dunder:
        if one_matches and not same_version(found, target):
            rows.append({"where": name + " __version__", "status": "other", "found": found,
                         "detail": "another file carries %s; fine if this one is a bundled part" % target})
        else:
            judge(name + " __version__", found)

    for name in new.names:
        lowered = name.lower()
        if lowered in VERSION_JSON:
            try:
                value = json.loads(new.text(name) or "").get("version")
            except (ValueError, AttributeError):
                value = None
            if isinstance(value, str) and value.strip():
                judge(name + " version", value.strip())
        elif lowered == "pyproject.toml":
            match = TOML_RX.search(new.text(name) or "")
            if match:
                judge(name + " version", match.group(1))
        elif lowered == "skill.md":
            text = new.text(name) or ""
            if text.startswith("---"):
                match = FRONT_RX.search(text[3:].split("\n---", 1)[0])
                if match:
                    judge(name + " version", match.group(1))

    changelog = top_file(new, CHANGELOG_STEMS)
    if changelog is None:
        had = top_file(old, CHANGELOG_STEMS)
        rows.append({"where": "CHANGELOG", "status": "MISSING", "found": "",
                     "detail": ("%s is in the old release, not in the new one" % had) if had
                     else "no CHANGELOG at the top of the new release"})
    else:
        versions = changelog_versions(new.text(changelog) or "")
        where = changelog + " top entry"
        if not versions:
            rows.append({"where": where, "status": "-", "found": "", "detail": "no version heading found"})
        else:
            judge(where, versions[0])
            if rows[-1]["status"] == "MISMATCH":
                later = any(same_version(v, target) for v in versions[1:])
                rows[-1]["detail"] = ("an entry for %s exists further down" % target) if later \
                    else ("no entry for %s" % target)

    old_version = package_version(old)[0]
    if target is not None and old_version and differ:
        if same_version(old_version, target):
            rows.append({"where": "version number", "status": "note", "found": target,
                         "detail": "old and new carry the same number but %d file(s) differ" % differ})
        else:
            ko, kn = version_key(old_version), version_key(target)
            if ko and kn and not ko[1] and not kn[1] and kn[0] < ko[0]:
                rows.append({"where": "version number", "status": "note", "found": target,
                             "detail": "lower than the old release (%s)" % old_version})
    problems = sum(1 for r in rows if r["status"] in ("MISMATCH", "MISSING"))
    return {"target": target, "source": source, "rows": rows, "problems": problems}


# -- the whole comparison ----------------------------------------------------------------------
def run(old_path, new_path, new_version=None, zip_names=None):
    """Compare two releases. Returns (report, old package, new package); close the packages after use."""
    old = Package(old_path, zip_names=zip_names)
    try:
        new = Package(new_path, zip_names=zip_names)
    except ReadError:
        old.close()
        raise
    rows = compare(old, new)
    summary = count(rows)
    differ = summary["changed"] + summary["added"] + summary["removed"]
    if new_version:
        target, source = new_version.strip().lstrip("vV"), "--new-version"
    else:
        target, source = package_version(new)
    report = {
        "tool": TOOL, "version": __version__,
        "old": dict(old.describe(), version=package_version(old)[0]),
        "new": dict(new.describe(), version=target),
        "identical_zip": bool(old.zip_sha256 and old.zip_sha256 == new.zip_sha256),
        "summary": summary, "differ": differ, "files": rows,
        "version_check": check_versions(old, new, target, source, differ),
        "notes": old.notes + new.notes,
    }
    return report, old, new


def exit_code(report):
    if report["summary"]["unreadable"]:
        return 2
    return 1 if report["version_check"]["problems"] else 0


# -- text output -------------------------------------------------------------------------------
def fmt(number):
    return "{:,}".format(number)


def plural(number, word):
    return "%s %s%s" % (fmt(number), word, "" if number == 1 else "s")


def short(sha, full=False):
    if not sha:
        return "-"
    return sha if full else sha[:12]


def size_cell(row):
    o, n = row["old_size"], row["new_size"]
    if row["status"] == "changed":
        delta = n - o
        return "%s -> %s bytes (%s%s)" % (fmt(o), fmt(n), "+" if delta >= 0 else "-", fmt(abs(delta)))
    value = n if n is not None else o
    return "%s bytes" % fmt(value) if value is not None else "size unknown"


def sha_cell(row, full):
    if row["status"] == "changed":
        return "%s -> %s" % (short(row["old_sha256"], full), short(row["new_sha256"], full))
    return short(row["new_sha256"] or row["old_sha256"], full)


def file_lines(rows, show_all, full, indent="  "):
    shown = [r for r in rows if show_all or r["status"] != "same"]
    width = min(max([len(r["path"]) for r in shown] + [8]), 56)
    sizes = [size_cell(r) for r in shown]
    size_width = max([len(s) for s in sizes] + [8])
    lines = []
    for row, size in zip(shown, sizes):
        line = "%s%-10s %-*s  %-*s  %s" % (indent, row["status"], width, row["path"], size_width, size,
                                           sha_cell(row, full))
        if row.get("same_content_as"):
            line += "   (same content as removed %s)" % row["same_content_as"]
        lines.append(line.rstrip())
    return lines


def inside_text(info):
    if not info.get("opened"):
        return "%s; not opened (%s)" % (info["state"], info["reason"])
    state = info["state"]
    if state == "same":
        return "same bytes in both releases; %s inside" % plural(info["files_new"], "file")
    if state == "repacked":
        return ("the ZIP's own bytes differ, but the %s inside are the same (repacked)"
                % plural(info["files_new"], "file"))
    if state == "added":
        return "new in this release; %s inside" % plural(info["files_new"], "file")
    if state == "removed":
        return "gone from this release; it held %s" % plural(info["files_old"], "file")
    c = info["counts"]
    return "inside: %d changed, %d added, %d removed, %d same" % (c["changed"], c["added"], c["removed"], c["same"])


def side_line(tag, side, full=False):
    lines = ["%s: %s   %s, %s, %s bytes%s" % (tag, side["name"], side["kind"], plural(side["files"], "file"),
                                              fmt(side["bytes"]), " unpacked" if side["kind"] == "zip" else "")]
    if side["kind"] == "zip":
        lines.append("     the ZIP itself: %s bytes, sha256 %s" % (fmt(side["zip_bytes"]),
                                                                    short(side["zip_sha256"], full)))
    return lines


def render_body(report, show_all=False, full_hash=False, title=None):
    """The report as lines of text, without the result line."""
    s = report["summary"]
    lines = [title or "%s %s" % (TOOL, __version__)] + side_line("Old", report["old"], full_hash) \
        + side_line("New", report["new"], full_hash)
    roots = []
    for side in (report["old"], report["new"]):
        if side["top_folder"] and side["top_folder"] + "/" not in roots:
            roots.append(side["top_folder"] + "/")
    if roots:
        lines.append("(top folder%s left out of the paths)"
                     % (" %s is" % roots[0] if len(roots) == 1 else "s %s are" % " and ".join(roots)))
    if report["identical_zip"]:
        lines.append("The two ZIP files are byte-identical.")
    lines.append("")
    head = "Files: %d changed, %d added, %d removed, %d same" % (s["changed"], s["added"], s["removed"], s["same"])
    if s["unreadable"]:
        head += ", %d unreadable" % s["unreadable"]
    lines.append(head)
    lines.extend(file_lines(report["files"], show_all, full_hash))
    if not show_all and s["same"]:
        lines.append("  (%s not listed; --all lists them)" % plural(s["same"], "unchanged file"))

    archives = [r for r in report["files"] if "inside" in r]
    if archives:
        lines += ["", "ZIPs inside (opened one level, nothing extracted)"]
        width = min(max(len(r["path"]) for r in archives), 56)
        for row in archives:
            info = row["inside"]
            lines.append("  %-10s %-*s  %s" % (info["state"], width, row["path"], inside_text(info)))
            if info.get("files"):
                lines.extend(file_lines(info["files"], False, full_hash, indent="      "))
            for note in info.get("notes", []):
                lines.append("      note: " + note)

    check = report["version_check"]
    lines.append("")
    if check["target"] is None:
        lines.append("Version check - not judged: no version number in the new release's name. "
                     "Pass --new-version X.Y.Z.")
    else:
        lines.append("Version check - the new release should say %s (from %s)" % (check["target"], check["source"]))
    width = max([len(r["where"]) for r in check["rows"]] + [8])
    for row in check["rows"]:
        tail = "  ".join(x for x in (row["found"], row["detail"]) if x)
        lines.append(("  %-9s %-*s  %s" % (row["status"], width, row["where"], tail)).rstrip())
    for note in report["notes"]:
        lines.append("")
        lines.append("Note: " + note)
    return lines


def result_line(report, extra=()):
    s = report["summary"]
    total = s["changed"] + s["added"] + s["removed"] + s["same"] + s["unreadable"]
    parts = []
    if s["unreadable"]:
        parts.append("%s could not be read" % plural(s["unreadable"], "file"))
    problems = report["version_check"]["problems"]
    parts.append(plural(problems, "version problem") if problems else "no version problem")
    parts.extend(extra)
    parts.append("%d of %s differ" % (report["differ"], plural(total, "file")) if report["differ"]
                 else "no file differs")
    return "Result: " + "; ".join(parts) + "."


def closing_line(report):
    """One line about Pro, only when the releases really differ."""
    if not report["differ"]:
        return None
    verb = "differs" if report["differ"] == 1 else "differ"
    return "%s %s. CHANGELOG draft and manifest check are in Pro." % (plural(report["differ"], "file"), verb)


def render_text(report, show_all=False, full_hash=False):
    lines = render_body(report, show_all, full_hash)
    lines += ["", result_line(report)]
    closing = closing_line(report)
    if closing:
        lines.append(closing)
    return "\n".join(lines) + "\n"


# -- command line ------------------------------------------------------------------------------
def safe_stdio():
    """Never crash on a console that cannot show a character (cp949, ascii): replace it instead."""
    for stream in (sys.stdout, sys.stderr):
        try:
            if stream is not None and (stream.encoding or "").lower().replace("-", "").replace("_", "") != "utf8":
                stream.reconfigure(errors="replace")
        except (AttributeError, ValueError, OSError):
            pass


def out_problem(out, inputs, force):
    """Why `out` may not be written, or None. A report is never written into a release."""
    target = os.path.abspath(out)
    for path in inputs:
        base = os.path.abspath(path)
        if target == base or (os.path.isdir(base) and target.startswith(base.rstrip("\\/") + os.sep)):
            return "--out points into one of the releases; the releases are not changed. Choose another place."
    if os.path.isdir(target):
        return "--out is a folder; give a file name."
    if os.path.exists(target) and not force:
        return "%s exists; use --force to replace it." % os.path.basename(target)
    return None


def write_out(out, text):
    with open(out, "w", encoding="utf-8", newline="\n") as handle:
        handle.write(text)


def build_parser(prog="releasediff.py", formats=("text", "json")):
    parser = argparse.ArgumentParser(
        prog=prog, allow_abbrev=False,
        description="Compare two releases of the same package (ZIP files or folders).")
    parser.add_argument("old", metavar="OLD", help="the earlier release: a ZIP file or a folder")
    parser.add_argument("new", metavar="NEW", help="the release you are about to ship")
    parser.add_argument("--new-version", metavar="X.Y.Z",
                        help="the version the new release should carry (default: read from its name)")
    parser.add_argument("--format", choices=formats, default="text")
    parser.add_argument("--out", metavar="FILE", help="write the report to FILE instead of the screen")
    parser.add_argument("--force", action="store_true", help="let --out replace an existing file")
    parser.add_argument("--all", action="store_true", help="list unchanged files too")
    parser.add_argument("--full-hash", action="store_true", help="print all 64 characters of each SHA-256")
    parser.add_argument("--zip-names", metavar="ENCODING",
                        help="encoding of file names in old ZIPs that are not marked UTF-8 (for example cp949)")
    return parser


def main(argv=None):
    safe_stdio()
    args = build_parser().parse_args(argv)
    if args.zip_names:
        try:
            "".encode(args.zip_names)
        except LookupError:
            print("releasediff: unknown encoding for --zip-names: %s" % args.zip_names, file=sys.stderr)
            return 2
    if args.out:
        problem = out_problem(args.out, (args.old, args.new), args.force)
        if problem:
            print("releasediff: " + problem, file=sys.stderr)
            return 2
    try:
        report, old, new = run(args.old, args.new, args.new_version, args.zip_names)
    except ReadError as error:
        print("releasediff: %s" % error, file=sys.stderr)
        return 2
    old.close()
    new.close()
    if args.format == "json":
        text = json.dumps(report, indent=2, ensure_ascii=True) + "\n"
    else:
        text = render_text(report, args.all, args.full_hash)
    if args.out:
        write_out(args.out, text)
        print("Report written: %s" % os.path.basename(args.out))
    else:
        sys.stdout.write(text)
    return exit_code(report)


if __name__ == "__main__":
    sys.exit(main())
