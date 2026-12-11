#!/usr/bin/env python3
"""Build two releases of a made-up product, "Acme Notes", to try Release Diff on.

    python make_sample.py            writes sample-out/acme-notes-1.0.0.zip and acme-notes-1.0.1.zip

What is wrong with 1.0.1, on purpose:
  - notes.py changed, but its __version__ still says 1.0.0
  - CHANGELOG.md was left out of the ZIP
  - SHA256SUMS.txt was not rebuilt, so it still holds the old hash of notes.py
  - templates.zip (a ZIP inside the package) is byte for byte the same as before

Everything here is invented. The same bytes are written every time.
"""
from __future__ import annotations

import hashlib
import io
import os
import sys
import zipfile

STAMP = (2026, 11, 13, 9, 0, 0)

README = """# Acme Notes

A tiny note keeper for the command line. Made up for this sample.

    python notes.py add "call the printer"
    python notes.py list
"""

LICENSE = """Acme Notes sample licence

This is placeholder text for a made-up product. It grants nothing and limits nothing.
"""

CHANGELOG = """# Changelog

## 1.0.0 - 2026-10-01

- First release: `add` and `list`.
"""

NOTES_OLD = '''"""Acme Notes - keep short notes in a text file."""
import sys

@@VERSION@@ = "1.0.0"
STORE = "notes.txt"


def add_note(text):
    with open(STORE, "a", encoding="utf-8") as handle:
        handle.write(text.strip() + "\\n")


def list_notes():
    try:
        with open(STORE, encoding="utf-8") as handle:
            return [line.rstrip("\\n") for line in handle]
    except FileNotFoundError:
        return []


if __name__ == "__main__":
    if sys.argv[1:2] == ["add"]:
        add_note(" ".join(sys.argv[2:]))
    else:
        print("\\n".join(list_notes()))
'''

NOTES_NEW = NOTES_OLD.replace('''

if __name__ == "__main__":
    if sys.argv[1:2] == ["add"]:
        add_note(" ".join(sys.argv[2:]))
''', '''

def export_notes(path):
    """Write every note to another file, numbered."""
    with open(path, "w", encoding="utf-8") as handle:
        for number, note in enumerate(list_notes(), 1):
            handle.write("%d. %s\\n" % (number, note))


if __name__ == "__main__":
    if sys.argv[1:2] == ["add"]:
        add_note(" ".join(sys.argv[2:]))
    elif sys.argv[1:2] == ["export"]:
        export_notes(sys.argv[2])
''')

# The sample's own version line is put in here, so that a tool reading version strings does not
# take it for the version of this file.
NOTES_OLD = NOTES_OLD.replace("@@VERSION@@", "__version__")
NOTES_NEW = NOTES_NEW.replace("@@VERSION@@", "__version__")

TEMPLATES = {
    "templates/daily.md": "# Daily note\n\n- Done today:\n- Next:\n",
    "templates/weekly.md": "# Weekly note\n\n- Shipped:\n- Stuck on:\n- Next week:\n",
}


def pack(files):
    """A ZIP with fixed dates, so the same input always gives the same bytes."""
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as archive:
        for name in sorted(files):
            info = zipfile.ZipInfo(name, STAMP)
            info.compress_type = zipfile.ZIP_DEFLATED
            info.external_attr = 0o644 << 16
            data = files[name]
            archive.writestr(info, data if isinstance(data, bytes) else data.encode("utf-8"))
    return buffer.getvalue()


def sha(data):
    return hashlib.sha256(data if isinstance(data, bytes) else data.encode("utf-8")).hexdigest()


def releases():
    templates = pack(TEMPLATES)
    sums = "%s  notes.py\n%s  templates.zip\n" % (sha(NOTES_OLD), sha(templates))
    old = {"README.md": README, "LICENSE": LICENSE, "CHANGELOG.md": CHANGELOG, "notes.py": NOTES_OLD,
           "templates.zip": templates, "SHA256SUMS.txt": sums}
    new = dict(old, **{"notes.py": NOTES_NEW})
    del new["CHANGELOG.md"]
    return {"acme-notes-1.0.0": old, "acme-notes-1.0.1": new}


def main(argv=None):
    argv = sys.argv[1:] if argv is None else argv
    out = argv[0] if argv else "sample-out"
    os.makedirs(out, exist_ok=True)
    for name, files in releases().items():
        data = pack({name + "/" + path: content for path, content in files.items()})
        path = os.path.join(out, name + ".zip")
        with open(path, "wb") as handle:
            handle.write(data)
        print("wrote %s/%s.zip  (%d bytes)" % (os.path.basename(os.path.normpath(out)), name, len(data)))
    print("Try:  python releasediff.py %s/acme-notes-1.0.0.zip %s/acme-notes-1.0.1.zip"
          % (os.path.basename(os.path.normpath(out)), os.path.basename(os.path.normpath(out))))
    return 0


if __name__ == "__main__":
    sys.exit(main())
