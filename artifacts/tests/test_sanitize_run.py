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

    def test_wsl_mount_paths_are_removed(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            repo = root / "user" / "repository"
            repo.mkdir(parents=True)
            resolved = repo.resolve()
            drive = resolved.drive.rstrip(":").lower()
            suffix = resolved.as_posix().split(":", 1)[1]
            wsl_repo = f"/mnt/{drive}{suffix}"

            sanitize, _ = sanitize_run.sanitizer(repo, root / "user")
            rewritten = sanitize(f"{wsl_repo}/verification/build/program")

            self.assertEqual(
                rewritten, "<REPO_ROOT>/verification/build/program")
            self.assertNotIn("/mnt/", rewritten)

    def test_generated_asan_binaries_are_omitted(self):
        with tempfile.TemporaryDirectory() as temporary:
            target = Path(temporary)
            build = target / "verification" / "build" / "case-01"
            build.mkdir(parents=True)
            (build / "program").write_bytes(b"generated executable")
            (build / "build.json").write_text("{}", encoding="utf-8")
            unrelated = target / "prepared_inputs" / "program"
            unrelated.parent.mkdir()
            unrelated.write_text("source fixture", encoding="utf-8")

            omitted = sanitize_run.omit_generated_binaries(target)

            self.assertEqual(
                omitted, ["verification/build/case-01/program"])
            self.assertFalse((build / "program").exists())
            self.assertTrue((build / "build.json").exists())
            self.assertTrue(unrelated.exists())


if __name__ == "__main__":
    unittest.main()
