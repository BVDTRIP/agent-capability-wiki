from pathlib import Path


def parse_catalog_markdown(path, catalog_name):
    """Parse a 4-column Markdown pipe table catalog (Name | Path | Category | Description)."""
    file_path = Path(path)
    if not file_path.is_file():
        return []
    entries = []
    for raw_line in file_path.read_text(encoding="utf-8-sig", errors="replace").splitlines():
        line = raw_line.strip()
        if not line.startswith("|") or not line.endswith("|"):
            continue
        cells = [cell.strip() for cell in line[1:-1].split("|")]
        if len(cells) < 4:
            continue
        name, declared_path, category = cells[0], cells[1], cells[2]
        description = " | ".join(cells[3:]).strip()
        if not name or not declared_path:
            continue
        if name.casefold() in {"nome", "nome skill", "name"} or set(name.replace("-", "").replace(":", "").strip()) == set():
            continue
        if declared_path.startswith("---"):
            continue
        namespace, slash, short_name = name.partition("/")
        if not slash:
            namespace, short_name = "", name
        entries.append({
            "catalog": catalog_name,
            "catalog_name": name,
            "namespace": namespace,
            "short_name": short_name,
            "declared_path": declared_path,
            "category": category,
            "description": description,
        })
    return entries
