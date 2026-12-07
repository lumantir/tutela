import json
import tempfile
import unittest
from pathlib import Path

from tutela.journal import Journal, verify


class JournalTests(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        self.path = Path(self.dir.name) / "j.jsonl"

    def tearDown(self):
        self.dir.cleanup()

    def fill(self, n=3):
        j = Journal(self.path)
        for i in range(n):
            j.write(tool="fill", args={"pageId": 1, "uid": "u", "value": f"secret-{i}"}, decision="allow")

    def test_chain_is_intact(self):
        self.fill()
        ok, msg, n = verify(self.path)
        self.assertTrue(ok, msg)
        self.assertEqual(n, 3)

    def test_typed_text_is_never_stored(self):
        self.fill(1)
        raw = self.path.read_text(encoding="utf-8")
        self.assertNotIn("secret-0", raw)
        entry = json.loads(raw.splitlines()[0])
        self.assertEqual(entry["args"]["value"]["chars"], 8)
        self.assertEqual(len(entry["args"]["value"]["sha256"]), 64)

    def test_edit_is_detected(self):
        self.fill()
        lines = self.path.read_text(encoding="utf-8").splitlines()
        e = json.loads(lines[1])
        e["decision"] = "deny"
        lines[1] = json.dumps(e)
        self.path.write_text("\n".join(lines) + "\n", encoding="utf-8")
        ok, msg, _ = verify(self.path)
        self.assertFalse(ok)
        self.assertIn("edited", msg)

    def test_removal_is_detected(self):
        self.fill()
        lines = self.path.read_text(encoding="utf-8").splitlines()
        del lines[1]
        self.path.write_text("\n".join(lines) + "\n", encoding="utf-8")
        ok, msg, _ = verify(self.path)
        self.assertFalse(ok)
        self.assertIn("chain broken", msg)

    def test_reopening_continues_the_chain(self):
        self.fill(2)
        self.fill(2)
        ok, msg, n = verify(self.path)
        self.assertTrue(ok, msg)
        self.assertEqual(n, 4)


if __name__ == "__main__":
    unittest.main()
