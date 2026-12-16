"""Run the small public routing benchmark against one isolated catalog."""
import argparse
import json
import tempfile
from pathlib import Path
from unittest.mock import patch

from capwiki.cli.main import main as capwiki_cli
from capwiki.mcp.server import read_skill, search_skills

DATA = Path(__file__).with_name("routing-cases.json")
MARKER_PREFIX = "CAPWIKI_DEMO_SKILL_BODY_"


def run() -> dict:
    data = json.loads(DATA.read_text(encoding="utf-8"))
    catalog = data["catalog"]
    markers = {name: f"{MARKER_PREFIX}{i}_END" for i, name in enumerate(catalog)}
    rows = []
    selected = None

    with tempfile.TemporaryDirectory(prefix="capwiki-routing-demo-") as directory:
        root = Path(directory)
        home, instance = root / "home", root / "instance"
        for name, description in catalog.items():
            skill = home / ".codex" / "skills" / name / "SKILL.md"
            skill.parent.mkdir(parents=True)
            skill.write_text(
                f"---\nname: {name}\ndescription: {description}\n---\n\n"
                f"{markers[name]}\n\nWork on a public example and record the observed result.\n",
                encoding="utf-8",
            )

        if capwiki_cli(["--instance", str(instance), "init", "--yes", "--home", str(home)]):
            raise RuntimeError("Could not initialize the demo catalog")

        with patch("capwiki.mcp.server.VAULT", instance):
            for query, context, expected in data["cases"]:
                response = search_skills(query=query, context=context, client="codex", scope="task")
                result = response.structured_content
                if MARKER_PREFIX in str(response):
                    raise RuntimeError("Discovery returned one or more full skill bodies")
                items = result["run"]["items"]
                names = [item["name"] for item in items]
                if not set(names) <= catalog.keys():
                    raise RuntimeError("Discovery escaped the synthetic fixture")
                rows.append(dict(query=query, context=context, expected=expected, returned=names))
                if expected and selected is None:
                    selected = next(((item["canonicalId"], expected) for item in items if item["name"] == expected), None)

            if selected is None:
                raise RuntimeError("No matching candidate available to verify the read path")
            canonical_id, name = selected
            read_result = str(read_skill(canonical_id, client="codex"))
            if markers[name] not in read_result or any(
                marker in read_result for other, marker in markers.items() if other != name
            ):
                raise RuntimeError("Read did not return exactly the selected skill body")

    positives = [row for row in rows if row["expected"] is not None]
    negatives = [row for row in rows if row["expected"] is None]
    return {
        "catalog_size": len(catalog),
        "positive_cases": len(positives),
        "top_1": sum(row["returned"][:1] == [row["expected"]] for row in positives),
        "top_3": sum(row["expected"] in row["returned"][:3] for row in positives),
        "negative_cases": len(negatives),
        "correct_abstentions": sum(not row["returned"] for row in negatives),
        "discovery_includes_skill_bodies": False,
        "read_returns_only_selected_skill_body": True,
        "results": rows,
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.parse_args()
    print(json.dumps(run(), ensure_ascii=True, indent=2))


if __name__ == "__main__":
    main()
