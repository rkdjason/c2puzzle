from __future__ import annotations

import json
from pathlib import Path
import sys
import tempfile
import unittest


ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import sanitize_run


class SanitizeRunTests(unittest.TestCase):
    def test_nested_json_paths_are_removed(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            repo = root / "user" / "repository"
            repo.mkdir(parents=True)
            path = root / "record.json"
            nested = json.dumps({"public_file": str(repo / "public" / "board.txt")})
            path.write_text(json.dumps({"stdout": nested}), encoding="utf-8")

            sanitize, _ = sanitize_run.sanitizer(repo, root / "user")
            sanitize_run.rewrite_file(path, sanitize)

            document = json.loads(path.read_text(encoding="utf-8"))
            self.assertIn("<REPO_ROOT>", document["stdout"])
            self.assertNotIn(str(root), document["stdout"])

    def test_path_free_file_is_byte_identical(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            repo = root / "user" / "repository"
            repo.mkdir(parents=True)
            path = root / "statistics.json"
            original = b'{"trials":24,"groups":{"c":12}}\r\n'
            path.write_bytes(original)

            sanitize, _ = sanitize_run.sanitizer(repo, root / "user")
            sanitize_run.rewrite_file(path, sanitize)

            self.assertEqual(path.read_bytes(), original)


if __name__ == "__main__":
    unittest.main()
