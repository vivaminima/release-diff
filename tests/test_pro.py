"""Tests for Release Diff Pro. Run from the package folder:  python -m unittest discover -s tests"""
import ast
import contextlib
import hashlib
import io
import json
import os
import subprocess
import sys
import tempfile
import unittest
import zipfile

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, os.path.join(ROOT, "engine"))
sys.path.insert(0, ROOT)
import make_sample  # noqa: E402
import releasediff as rd  # noqa: E402
import releasediff_pro as pro  # noqa: E402

PRO = os.path.join(ROOT, "engine", "releasediff_pro.py")
STAMP = (2026, 1, 2, 3, 4, 6)
KOREAN = "".join(chr(c) for c in (0xBA54, 0xBAA8))
THAI = "".join(chr(c) for c in (0x0E42, 0x0E19, 0x0E15))


def pack(files):
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as archive:
        for name, data in files.items():
            info = zipfile.ZipInfo(name, STAMP)
            info.compress_type = zipfile.ZIP_DEFLATED
            archive.writestr(info, data if isinstance(data, bytes) else data.encode("utf-8"))
    return buffer.getvalue()


def sha(data):
    return hashlib.sha256(data if isinstance(data, bytes) else data.encode("utf-8")).hexdigest()


def read(path, mode="rb"):
    with open(path, mode, **({} if "b" in mode else {"encoding": "utf-8"})) as handle:
        return handle.read()


def snapshot(folder):
    out = {}
    for base, _dirs, names in os.walk(folder):
        for name in names:
            path = os.path.join(base, name)
            data = read(path)
            out[os.path.relpath(path, folder)] = (len(data), os.stat(path).st_mtime_ns, sha(data))
    return out


class Case(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.tmp = self._tmp.name
        self.addCleanup(self._tmp.cleanup)
        self.work = os.path.join(self.tmp, "work")
        os.mkdir(self.work)
        self._cwd = os.getcwd()
        os.chdir(self.work)
        self.addCleanup(os.chdir, self._cwd)

    def write(self, name, data):
        path = os.path.join(self.tmp, name)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "wb") as handle:
            handle.write(data if isinstance(data, bytes) else data.encode("utf-8"))
        return path

    def release(self, name, files):
        stem = name[:-4]
        return self.write(os.path.join("in", name), pack({stem + "/" + path: data for path, data in files.items()}))

    def folder(self, name, files):
        for path, data in files.items():
            self.write(os.path.join("in", name, path), data)
        return os.path.join(self.tmp, "in", name)

    def sample(self):
        out = os.path.join(self.tmp, "in", "sample-out")
        with contextlib.redirect_stdout(io.StringIO()):
            make_sample.main([out])
        return os.path.join(out, "acme-notes-1.0.0.zip"), os.path.join(out, "acme-notes-1.0.1.zip")

    def cli(self, *argv):
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = pro.main(list(argv))
        return code, out.getvalue(), err.getvalue()

    def manifest(self, files, name="SHA256SUMS.txt"):
        """The manifest check of a one-off release holding `files`."""
        package = rd.Package(self.release("m-%d-1.0.0.zip" % len(os.listdir(self.tmp)), files))
        try:
            return pro.check_manifest(package, name)
        finally:
            package.close()

    def draft(self, old_files, new_files, date="2026-03-04", old="tool-1.0.0.zip", new="tool-1.1.0.zip"):
        report, a, b = rd.run(self.release(old, old_files), self.release(new, new_files))
        try:
            return pro.make_draft(report, a, b, date)
        finally:
            a.close()
            b.close()


class EngineTest(Case):
    @unittest.skipUnless(os.path.exists(os.path.join(ROOT, "SHA256SUMS.txt")), "no SHA256SUMS.txt in this repository")
    def test_the_engine_is_the_free_release_diff_unchanged(self):
        package = rd.Package(ROOT)
        self.addCleanup(package.close)
        check = pro.check_manifest(package, "SHA256SUMS.txt")
        self.assertEqual([(r["path"], r["status"]) for r in check["rows"]],
                         [("engine/releasediff.py", "ok"), ("make_sample.py", "ok")])
        self.assertEqual(rd.__version__, "1.0.0")

    def test_imports_only_these_standard_modules(self):
        allowed = {"__future__", "argparse", "datetime", "difflib", "json", "os", "re", "sys", "html", "releasediff"}
        found = set()
        for node in ast.walk(ast.parse(read(PRO, "r"))):
            if isinstance(node, ast.Import):
                found.update(alias.name.split(".")[0] for alias in node.names)
            elif isinstance(node, ast.ImportFrom):
                found.add((node.module or "").split(".")[0])
            elif isinstance(node, ast.Call) and getattr(node.func, "id", "") in ("exec", "eval", "__import__"):
                self.fail("the tool must not run code it reads")
        self.assertEqual(found - allowed, set())


class SampleTest(Case):
    def test_text_report_of_the_sample(self):
        old, new = self.sample()
        code, out, err = self.cli(old, new)
        self.assertEqual((code, err), (1, ""))
        self.assertTrue(out.startswith("Release Diff Pro 2.0.0 (engine 1.0.0)\n"))
        self.assertIn("Files: 1 changed, 0 added, 1 removed, 4 same", out)
        self.assertRegex(out, r"MISMATCH\s+notes\.py\s+the manifest says %s, the file is %s\n"
                         % (sha(make_sample.NOTES_OLD)[:12], sha(make_sample.NOTES_NEW)[:12]))
        self.assertNotRegex(out, r"[0-9a-f]{64}")
        self.assertRegex(out, r"\n    ok\s+templates\.zip\n")
        self.assertIn("not listed in it: LICENSE, README.md", out)
        self.assertIn("Result: 2 version problems; 1 manifest problem; 2 of 6 files differ.", out)
        self.assertNotIn("are in Pro", out)
        self.assertEqual(os.listdir(self.work), [])

    def test_draft_goes_to_a_separate_file(self):
        old, new = self.sample()
        before = snapshot(os.path.join(self.tmp, "in"))
        code, out, _err = self.cli(old, new, "--draft", "--date", "2026-11-14")
        self.assertEqual(code, 1)
        self.assertIn("CHANGELOG draft written: CHANGELOG-draft.md", out)
        self.assertIn("It is CHANGELOG.md in the old release with a new entry on top. The release itself was not "
                      "changed.", out)
        self.assertEqual(os.listdir(self.work), ["CHANGELOG-draft.md"])
        self.assertEqual(snapshot(os.path.join(self.tmp, "in")), before)
        text = read("CHANGELOG-draft.md", "r")
        self.assertTrue(text.startswith("# Changelog\n\n## 1.0.1 - 2026-11-14\n\n<!-- Draft written by Release Diff Pro"))
        self.assertIn("- Changed `notes.py`: 9 lines added, 0 removed; new function `export_notes`.\n", text)
        self.assertIn("the older entries below come from CHANGELOG.md in the old release. -->", text)
        self.assertTrue(text.endswith("\n## 1.0.0 - 2026-10-01\n\n- First release: `add` and `list`.\n"))
        self.assertNotIn("CHANGELOG.md`", text)
        self.assertNotIn("SHA256SUMS", text)

    def test_json_report(self):
        old, new = self.sample()
        code, out, _err = self.cli(old, new, "--format", "json", "--draft-out", "d.md", "--date", "2026-11-14")
        self.assertEqual(code, 1)
        data = json.loads(out)
        self.assertEqual(data["pro_version"], "2.0.0")
        self.assertEqual(data["manifest_check"]["problems"], 1)
        self.assertEqual([(r["path"], r["status"]) for r in data["manifest_check"]["manifests"][0]["rows"]],
                         [("notes.py", "MISMATCH"), ("templates.zip", "ok")])
        self.assertEqual((data["changelog_draft"]["written"], data["changelog_draft"]["file"]), (True, "d.md"))
        self.assertTrue(data["changelog_draft"]["entry"].startswith("## 1.0.1 - 2026-11-14\n"))
        self.assertTrue(os.path.isfile("d.md"))

    def test_html_report(self):
        old, new = self.sample()
        code, out, err = self.cli(old, new, "--format", "html", "--out", "report.html", "--draft", "--date",
                                  "2026-11-14")
        self.assertEqual((code, err), (1, ""))
        self.assertIn("Report written: report.html", out)
        self.assertIn("Result: 2 version problems; 1 manifest problem; 2 of 6 files differ.", out)
        page = read("report.html", "r")
        self.assertIn("<meta http-equiv=\"Content-Security-Policy\" content=\"default-src 'none'; "
                      "style-src 'unsafe-inline'\">", page)
        lowered = page.lower()
        for banned in ("<script", "javascript:", "http://", "https://", "<img", "<link", "<iframe", "onclick", "url("):
            self.assertNotIn(banned, lowered)
        self.assertNotIn(self.tmp, page)
        self.assertNotIn(os.path.basename(self.tmp), page)
        for expected in ("acme-notes-1.0.1.zip", "notes.py", "templates.zip", "MISMATCH", "MISSING",
                         "## 1.0.1 - 2026-11-14", sha(make_sample.NOTES_NEW), "&lt;!-- Draft written by"):
            self.assertIn(expected, page)

    def test_html_escapes_names(self):
        old = self.release("tool-1.0.0.zip", {"a.txt": "a"})
        new = self.release("tool-1.0.1.zip", {"a.txt": "a", "<b>&x.txt": "b", "CHANGELOG.md": "## 1.0.1\n",
                                              "SHA256SUMS.txt": "%s  <i>gone.txt\n" % ("0" * 64)})
        code, _out, _err = self.cli(old, new, "--format", "html", "--out", "r.html", "--all")
        self.assertEqual(code, 1)
        page = read("r.html", "r")
        self.assertIn("&lt;b&gt;&amp;x.txt", page)
        self.assertIn("&lt;i&gt;gone.txt", page)
        self.assertNotIn("<b>&x", page)
        self.assertNotIn("<i>gone", page)

    def test_html_needs_out(self):
        old, new = self.sample()
        code, out, err = self.cli(old, new, "--format", "html")
        self.assertEqual((code, out), (2, ""))
        self.assertIn("--format html needs --out FILE", err)


class DraftTest(Case):
    OLD = {"tool.py": "def a():\n    pass\n", "README.md": "# Tool\n\n## Use\n\ntext\n"}

    def test_heading_follows_the_style_of_the_changelog(self):
        for top, expected in (("## [1.0.0] - 2026-01-01", "## [1.1.0] - 2026-03-04"),
                              ("## v1.0.0 (2026-01-01)", "## v1.1.0 (2026-03-04)"),
                              ("### 1.0.0", "### 1.1.0"),
                              ("## 1.0.0 - 2026-01-01", "## 1.1.0 - 2026-03-04"),
                              ("## Version 1.0.0", "## 1.1.0 - 2026-03-04")):
            log = "# Changelog\n\nAll notable changes.\n\n%s\n\n- First.\n" % top
            draft = self.draft(dict(self.OLD, **{"CHANGELOG.md": log}),
                               dict(self.OLD, **{"CHANGELOG.md": log, "tool.py": "def a():\n    return 1\n"}))
            self.assertEqual(draft["entry"].split("\n")[0], expected, top)
            self.assertEqual(draft["based_on"], "CHANGELOG.md in the new release")
            lines = draft["text"].split("\n")
            self.assertEqual(lines[:4], ["# Changelog", "", "All notable changes.", ""])
            self.assertEqual(lines[4], expected)
            self.assertLess(lines.index(expected), lines.index(top))
            self.assertTrue(draft["text"].endswith(top + "\n\n- First.\n"))

    def test_keep_a_changelog_sections(self):
        log = "# Changelog\n\n## [1.0.0] - 2026-01-01\n### Added\n- Everything.\n"
        draft = self.draft(dict(self.OLD, **{"CHANGELOG.md": log, "gone.txt": "g"}),
                           dict(self.OLD, **{"CHANGELOG.md": log, "new.txt": "n", "tool.py": "def a():\n    return 1\n"}))
        entry = draft["entry"]
        self.assertIn("### Changed\n- `tool.py`: 1 line added, 1 removed.\n", entry)
        self.assertIn("### Added\n- `new.txt`.\n", entry)
        self.assertIn("### Removed\n- `gone.txt`.\n", entry)
        self.assertLess(entry.index("### Changed"), entry.index("### Added"))

    def test_no_changelog_anywhere_starts_a_new_one(self):
        draft = self.draft(self.OLD, dict(self.OLD, **{"extra.md": "x"}))
        self.assertTrue(draft["text"].startswith("# Changelog\n\n## 1.1.0 - 2026-03-04\n"))
        self.assertIsNone(draft["based_on"])
        self.assertIn("- Added `extra.md`.\n", draft["text"])

    def test_no_version_in_the_name_gives_unreleased(self):
        draft = self.draft(self.OLD, dict(self.OLD, **{"extra.md": "x"}), old="tool-old.zip", new="tool-new.zip")
        self.assertEqual(draft["entry"].split("\n")[0], "## Unreleased")

    def test_hints_for_python_and_markdown(self):
        new = {"tool.py": "import argparse\n\n\nclass Runner:\n    pass\n\n\ndef b():\n    pass\n\n\n"
                          "async def c():\n    pass\n\n\n"
                          "p = argparse.ArgumentParser()\np.add_argument(\"--tag\")\n",
               "README.md": "# Tool 2\n\n## Use\n\ntext\n\n## Export\n\nmore\n"}
        entry = self.draft(self.OLD, new)["entry"]
        self.assertIn("- Changed `README.md`: 5 lines added, 1 removed; new section \"Export\".\n", entry)
        self.assertIn("new functions `b`, `c`; function `a` gone; new class `Runner`; new option `--tag`.\n", entry)

    def test_binary_files_get_sizes_only(self):
        entry = self.draft(dict(self.OLD, **{"logo.bin": b"\x00\x01\x02"}),
                           dict(self.OLD, **{"logo.bin": b"\x00\x01\x02\x03\x04"}))["entry"]
        self.assertIn("- Changed `logo.bin`: 3 -> 5 bytes.\n", entry)

    def test_zip_inside_and_moved_file(self):
        old = dict(self.OLD, **{"part.zip": pack({"p/a.txt": "a", "p/b.txt": "b"}), "same.zip": pack({"x": "1"}),
                                "guide.md": "guide text\n"})
        new = dict(self.OLD, **{"part.zip": pack({"p/a.txt": "A", "p/c.txt": "c"}), "same.zip": pack({"x": "1"}),
                                "docs/guide.md": "guide text\n"})
        entry = self.draft(old, new)["entry"]
        self.assertIn("- Changed `part.zip`: inside: changed `a.txt`, removed `b.txt`, added `c.txt`.\n", entry)
        self.assertIn("- Added `docs/guide.md`: same content as the removed `guide.md` (moved or renamed).\n", entry)
        self.assertNotIn("same.zip", entry)

    def test_no_draft_when_the_entry_exists_or_nothing_differs(self):
        log_old, log_new = "## 1.0.0\n- First.\n", "## 1.1.0\n- Second.\n\n## 1.0.0\n- First.\n"
        draft = self.draft(dict(self.OLD, **{"CHANGELOG.md": log_old}),
                           dict(self.OLD, **{"CHANGELOG.md": log_new, "x.txt": "x"}))
        self.assertEqual((draft["text"], draft["reason"]),
                         ("", "CHANGELOG.md already starts with an entry for 1.1.0; no draft is needed"))
        draft = self.draft(dict(self.OLD, **{"SHA256SUMS.txt": "a"}), dict(self.OLD, **{"SHA256SUMS.txt": "b"}))
        self.assertEqual(draft["text"], "")
        self.assertIn("nothing to draft", draft["reason"])

    def test_cli_says_when_no_draft_is_written(self):
        old = self.release("tool-1.0.0.zip", {"a": "1", "CHANGELOG.md": "## 1.0.0\n"})
        code, out, _err = self.cli(old, old, "--draft")
        self.assertEqual(code, 0)
        self.assertIn("CHANGELOG draft - not written: CHANGELOG.md already starts with an entry for 1.0.0; "
                      "no draft is needed.", out)
        self.assertEqual(os.listdir(self.work), [])

    def test_draft_is_never_written_into_a_release_or_over_a_file(self):
        old = self.folder("tool-1.0.0", {"a.txt": "a", "CHANGELOG.md": "## 1.0.0\n"})
        new = self.folder("tool-1.0.1", {"a.txt": "b", "CHANGELOG.md": "## 1.0.0\n"})
        before = snapshot(os.path.join(self.tmp, "in"))
        code, _out, err = self.cli(old, new, "--draft-out", os.path.join(new, "CHANGELOG.md"), "--force")
        self.assertEqual(code, 2)
        self.assertIn("--draft-out points into one of the releases", err)
        os.chdir(new)
        code, _out, err = self.cli(old, new, "--draft")
        os.chdir(self.work)
        self.assertEqual(code, 2)
        self.assertEqual(snapshot(os.path.join(self.tmp, "in")), before)
        with open("CHANGELOG-draft.md", "w") as handle:
            handle.write("mine")
        code, _out, err = self.cli(old, new, "--draft")
        self.assertEqual(code, 2)
        self.assertIn("CHANGELOG-draft.md exists; use --force", err)
        self.assertEqual(read("CHANGELOG-draft.md", "r"), "mine")
        code, _out, err = self.cli(old, new, "--draft", "--out", "CHANGELOG-draft.md", "--force")
        self.assertEqual(code, 2)
        self.assertIn("same file", err)
        code, _out, _err = self.cli(old, new, "--draft", "--force", "--date", "2026-03-04")
        self.assertEqual(code, 1)
        self.assertTrue(read("CHANGELOG-draft.md", "r").startswith("## 1.0.1\n"))

    def test_bad_date(self):
        old, new = self.sample()
        code, _out, err = self.cli(old, new, "--draft", "--date", "14/11/2026")
        self.assertEqual(code, 2)
        self.assertIn("--date must look like", err)


class ManifestTest(Case):
    A, B = "alpha\n", "beta\n"

    def statuses(self, check):
        return [(r["path"], r["status"]) for r in check["rows"]]

    def test_sums_file_formats(self):
        text = ("# made by a build script\n"
                "%s  a.txt\n"
                "%s *sub/b.txt\n"
                "SHA256 (a.txt) = %s\n"
                "| `sub/b.txt` | %s |\n"
                "sub/b.txt: %s\n" % (sha(self.A), sha(self.B), sha(self.A), sha(self.B), sha(self.B).upper()))
        check = self.manifest({"a.txt": self.A, "sub/b.txt": self.B, "SHA256SUMS.txt": text})
        self.assertEqual(self.statuses(check), [("a.txt", "ok"), ("sub/b.txt", "ok"), ("a.txt", "ok"),
                                                ("sub/b.txt", "ok"), ("sub/b.txt", "ok")])
        self.assertEqual((check["problems"], check["not_listed"]), (0, []))

    def test_mismatch_missing_outside_and_not_listed(self):
        text = "%s  a.txt\n%s  gone.txt\n%s  ../outside.txt\n" % (sha("something else"), sha(self.B), sha(self.B))
        check = self.manifest({"a.txt": self.A, "extra.txt": "e", "SHA256SUMS.txt": text})
        self.assertEqual(self.statuses(check), [("a.txt", "MISMATCH"), ("gone.txt", "MISSING"),
                                                ("../outside.txt", "MISSING")])
        self.assertEqual(check["rows"][0]["detail"], "the manifest says %s, the file is %s"
                         % (sha("something else")[:12], sha(self.A)[:12]))
        self.assertEqual((check["rows"][0]["listed"], check["rows"][0]["actual"]), (sha("something else"), sha(self.A)))
        self.assertEqual(check["rows"][1]["detail"], "listed, but not in the release")
        self.assertEqual(check["rows"][2]["detail"], "points outside the release")
        self.assertEqual((check["problems"], check["not_listed"]), (3, ["extra.txt"]))

    def test_short_hash_matches_as_a_prefix_and_says_so(self):
        text = "%s  a.txt\n%s  b.txt\n" % (sha(self.A)[:16], sha(self.A)[:16])
        check = self.manifest({"a.txt": self.A, "b.txt": self.B, "SHA256SUMS.txt": text})
        self.assertEqual(self.statuses(check), [("a.txt", "SHORT"), ("b.txt", "MISMATCH")])
        self.assertEqual(check["rows"][0]["detail"], "matches, but only 16 of 64 characters are written")
        self.assertEqual(check["problems"], 1)

    def test_manifest_in_a_subfolder_and_paths_with_the_top_folder(self):
        files = {"dist/a.txt": self.A, "dist/SHA256SUMS.txt": "%s  a.txt\n" % sha(self.A), "b.txt": self.B}
        self.assertEqual(self.statuses(self.manifest(files, "dist/SHA256SUMS.txt")), [("a.txt", "ok")])
        path = self.release("pack-1.0.0.zip", {"a.txt": self.A, "SHA256SUMS.txt": "%s  pack-1.0.0/a.txt\n" % sha(self.A)})
        package = rd.Package(path)
        self.addCleanup(package.close)
        self.assertEqual(self.statuses(pro.check_manifest(package, "SHA256SUMS.txt")), [("pack-1.0.0/a.txt", "ok")])

    def test_single_file_sha256(self):
        check = self.manifest({"tool.zip": pack({"x": "1"}), "tool.zip.sha256": sha(pack({"x": "1"})) + "\n"},
                              "tool.zip.sha256")
        self.assertEqual(self.statuses(check), [("tool.zip", "ok")])

    def test_json_manifest_with_sizes(self):
        data = {"name": "bundle", "version": "1.0.0", "items": [
            {"zip": "a.txt", "judged_bytes": len(self.A), "judged_sha_prefix": sha(self.A), "record": "note"},
            {"zip": "b.txt", "judged_bytes": 999, "judged_sha_prefix": sha(self.B)},
            {"file": "c.txt", "sha256": "sha256:" + sha("wrong")},
            {"path": "d.txt", "hash": sha("d")}]}
        check = self.manifest({"a.txt": self.A, "b.txt": self.B, "c.txt": "c", "manifest.json": json.dumps(data)},
                              "manifest.json")
        self.assertEqual(self.statuses(check), [("a.txt", "ok"), ("b.txt", "SIZE"), ("c.txt", "MISMATCH"),
                                                ("d.txt", "MISSING")])
        self.assertEqual(check["rows"][1]["detail"],
                         "hash matches, but the manifest says 999 bytes and the file has 5")
        self.assertEqual((check["kind"], check["problems"], check["not_listed"]), ("json", 3, []))

    def test_json_mapping_of_names_to_hashes(self):
        data = {"files": {"a.txt": sha(self.A), "sub/b.txt": sha("no")}}
        check = self.manifest({"a.txt": self.A, "sub/b.txt": self.B, "manifest.json": json.dumps(data)}, "manifest.json")
        self.assertEqual(self.statuses(check), [("a.txt", "ok"), ("sub/b.txt", "MISMATCH")])

    def test_files_without_hashes_are_not_manifests(self):
        self.assertIsNone(self.manifest({"manifest.json": '{"name": "x", "version": "1.0.0"}'}, "manifest.json"))
        self.assertIsNone(self.manifest({"manifest.json": "{broken"}, "manifest.json"))
        self.assertIsNone(self.manifest({"SHA256SUMS.txt": "to be filled in\n"}))

    def test_verify_one_release(self):
        good = self.release("bundle-1.0.0.zip", {"a.zip": pack({"x": "1"}), "README.md": "# Bundle\n",
                                                 "SHA256SUMS.txt": "%s  a.zip\n" % sha(pack({"x": "1"}))})
        bad = self.release("bundle-1.0.1.zip", {"a.zip": pack({"x": "2"}),
                                                "SHA256SUMS.txt": "%s  a.zip\n" % sha(pack({"x": "1"}))})
        none = self.release("bundle-1.0.2.zip", {"a.zip": pack({"x": "2"})})
        code, out, err = self.cli("--verify", good)
        self.assertEqual((code, err), (0, ""))
        self.assertIn("Result: no manifest problem (1 listed file matches).", out)
        self.assertIn("not listed in it: README.md", out)
        code, out, _err = self.cli("--verify", bad)
        self.assertEqual(code, 1)
        self.assertIn("Result: 1 manifest problem.", out)
        code, out, _err = self.cli(none, "--verify")
        self.assertEqual(code, 1)
        self.assertIn("no manifest with hashes found", out)
        self.assertIn("Result: nothing was checked.", out)
        code, out, _err = self.cli("--verify", bad, "--format", "json")
        self.assertEqual(json.loads(out)["manifest_check"]["problems"], 1)
        code, _out, err = self.cli("--verify", os.path.join(self.tmp, "missing.zip"))
        self.assertEqual(code, 2)
        self.assertNotIn(self.tmp, err)

    def test_manifest_problem_alone_gives_exit_1(self):
        old = self.release("tool-1.0.0.zip", {"a.txt": "a", "CHANGELOG.md": "## 1.0.0\n"})
        new = self.release("tool-1.0.1.zip", {"a.txt": "b", "CHANGELOG.md": "## 1.0.1\n\n## 1.0.0\n",
                                              "SHA256SUMS.txt": "%s  a.txt\n" % sha("a")})
        code, out, _err = self.cli(old, new)
        self.assertEqual(code, 1)
        self.assertIn("Result: no version problem; 1 manifest problem; 3 of 3 files differ.", out)


class SafetyTest(Case):
    def test_no_temporary_files_and_releases_unchanged(self):
        old, new = self.sample()
        temp, cwd = os.path.join(self.tmp, "temp"), os.path.join(self.tmp, "cwd")
        os.mkdir(temp)
        os.mkdir(cwd)
        before = snapshot(os.path.join(self.tmp, "in"))
        env = dict(os.environ, TMP=temp, TEMP=temp, TMPDIR=temp, PYTHONDONTWRITEBYTECODE="1")
        for extra in ([], ["--format", "json"], ["--draft", "--date", "2026-11-14"],
                      ["--format", "html", "--out", "r.html"]):
            done = subprocess.run([sys.executable, PRO, old, new] + extra, cwd=cwd, env=env, capture_output=True)
            self.assertEqual(done.returncode, 1, done.stderr)
        self.assertEqual(os.listdir(temp), [])
        self.assertEqual(sorted(os.listdir(cwd)), ["CHANGELOG-draft.md", "r.html"])
        self.assertEqual(snapshot(os.path.join(self.tmp, "in")), before)

    def test_legacy_consoles_do_not_crash(self):
        old = self.folder(KOREAN + "-1.0.0", {KOREAN + ".txt": "a", "CHANGELOG.md": "## 1.0.0\n"})
        new = self.folder(KOREAN + "-1.0.1", {KOREAN + ".txt": "b", THAI + ".txt": "c", "CHANGELOG.md": "## 1.0.0\n",
                                              "SHA256SUMS.txt": "%s  %s.txt\n" % (sha("b"), KOREAN)})
        for encoding in ("cp949", "ascii"):
            env = dict(os.environ, PYTHONIOENCODING=encoding, PYTHONUTF8="0", PYTHONDONTWRITEBYTECODE="1")
            for extra in ([], ["--format", "json"], ["--draft", "--force"], ["--format", "html", "--out", "r.html",
                                                                             "--force"]):
                done = subprocess.run([sys.executable, PRO, old, new] + extra, cwd=self.work, env=env,
                                      capture_output=True)
                self.assertEqual(done.returncode, 1, (encoding, extra, done.stderr))
                self.assertEqual(done.stderr, b"")
                done.stdout.decode(encoding)
            done = subprocess.run([sys.executable, PRO, "--verify", new], cwd=self.work, env=env, capture_output=True)
            self.assertEqual((done.returncode, done.stderr), (0, b""))
        self.assertIn("- Changed `%s.txt`: 1 line added, 1 removed.\n" % KOREAN, read("CHANGELOG-draft.md", "r"))
        self.assertIn(THAI + ".txt", read("r.html", "r"))


if __name__ == "__main__":
    unittest.main()
