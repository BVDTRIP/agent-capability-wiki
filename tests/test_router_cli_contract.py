import json
import subprocess
import sys
import unittest
from pathlib import Path

VAULT = Path(__file__).resolve().parents[2]


class RouterCliContractTests(unittest.TestCase):
    def test_request_json_cli_contract_and_workflow(self):
        payload = {
            "requested": ["hyperframes", "mcp:fastsh"],
            "excluded": ["graphify"],
            "task": "montaggio video mp4 con hyperframes e color grade",
            "discover_additional": True,
            "client": "antigravity",
        }
        proc = subprocess.run(
            [sys.executable, "-m", "capwiki.core.router", "--request-json", json.dumps(payload)],
            cwd=VAULT,
            capture_output=True,
            text=True,
            check=False,
        )
        self.assertEqual(proc.returncode, 0, msg=proc.stderr)
        data = json.loads(proc.stdout)
        req_names = [r["requested"] for r in data["requested"]]
        self.assertEqual(req_names, ["hyperframes", "mcp:fastsh"])
        self.assertEqual(data["excluded"], ["graphify"])
        rec_names = [r["name"] for r in data["recommendations"]]
        self.assertNotIn("graphify", rec_names)
        self.assertIn("workflow", data)
        self.assertIn("steps", data["workflow"])
        self.assertTrue(len(data["workflow"]["steps"]) >= 3)


if __name__ == "__main__":
    unittest.main()
