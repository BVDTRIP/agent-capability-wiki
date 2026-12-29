import hashlib
import tempfile
import unittest
from pathlib import Path

from capwiki.core.client_adapters import inspect_file, read_instructions


class ActivationTests(unittest.TestCase):
    def test_digest_check_and_evidence(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "SKILL.md"
            content = b"# Sample instructions"
            path.write_bytes(content)
            record = {"path": str(path), "digest": hashlib.sha256(content).hexdigest()}
            self.assertEqual(inspect_file(record, "codex")["status"], "FILE_READABLE")
            self.assertEqual(inspect_file(record, "antigravity")["status"], "FILE_READABLE")
            self.assertEqual(inspect_file(record, "opencode")["status"], "FILE_READABLE")
            self.assertEqual(inspect_file(record, "claude-code")["status"], "FILE_READABLE")
            self.assertEqual(inspect_file(record, "unknown-client")["status"], "UNKNOWN")
            result = read_instructions(record, "codex")
            self.assertEqual(result["status"], "INSTRUCTIONS_READ")
            self.assertEqual(result["instructions"], content.decode())
            path.write_bytes(b"edited")
            self.assertEqual(read_instructions(record, "codex")["status"], "SOURCE_CHANGED")
            path.unlink()
            self.assertEqual(read_instructions(record, "codex")["status"], "MISSING")
