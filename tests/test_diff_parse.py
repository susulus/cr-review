"""Tests for unified diff parsing."""

from __future__ import annotations

from cr_review.diff.parse import parse_unified_diff

MODIFIED_DIFF = """\
diff --git a/hello.py b/hello.py
index 3bd1fc8..ed89caa 100644
--- a/hello.py
+++ b/hello.py
@@ -1 +1,2 @@
-print("hello")
+import os
+print(os.getcwd())
"""

NEW_FILE_DIFF = """\
diff --git a/new.py b/new.py
new file mode 100644
index 0000000..abc1234
--- /dev/null
+++ b/new.py
@@ -0,0 +1,3 @@
+# New file
+def foo():
+    pass
"""

DELETED_FILE_DIFF = """\
diff --git a/old.py b/old.py
deleted file mode 100644
index abc1234..0000000
--- a/old.py
+++ /dev/null
@@ -1,2 +0,0 @@
-def bar():
-    pass
"""

RENAMED_FILE_DIFF = """\
diff --git a/old_name.py b/new_name.py
similarity index 90%
rename from old_name.py
rename to new_name.py
index abc1234..def5678 100644
--- a/old_name.py
+++ b/new_name.py
@@ -1 +1 @@
-def old():
+def new():
"""


def test_parse_modified_file() -> None:
    """Parse a simple modification diff."""
    entries = parse_unified_diff(
        MODIFIED_DIFF,
        {"hello.py": "import os\nprint(os.getcwd())\n"},
    )
    assert len(entries) == 1
    e = entries[0]
    assert e.filename == "hello.py"
    assert not e.new_file
    assert not e.renamed_file
    assert not e.deleted_file
    assert e.file_content == "import os\nprint(os.getcwd())\n"
    assert "diff --git" in e.diff


def test_parse_new_file() -> None:
    """Parse a new file diff."""
    entries = parse_unified_diff(
        NEW_FILE_DIFF,
        {"new.py": "# New file\ndef foo():\n    pass\n"},
    )
    assert len(entries) == 1
    e = entries[0]
    assert e.filename == "new.py"
    assert e.new_file
    assert not e.deleted_file
    assert not e.renamed_file


def test_parse_deleted_file() -> None:
    """Parse a deleted file diff — no file content expected."""
    entries = parse_unified_diff(DELETED_FILE_DIFF, {})
    assert len(entries) == 1
    e = entries[0]
    assert e.filename == "old.py"
    assert e.deleted_file
    assert not e.new_file
    assert e.file_content == ""


def test_parse_renamed_file() -> None:
    """Parse a renamed file diff."""
    entries = parse_unified_diff(
        RENAMED_FILE_DIFF,
        {"new_name.py": "def new():\n"},
    )
    assert len(entries) == 1
    e = entries[0]
    assert e.filename == "new_name.py"
    assert e.renamed_file
    assert not e.new_file
    assert not e.deleted_file


def test_parse_multiple_files() -> None:
    """Parse a diff containing multiple files."""
    combined = MODIFIED_DIFF + NEW_FILE_DIFF
    entries = parse_unified_diff(
        combined,
        {
            "hello.py": "import os\nprint(os.getcwd())\n",
            "new.py": "# New file\ndef foo():\n    pass\n",
        },
    )
    assert len(entries) == 2
    assert entries[0].filename == "hello.py"
    assert entries[1].filename == "new.py"


def test_parse_empty_diff() -> None:
    """Empty diff produces no entries."""
    assert parse_unified_diff("", {}) == []
    assert parse_unified_diff("  \n  ", {}) == []
