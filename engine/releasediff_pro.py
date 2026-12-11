#!/usr/bin/env python3
"""Release Diff Pro - the release comparison, plus what you do next with it.

    python engine/releasediff_pro.py OLD NEW                      compare, and check the manifests in NEW
    python engine/releasediff_pro.py OLD NEW --draft              also write a CHANGELOG draft (a new file)
    python engine/releasediff_pro.py OLD NEW --format html --out report.html
    python engine/releasediff_pro.py --verify RELEASE             manifest check of one release

The comparison itself is done by releasediff.py (the free Release Diff engine, unchanged, next to
this file). This file adds three things:

  1. a CHANGELOG draft for the new version, written to a separate file - the CHANGELOG in the
     release is never touched;
  2. a manifest check: hashes written in SHA256SUMS files or JSON manifests against the real files;
  3. a one-page HTML report with no script in it.

Both releases are read in place: nothing is extracted, nothing from them is run, no temporary
files, no network code. Standard library only, Python 3.8 or newer.
"""
from __future__ import annotations

import argparse
import datetime
import difflib
import json
import os
import re
import sys
from html import escape

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import releasediff as rd  # noqa: E402

__version__ = "2.0.0"
TOOL = "Release Diff Pro"

HINT_LIMIT = 200 * 1024                # line counts are worked out for text files up to this size
STRICT_RX = re.compile(r"^([0-9A-Fa-f]{8,64})\s+\*?(.+?)\s*$")
BSD_RX = re.compile(r"^SHA-?256\s*\((.+)\)\s*=\s*([0-9A-Fa-f]{8,64})\s*$", re.I)
HEX64_RX = re.compile(r"(?<![0-9A-Fa-f])([0-9A-Fa-f]{64})(?![0-9A-Fa-f])")
HEX_ONLY_RX = re.compile(r"^(?:sha-?256[:=])?([0-9A-Fa-f]{8,64})$", re.I)
NAME_KEYS = ("path", "file", "filename", "zip", "name")
DEF_RX = re.compile(r"^(?:async\s+)?def\s+(\w+)", re.M)
CLASS_RX = re.compile(r"^class\s+(\w+)", re.M)
OPTION_RX = re.compile(r"add_argument\(\s*[\"'](--[\w-]+)")
MD_HEAD_RX = re.compile(r"^#{2,6}\s+(.+?)\s*#*\s*$", re.M)        # the title (one #) is not a section
HEAD_STYLE_RX = re.compile(r"^(#{1,6})\s*(\[?)(v?)\d[\w.\-]*?(\]?)(?=$|[\s(:,])(.*)$", re.I)
DATE_RX = re.compile(r"\d{4}-\d{2}-\d{2}")


# -- manifest check ----------------------------------------------------------------------------
def is_manifest(name):
    base = name.rsplit("/", 1)[-1].lower()
    return (base.startswith("sha256sums") or base.endswith(".sha256") or base in ("checksums", "checksums.txt")
            or base == "manifest.json" or base.endswith((".manifest.json", "-manifest.json")))


def parse_sums(text, manifest_name):
    """(path, hash, size) for each line of a SHA256SUMS-style file."""
    entries = []
    lines = [l.strip() for l in text.splitlines() if l.strip() and not l.strip().startswith("#")]
    for line in lines:
        match = BSD_RX.match(line)
        if match:
            entries.append((match.group(1).strip(), match.group(2), None))
            continue
        match = STRICT_RX.match(line)
        if match:
            entries.append((match.group(2), match.group(1), None))
            continue
        match = HEX64_RX.search(line)
        if match:
            rest = (line[:match.start()] + " " + line[match.end():]).strip(" \t|`*:=()")
            rest = re.sub(r"^sha-?256\b[\s:=()]*", "", rest, flags=re.I).strip(" \t|`*:=()")
            if rest:
                entries.append((rest, match.group(1), None))
            elif len(lines) == 1 and manifest_name.lower().endswith(".sha256"):
                entries.append((manifest_name.rsplit("/", 1)[-1][:-len(".sha256")], match.group(1), None))
    return entries


def parse_json(node, out):
    """Entries of a JSON manifest: any object holding a file name and a SHA-256, at any depth."""
    if isinstance(node, list):
        for item in node:
            parse_json(item, out)
        return
    if not isinstance(node, dict):
        return
    digest, names, size = None, {}, None
    for key, value in node.items():
        lowered = str(key).lower()
        if isinstance(value, str):
            match = HEX_ONLY_RX.match(value.strip())
            if match and ("sha" in lowered or lowered in ("hash", "digest", "checksum")):
                digest = match.group(1)
            elif lowered in NAME_KEYS and value.strip():
                names[lowered] = value.strip()
        elif isinstance(value, int) and not isinstance(value, bool) and \
                (lowered in ("size", "bytes", "length") or lowered.endswith(("bytes", "size"))):
            size = value
    name = next((names[k] for k in NAME_KEYS if k in names), None)
    if digest and name:
        out.append((name, digest, size))
    else:
        for key, value in node.items():
            if isinstance(value, str) and HEX64_RX.fullmatch(value.strip()) and \
                    ("." in str(key) or "/" in str(key)) and "sha" not in str(key).lower():
                out.append((str(key), value.strip(), None))
    for value in node.values():
        if isinstance(value, (dict, list)):
            parse_json(value, out)


def resolve(package, names, manifest_name, listed):
    """The path in the release that a manifest line means, or (None, why)."""
    path = listed.replace("\\", "/").strip()
    while path.startswith("./"):
        path = path[2:]
    if path.startswith("/") or re.match(r"[A-Za-z]:", path) or ".." in path.split("/"):
        return None, "points outside the release"
    base = manifest_name.rsplit("/", 1)[0] + "/" if "/" in manifest_name else ""
    candidates = [base + path, path]
    if package.root and path.startswith(package.root + "/"):
        candidates.append(path[len(package.root) + 1:])
    for candidate in candidates:
        if candidate in names:
            return candidate, None
    return None, "listed, but not in the release"


def check_manifest(package, manifest_name):
    """Compare one manifest with the files it lists. None when the file holds no hashes."""
    text = package.text(manifest_name)
    if text is None:
        return None
    if manifest_name.lower().endswith(".json"):
        entries = []
        try:
            parse_json(json.loads(text), entries)
        except ValueError:
            return None
        kind = "json"
    else:
        entries, kind = parse_sums(text, manifest_name), "sums"
    if not entries:
        return None
    names = set(package.names)
    rows, listed = [], set()
    for path, digest, size in entries:
        digest = digest.lower()
        found, why = resolve(package, names, manifest_name, path)
        row = {"path": rd.clean(path), "status": "ok", "listed": digest, "actual": None, "detail": ""}
        if found is None:
            row.update(status="MISSING", detail=why)
        else:
            listed.add(found)
            actual_size, actual, error = package.digest(found)
            row["actual"] = actual
            if actual is None:
                row.update(status="MISSING", detail="could not be read (%s)" % error)
            elif len(digest) == 64 and actual != digest:
                row.update(status="MISMATCH", detail="the manifest says %s, the file is %s"
                           % (digest[:12], actual[:12]))
            elif len(digest) < 64 and not actual.startswith(digest):
                row.update(status="MISMATCH", detail="the file's hash starts %s" % actual[:len(digest)])
            elif size is not None and size != actual_size:
                row.update(status="SIZE", detail="hash matches, but the manifest says %s bytes and the file has %s"
                           % (rd.fmt(size), rd.fmt(actual_size)))
            elif len(digest) < 64:
                row.update(status="SHORT", detail="matches, but only %d of 64 characters are written" % len(digest))
        rows.append(row)
    not_listed = []
    if kind == "sums":
        base = manifest_name.rsplit("/", 1)[0] + "/" if "/" in manifest_name else ""
        not_listed = [n for n in package.names if n.startswith(base) and n not in listed and not is_manifest(n)]
    problems = sum(1 for r in rows if r["status"] in ("MISMATCH", "MISSING", "SIZE"))
    return {"manifest": manifest_name, "kind": kind, "rows": rows, "not_listed": not_listed, "problems": problems}


def check_manifests(package):
    found = [m for m in (check_manifest(package, n) for n in package.names if is_manifest(n)) if m]
    return {"manifests": found, "problems": sum(m["problems"] for m in found),
            "entries": sum(len(m["rows"]) for m in found)}


def manifest_lines(check):
    if not check["manifests"]:
        return ["Manifest check - no manifest with hashes found in the release "
                "(looked for SHA256SUMS*, *.sha256, checksums.txt, manifest.json)"]
    lines = ["Manifest check (hashes written in the release against the real files)"]
    for manifest in check["manifests"]:
        lines.append("  %s  (%d listed)" % (manifest["manifest"], len(manifest["rows"])))
        width = min(max(len(r["path"]) for r in manifest["rows"]), 56)
        for row in manifest["rows"]:
            lines.append(("    %-9s %-*s  %s" % (row["status"], width, row["path"], row["detail"])).rstrip())
        if manifest["not_listed"]:
            names = manifest["not_listed"]
            shown = ", ".join(names[:12]) + (" ... and %d more" % (len(names) - 12) if len(names) > 12 else "")
            lines.append("    not listed in it: %s" % shown)
    return lines


def manifest_result(check):
    if not check["manifests"]:
        return "no manifest to check"
    if check["problems"]:
        return rd.plural(check["problems"], "manifest problem")
    count = check["entries"]
    return "no manifest problem (%s)" % ("1 listed file matches" if count == 1
                                         else "%s listed files match" % rd.fmt(count))


# -- CHANGELOG draft ---------------------------------------------------------------------------
def looks_like_text(text):
    return text is not None and "\x00" not in text


def hints(old, new, name):
    """What changed in one text file, in a few words: line counts, new functions, new options, new sections."""
    sizes = (old.digest(name)[0] or 0, new.digest(name)[0] or 0)
    if max(sizes) > HINT_LIMIT:
        return ""
    before, after = old.text(name), new.text(name)
    if not (looks_like_text(before) and looks_like_text(after)):
        return ""
    a, b = before.splitlines(), after.splitlines()
    added = removed = 0
    for tag, i1, i2, j1, j2 in difflib.SequenceMatcher(None, a, b, autojunk=False).get_opcodes():
        if tag in ("replace", "delete"):
            removed += i2 - i1
        if tag in ("replace", "insert"):
            added += j2 - j1
    parts = ["%s added, %d removed" % (rd.plural(added, "line"), removed)]
    lowered = name.lower()

    def gained(rx, group, label, many, quote="`%s`"):
        was = {m.group(group) for m in rx.finditer(before)}
        now = [m.group(group) for m in rx.finditer(after)]
        fresh = [quote % x for x in dict.fromkeys(now) if x not in was]
        gone = [quote % x for x in sorted(was - set(now))]
        if fresh:
            parts.append("new %s %s" % (label if len(fresh) == 1 else many, ", ".join(fresh[:6])))
        if gone:
            parts.append("%s %s gone" % (label if len(gone) == 1 else many, ", ".join(gone[:6])))

    if lowered.endswith(".py"):
        gained(DEF_RX, 1, "function", "functions")
        gained(CLASS_RX, 1, "class", "classes")
        gained(OPTION_RX, 1, "option", "options")
    elif lowered.endswith((".md", ".markdown")):
        gained(MD_HEAD_RX, 1, "section", "sections", quote='"%s"')
    return "; ".join(parts)


def bookkeeping(name):
    top = "/" not in name and name.upper().split(".")[0] in rd.CHANGELOG_STEMS
    return top or is_manifest(name)


def heading_for(base_text, target, date):
    """A heading for the new entry, in the style of the changelog's own top entry."""
    version = target or "Unreleased"
    if base_text:
        lines = base_text.splitlines()
        index = first_version_line(lines)
        if index is not None:
            match = HEAD_STYLE_RX.match(lines[index].strip())
            if match:
                hashes, left, v, right, rest = match.groups()
                head = "%s %s%s%s%s" % (hashes, left, v if target else "", version, right)
                found = DATE_RX.search(rest)
                if found and target:
                    head += rest[:found.start()] + date + rest[found.end():].rstrip()
                return head
    return "## %s - %s" % (version, date) if target else "## Unreleased"


def first_version_line(lines):
    for index, line in enumerate(lines):
        stripped = line.strip()
        following = lines[index + 1].strip() if index + 1 < len(lines) else ""
        heading = (stripped.startswith("#") or re.match(r"(?:\[?v?\d+\.\d|version\b)", stripped, re.I)
                   or (stripped and len(following) >= 3 and set(following) <= set("=-")))
        if heading and rd.VERSION_RX.search(stripped):
            return index
    return None


def make_draft(report, old, new, date):
    """The proposed CHANGELOG as text. Nothing is written here."""
    target = report["version_check"]["target"]
    out = {"written": False, "file": None, "reason": "", "entry": "", "text": "", "based_on": None}
    new_log, old_log = rd.top_file(new, rd.CHANGELOG_STEMS), rd.top_file(old, rd.CHANGELOG_STEMS)
    base_name = new_log or old_log
    base_text = (new if new_log else old).text(base_name) if base_name else None
    if new_log and target:
        versions = rd.changelog_versions(base_text or "")
        if versions and rd.same_version(versions[0], target):
            out["reason"] = "%s already starts with an entry for %s; no draft is needed" % (new_log, target)
            return out
    rows = [r for r in report["files"] if r["status"] in ("changed", "added", "removed")
            and not bookkeeping(r["path"])]
    if not rows:
        out["reason"] = "no file differs apart from the changelog and the manifests; nothing to draft"
        return out

    kac = bool(base_text and re.search(r"^###\s+(Added|Changed|Fixed|Removed)\b", base_text, re.M))
    groups = {"changed": [], "added": [], "removed": []}
    for row in rows:
        name, status = row["path"], row["status"]
        info = row.get("inside")
        if status == "changed" and info and info.get("opened"):
            if info["state"] == "repacked":
                detail = "repacked; the files inside are the same"
            else:
                inner = ["%s `%s`" % (r["status"], r["path"]) for r in info.get("files", [])]
                detail = "inside: " + ", ".join(inner[:8]) + (" ..." if len(inner) > 8 else "")
        elif status == "changed":
            detail = hints(old, new, name) or "%s -> %s bytes" % (rd.fmt(row["old_size"]), rd.fmt(row["new_size"]))
        elif status == "added" and row.get("same_content_as"):
            detail = "same content as the removed `%s` (moved or renamed)" % row["same_content_as"]
        else:
            detail = ""
        groups[status].append("`%s`%s" % (name, ": " + detail if detail else ""))

    labels = (("changed", "Changed"), ("added", "Added"), ("removed", "Removed"))
    body = []
    for key, label in labels:
        if not groups[key]:
            continue
        if kac:
            body += ["### " + label] + ["- %s." % item.rstrip(".") for item in groups[key]] + [""]
        else:
            body += ["- %s %s." % (label, item.rstrip(".")) for item in groups[key]]
    while body and not body[-1]:
        body.pop()

    comment = ["<!-- Draft written by %s from the comparison %s -> %s." % (TOOL, report["old"]["name"],
                                                                         report["new"]["name"]),
               "     It says which files changed, not why. Rewrite it in your own words, then delete this comment."]
    if base_name and not new_log:
        comment.append("     The new release has no CHANGELOG; the older entries below come from %s in the old release."
                       % base_name)
    comment[-1] += " -->"
    entry_lines = [heading_for(base_text, target, date), ""] + comment + [""] + body
    out["entry"] = "\n".join(entry_lines) + "\n"
    out["based_on"] = ("%s in the %s release" % (base_name, "new" if new_log else "old")) if base_name else None

    if base_text is None:
        full = ["# Changelog", ""] + entry_lines
    else:
        lines = base_text.replace("\r\n", "\n").rstrip("\n").split("\n")
        index = first_version_line(lines)
        if index is None:
            full = lines + [""] + entry_lines
        else:
            full = lines[:index] + entry_lines + [""] + lines[index:]
    out["text"] = "\n".join(full) + "\n"
    return out


# -- output ------------------------------------------------------------------------------------
def exit_code(report):
    if report["summary"]["unreadable"]:
        return 2
    return 1 if (report["version_check"]["problems"] or report["manifest_check"]["problems"]) else 0


def title_line():
    return "%s %s (engine %s)" % (TOOL, __version__, rd.__version__)


def draft_lines(draft):
    if draft is None:
        return []
    if draft["written"]:
        lines = ["CHANGELOG draft written: %s" % draft["file"]]
        if draft["based_on"]:
            lines.append("  It is %s with a new entry on top. The release itself was not changed."
                         % draft["based_on"])
        else:
            lines.append("  Neither release has a CHANGELOG, so the draft starts a new one.")
        return lines
    return ["CHANGELOG draft - not written: %s." % draft["reason"]]


def render_text(report, show_all=False, full_hash=False):
    lines = rd.render_body(report, show_all, full_hash, title=title_line())
    lines += [""] + manifest_lines(report["manifest_check"])
    extra = draft_lines(report.get("changelog_draft"))
    if extra:
        lines += [""] + extra
    lines += ["", rd.result_line(report, extra=(manifest_result(report["manifest_check"]),))]
    return "\n".join(lines) + "\n"


CSS = """
:root{--bg:#f7f7f5;--card:#fff;--ink:#1d1d1f;--sub:#5f6368;--line:#e3e3df;--ok:#1a7f37;--okbg:#e6f4ea;
--warn:#8a5a00;--warnbg:#fdf3d8;--bad:#c62828;--badbg:#fdecea;--muted:#5f6368;--mutedbg:#eeeeec}
@media (prefers-color-scheme:dark){:root{--bg:#161618;--card:#1f1f23;--ink:#ececec;--sub:#a0a0a8;--line:#34343a;
--ok:#6fd08c;--okbg:#17321f;--warn:#f0c060;--warnbg:#3a2e12;--bad:#ff8a80;--badbg:#3b1a18;--muted:#a0a0a8;
--mutedbg:#2a2a2f}}
*{box-sizing:border-box}body{margin:0;background:var(--bg);color:var(--ink);
font:15px/1.5 system-ui,-apple-system,"Segoe UI",sans-serif}
main{max-width:980px;margin:0 auto;padding:28px 16px 48px}h1{font-size:24px;margin:0 0 4px}
h2{font-size:17px;margin:30px 0 8px}.sub{color:var(--sub);font-size:13px;margin:2px 0;overflow-wrap:anywhere}
.cards{display:flex;flex-wrap:wrap;gap:10px;margin:18px 0 6px}
.card{background:var(--card);border:1px solid var(--line);border-radius:10px;padding:10px 14px;min-width:120px}
.card b{display:block;font-size:22px}.card span{color:var(--sub);font-size:12px}
.wrap{overflow-x:auto;background:var(--card);border:1px solid var(--line);border-radius:10px}
table{border-collapse:collapse;width:100%;font-size:13px}
th,td{text-align:left;padding:7px 10px;border-bottom:1px solid var(--line);vertical-align:top}
tr:last-child td{border-bottom:0}th{color:var(--sub);font-weight:600;white-space:nowrap}
td.p{overflow-wrap:anywhere;min-width:130px}code,td.h,pre{font-family:ui-monospace,Consolas,monospace;font-size:12px}
code{word-break:break-all}.card{flex:1 1 120px}
td.h{color:var(--sub);word-break:break-all;min-width:230px}.b{display:inline-block;padding:1px 8px;border-radius:999px;
font-size:12px;font-weight:600;white-space:nowrap}.ok{color:var(--ok);background:var(--okbg)}
.warn{color:var(--warn);background:var(--warnbg)}.bad{color:var(--bad);background:var(--badbg)}
.muted{color:var(--muted);background:var(--mutedbg)}.in td{padding-left:34px;color:var(--sub)}
pre{background:var(--card);border:1px solid var(--line);border-radius:10px;padding:12px;overflow-x:auto;
white-space:pre-wrap;margin:0}p.n{margin:8px 0;color:var(--sub);font-size:13px}
footer{margin-top:34px;color:var(--sub);font-size:12px}
"""
BADGE = {"changed": "warn", "added": "ok", "removed": "bad", "same": "muted", "unreadable": "bad",
         "repacked": "warn", "ok": "ok", "MISMATCH": "bad", "MISSING": "bad", "SIZE": "bad", "SHORT": "warn",
         "other": "muted", "note": "warn", "-": "muted", "found": "muted"}


def badge(status):
    return '<span class="b %s">%s</span>' % (BADGE.get(status, "muted"), escape(status))


def file_rows(rows, show_all, css=""):
    out = []
    for row in rows:
        if row["status"] == "same" and not show_all:
            continue
        note = ""
        if row.get("same_content_as"):
            note = '<div class="sub">same content as removed %s</div>' % escape(row["same_content_as"])
        out.append('<tr%s><td>%s</td><td class=p>%s%s</td><td>%s</td><td class=h>%s</td></tr>' % (
            css, badge(row["status"]), escape(row["path"]), note, escape(rd.size_cell(row)),
            escape(rd.sha_cell(row, True)).replace(" -&gt; ", "<br>-&gt; ")))
    return out


def table(head, rows):
    cells = "".join("<th>%s</th>" % escape(h) for h in head)
    return '<div class=wrap><table><thead><tr>%s</tr></thead><tbody>%s</tbody></table></div>' % (cells, "".join(rows))


def side_html(tag, side):
    text = "%s: <b>%s</b> - %s, %s, %s bytes%s" % (tag, escape(side["name"]), side["kind"],
                                                   rd.plural(side["files"], "file"), rd.fmt(side["bytes"]),
                                                   " unpacked" if side["kind"] == "zip" else "")
    if side["kind"] == "zip":
        text += "<br>the ZIP itself: %s bytes, sha256 <code>%s</code>" % (rd.fmt(side["zip_bytes"]),
                                                                           side["zip_sha256"])
    return "<div class=sub>%s</div>" % text


def render_html(report, show_all=False):
    s, check, manifest = report["summary"], report["version_check"], report["manifest_check"]
    draft = report.get("changelog_draft")
    cards = [(s["changed"], "changed"), (s["added"], "added"), (s["removed"], "removed"), (s["same"], "same"),
             (check["problems"], "version problems"), (manifest["problems"], "manifest problems")]
    if s["unreadable"]:
        cards.append((s["unreadable"], "unreadable"))
    parts = ["<h1>Release comparison</h1>", side_html("Old", report["old"]), side_html("New", report["new"])]
    if report["identical_zip"]:
        parts.append("<p class=n>The two ZIP files are byte-identical.</p>")
    parts.append("<div class=cards>%s</div>" % "".join(
        "<div class=card><b>%s</b><span>%s</span></div>" % (rd.fmt(n), escape(label)) for n, label in cards))

    parts.append("<h2>Files</h2>")
    rows = file_rows(report["files"], show_all)
    if rows:
        parts.append(table(("", "File", "Size", "SHA-256"), rows))
    if s["same"] and not show_all:
        parts.append("<p class=n>%s not listed.</p>" % rd.plural(s["same"], "unchanged file"))
    elif not rows:
        parts.append("<p class=n>No files.</p>")

    archives = [r for r in report["files"] if "inside" in r]
    if archives:
        parts.append("<h2>ZIPs inside</h2><p class=n>Opened one level deep. Nothing was extracted.</p>")
        rows = []
        for row in archives:
            info = row["inside"]
            rows.append("<tr><td>%s</td><td class=p>%s</td><td colspan=2>%s</td></tr>" % (
                badge(info["state"]), escape(row["path"]), escape(rd.inside_text(info))))
            rows.extend(file_rows(info.get("files", []), False, css=" class=in"))
        parts.append(table(("", "ZIP", "What is inside", ""), rows))

    parts.append("<h2>Version check</h2>")
    if check["target"] is None:
        parts.append("<p class=n>Not judged: the new release's name carries no version number.</p>")
    else:
        parts.append("<p class=n>The new release should say <b>%s</b> (from %s).</p>" % (
            escape(check["target"]), escape(check["source"])))
    parts.append(table(("", "Where", "Found", "Note"), [
        "<tr><td>%s</td><td class=p>%s</td><td>%s</td><td>%s</td></tr>" % (
            badge(r["status"]), escape(r["where"]), escape(r["found"]), escape(r["detail"]))
        for r in check["rows"]]))

    parts.append("<h2>Manifest check</h2>")
    if not manifest["manifests"]:
        parts.append("<p class=n>No manifest with hashes was found in the release.</p>")
    for item in manifest["manifests"]:
        parts.append("<p class=n><b>%s</b> - %d listed</p>" % (escape(item["manifest"]), len(item["rows"])))
        parts.append(table(("", "Listed file", "Hash in the manifest", "Note"), [
            "<tr><td>%s</td><td class=p>%s</td><td class=h>%s</td><td>%s</td></tr>" % (
                badge(r["status"]), escape(r["path"]), escape(r["listed"]), escape(r["detail"]))
            for r in item["rows"]]))
        if item["not_listed"]:
            parts.append("<p class=n>In the release but not listed in it: %s</p>" % escape(
                ", ".join(item["not_listed"][:40])))

    if draft is not None:
        parts.append("<h2>CHANGELOG draft</h2>")
        if draft["entry"]:
            where = ("Written to <code>%s</code>. " % escape(draft["file"])) if draft["written"] else ""
            parts.append("<p class=n>%sThe release itself was not changed. Rewrite the entry in your own words."
                         "</p><pre>%s</pre>" % (where, escape(draft["entry"])))
        else:
            parts.append("<p class=n>Not written: %s.</p>" % escape(draft["reason"]))
    for note in report["notes"]:
        parts.append("<p class=n>Note: %s</p>" % escape(note))

    return """<!doctype html>
<html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<meta http-equiv="Content-Security-Policy" content="default-src 'none'; style-src 'unsafe-inline'">
<title>Release comparison</title><style>%s</style></head><body><main>
%s
<footer>Made offline by %s %s (engine %s). The page holds file names, sizes and hashes - no file contents
apart from the changelog draft. It compares bytes: it does not say whether a release works or is safe to
ship.</footer>
</main></body></html>
""" % (CSS, "\n".join(parts), TOOL, __version__, rd.__version__)


# -- command line ------------------------------------------------------------------------------
def fail(message):
    print("releasediff_pro: " + message, file=sys.stderr)
    return 2


def verify(argv):
    parser = argparse.ArgumentParser(prog="releasediff_pro.py --verify", allow_abbrev=False,
                                     description="Check the manifests in one release against its files.")
    parser.add_argument("release", metavar="RELEASE", help="a ZIP file or a folder")
    parser.add_argument("--format", choices=("text", "json"), default="text")
    parser.add_argument("--zip-names", metavar="ENCODING")
    args = parser.parse_args(argv)
    try:
        package = rd.Package(args.release, zip_names=args.zip_names)
    except (rd.ReadError, LookupError) as error:
        return fail(str(error))
    try:
        check = check_manifests(package)
        side = package.describe()
    finally:
        package.close()
    if args.format == "json":
        sys.stdout.write(json.dumps({"tool": TOOL, "version": __version__, "release": side,
                                     "manifest_check": check}, indent=2, ensure_ascii=True) + "\n")
    else:
        lines = [title_line() + " - manifest check"] + rd.side_line("Release", side) + [""]
        lines += manifest_lines(check)
        if not check["manifests"]:
            lines += ["", "Result: nothing was checked."]
        else:
            lines += ["", "Result: %s." % manifest_result(check)]
        sys.stdout.write("\n".join(lines) + "\n")
    return 1 if (check["problems"] or not check["manifests"]) else 0


def main(argv=None):
    rd.safe_stdio()
    argv = sys.argv[1:] if argv is None else list(argv)
    if "--verify" in argv:
        argv.remove("--verify")
        return verify(argv)
    parser = rd.build_parser(prog="releasediff_pro.py", formats=("text", "json", "html"))
    parser.description = "Compare two releases, check the manifests in the new one, draft the CHANGELOG entry."
    parser.add_argument("--draft", action="store_true",
                        help="write a CHANGELOG draft to a new file (default name: CHANGELOG-draft.md)")
    parser.add_argument("--draft-out", metavar="FILE", help="where --draft writes (implies --draft)")
    parser.add_argument("--date", metavar="YYYY-MM-DD", help="date for the draft's heading (default: today)")
    args = parser.parse_args(argv)
    if args.zip_names:
        try:
            "".encode(args.zip_names)
        except LookupError:
            return fail("unknown encoding for --zip-names: %s" % args.zip_names)
    if args.date and not re.fullmatch(r"\d{4}-\d{2}-\d{2}", args.date):
        return fail("--date must look like 2026-01-31")
    if args.format == "html" and not args.out:
        return fail("--format html needs --out FILE")
    want_draft = args.draft or bool(args.draft_out)
    draft_path = args.draft_out or "CHANGELOG-draft.md"
    for flag, path, wanted in (("--out", args.out, bool(args.out)), ("--draft-out", draft_path, want_draft)):
        if wanted:
            problem = rd.out_problem(path, (args.old, args.new), args.force)
            if problem:
                return fail(problem.replace("--out", flag))
    if args.out and want_draft and os.path.abspath(args.out) == os.path.abspath(draft_path):
        return fail("--out and --draft-out are the same file")
    try:
        report, old, new = rd.run(args.old, args.new, args.new_version, args.zip_names)
    except rd.ReadError as error:
        return fail(str(error))
    try:
        report["pro_version"] = __version__
        report["manifest_check"] = check_manifests(new)
        if want_draft:
            draft = make_draft(report, old, new, args.date or datetime.date.today().isoformat())
            if draft["text"]:
                rd.write_out(draft_path, draft["text"])
                draft["written"], draft["file"] = True, os.path.basename(draft_path)
            report["changelog_draft"] = {k: draft[k] for k in ("written", "file", "reason", "entry", "based_on")}
    finally:
        old.close()
        new.close()
    if args.format == "json":
        text = json.dumps(report, indent=2, ensure_ascii=True) + "\n"
    elif args.format == "html":
        text = render_html(report, args.all)
    else:
        text = render_text(report, args.all, args.full_hash)
    if args.out:
        rd.write_out(args.out, text)
        print("Report written: %s" % os.path.basename(args.out))
        if args.format != "text":
            for line in draft_lines(report.get("changelog_draft")):
                print(line)
            print(rd.result_line(report, extra=(manifest_result(report["manifest_check"]),)))
    else:
        sys.stdout.write(text)
    return exit_code(report)


if __name__ == "__main__":
    sys.exit(main())
