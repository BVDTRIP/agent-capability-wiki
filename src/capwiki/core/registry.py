import hashlib
import os
import re
import sqlite3
from contextlib import nullcontext
from pathlib import Path

import yaml

from capwiki.core.catalog_parser import parse_catalog_markdown
from capwiki.core.source_policy_superpowers import excluded_identifier, excluded_link, excluded_path, excluded_record
from capwiki.core.source_policy import is_reparse_point


def normalized(value):
    return re.sub(r"[\s_-]+", "-", value.strip().casefold())


def classify_error(error):
    text = str(error).casefold()
    if "missing yaml header" in text or "unterminated yaml header" in text:
        return "YAML_MISSING"
    if "invalid name" in text:
        return "NAME_MISSING"
    if "root unavailable" in text:
        return "ROOT_UNAVAILABLE"
    if "broken" in text or "cannot find the path" in text or "no such file" in text:
        return "BROKEN_LINK"
    if "yaml" in text or "mapping" in text or "scanner" in text or "parser" in text:
        return "YAML_INVALID"
    if "permission" in text or "access is denied" in text or "unicode" in text:
        return "UNREADABLE"
    return "SCAN_ERROR"


def metadata(content):
    lines = content.decode("utf-8-sig").splitlines()
    if not lines or lines[0] != "---":
        raise ValueError("missing YAML header")
    try:
        end = lines.index("---", 1)
    except ValueError:
        raise ValueError("unterminated YAML header") from None
    data = yaml.safe_load("\n".join(lines[1:end]))
    if not isinstance(data, dict) or not isinstance(data.get("name"), str) or not data["name"].strip():
        raise ValueError("invalid name")
    desc = data.get("description", "")
    return data["name"].strip(), desc if isinstance(desc, str) else ""


def marketplace(record):
    if record["source"] != "plugin_cache" or not record["plugin"]:
        return ""
    parts = Path(record["path"]).parts
    for i in range(3, len(parts) - 1):
        if parts[i - 2:i + 1] == (record["plugin"], record["version"], "skills"):
            return parts[i - 3]
    return ""


def _is_junction(path):
    try:
        return is_reparse_point(path)
    except FileNotFoundError:
        return False


def _is_within_authorized(target, authorized_bases):
    try:
        resolved = target.resolve(strict=True)
    except OSError:
        return False
    for base in authorized_bases:
        try:
            resolved.relative_to(base)
            return True
        except ValueError:
            continue
    return False


SOURCE_PRIORITY = {
    "antigravity_active": 10,
    "antigravity_plugins": 15,
    "antigravity_builtin_plugins": 17,
    "antigravity_builtin": 18,
    "antigravity_warm": 20,
    "shared_warm": 30,
    "opencode_warm": 40,
    "claude_code_warm": 45,
    "codex_warm": 50,
    "plugin_cache": 60,
    "cold": 70,
    "cold_index": 80,
    "awesome_index": 85,
    "cold_mirror": 90,
}


def configure_sqlite_connection(conn, *, busy_timeout_ms=30000):
    conn.execute(f"PRAGMA busy_timeout={int(busy_timeout_ms)}")
    try:
        conn.execute("PRAGMA journal_mode=WAL")
    except sqlite3.OperationalError:
        pass
    try:
        conn.execute("PRAGMA synchronous=NORMAL")
    except sqlite3.OperationalError:
        pass
    return conn


class Registry:
    def __init__(self, path=":memory:", *, policy=None):
        self.policy = policy
        self.db = configure_sqlite_connection(sqlite3.connect(path, timeout=30.0))
        self.db.row_factory = sqlite3.Row
        self.db.executescript("""
        CREATE TABLE IF NOT EXISTS skills(
            name TEXT, key TEXT, description TEXT, source TEXT,
            plugin TEXT, version TEXT, path TEXT PRIMARY KEY,
            digest TEXT, modified INTEGER, size INTEGER,
            compliance TEXT DEFAULT 'STANDARD'
        );
        CREATE INDEX IF NOT EXISTS exact_key ON skills(key);
        CREATE TABLE IF NOT EXISTS diagnostics(path TEXT, error TEXT, cause TEXT DEFAULT 'SCAN_ERROR');
        CREATE TABLE IF NOT EXISTS catalog_entries(
            catalog TEXT,
            catalog_name TEXT,
            key TEXT,
            namespace TEXT,
            short_name TEXT,
            category TEXT,
            description TEXT,
            declared_path TEXT,
            resolved_path TEXT,
            status TEXT,
            compliance TEXT,
            PRIMARY KEY(catalog, catalog_name, declared_path)
        );
        CREATE INDEX IF NOT EXISTS catalog_key ON catalog_entries(key);
        CREATE TABLE IF NOT EXISTS aliases(
            alias_key TEXT,
            target_path TEXT,
            catalog TEXT,
            alias_name TEXT,
            PRIMARY KEY(alias_key, target_path)
        );
        CREATE INDEX IF NOT EXISTS idx_alias_key ON aliases(alias_key);
        """)
        self._ensure_columns()
        self.reused = 0

    def _ensure_columns(self):
        skill_cols = {row["name"] for row in self.db.execute("PRAGMA table_info(skills)")}
        if "compliance" not in skill_cols:
            self.db.execute("ALTER TABLE skills ADD COLUMN compliance TEXT DEFAULT 'STANDARD'")
        diag_cols = {row["name"] for row in self.db.execute("PRAGMA table_info(diagnostics)")}
        if "cause" not in diag_cols:
            self.db.execute("ALTER TABLE diagnostics ADD COLUMN cause TEXT DEFAULT 'SCAN_ERROR'")

    def close(self):
        self.db.close()

    @property
    def errors(self):
        return [dict(row) for row in self.db.execute("SELECT * FROM diagnostics")]

    def diagnostic_summary(self):
        rows = self.db.execute("SELECT cause, COUNT(*) AS n FROM diagnostics GROUP BY cause ORDER BY n DESC")
        return {row["cause"]: row["n"] for row in rows}

    def scan(self, roots, *, strict=False, policy=None, transaction=True):
        records, errors = [], []
        self.reused = 0
        authorized_bases = []
        for _, root in roots:
            try:
                authorized_bases.append(Path(root).resolve())
            except OSError:
                pass
        self._authorized_bases = list(authorized_bases)

        def unavailable(path, error, cause=None):
            if strict:
                raise OSError(f"{path}: {error}")
            errors.append((str(path), str(error), cause or classify_error(error)))

        with self.db if transaction else nullcontext():
            # A caller may own one transaction spanning scan and catalog ingestion.
            if transaction:
                self.db.execute("BEGIN IMMEDIATE")
            previous = {row["path"]: row for row in self.db.execute("SELECT * FROM skills")}
            for source, root in roots:
                root = Path(root).absolute()
                if policy is not None:
                    if policy.matching_root(root) is None:
                        continue
                    state = policy.root_status(root)
                    if state != "available":
                        unavailable(root, f"root unavailable ({state})", "ROOT_UNAVAILABLE")
                        continue
                if not root.is_dir():
                    unavailable(root, "root unavailable", "ROOT_UNAVAILABLE")
                    continue
                visited_dirs = set()
                try:
                    visited_dirs.add(str(root.resolve()).casefold())
                except OSError:
                    pass
                stack = [root]
                while stack:
                    folder = stack.pop()
                    try:
                        entries = sorted(os.scandir(folder), key=lambda e: e.name)
                    except OSError as exc:
                        unavailable(folder, exc)
                        continue
                    subfolders = []
                    skill_file = None
                    for entry in entries:
                        epath = Path(entry.path)
                        if policy is not None and policy.matching_root(epath) is None:
                            continue
                        if os.path.normcase(entry.name) == os.path.normcase("SKILL.md") and entry.is_file():
                            skill_file = Path(entry.path)
                            continue
                        if entry.name in {".git", "node_modules", ".venv", "__pycache__"}:
                            continue
                        if "plugin" in source and (entry.name.startswith(".") or entry.name.casefold() == "packaging"):
                            continue
                        is_link = entry.is_symlink() or _is_junction(epath)
                        if is_link:
                            if policy is not None and policy.status(epath) != "available":
                                errors.append((str(epath), "unauthorized or unavailable link", "OUTSIDE_BOUNDARY"))
                                continue
                            if not epath.exists():
                                unavailable(epath, "broken junction or symlink", "BROKEN_LINK")
                                continue
                            if not epath.is_dir():
                                continue
                            if not _is_within_authorized(epath, authorized_bases):
                                unavailable(epath, "link target outside authorized roots", "OUTSIDE_BOUNDARY")
                                continue
                            real_key = str(epath.resolve()).casefold()
                            if real_key in visited_dirs:
                                continue
                            visited_dirs.add(real_key)
                            subfolders.append(epath)
                        elif entry.is_dir(follow_symlinks=False):
                            try:
                                real_key = str(epath.resolve()).casefold()
                            except OSError:
                                real_key = str(epath).casefold()
                            if real_key in visited_dirs:
                                continue
                            visited_dirs.add(real_key)
                            subfolders.append(epath)
                    stack.extend(reversed(subfolders))
                    if skill_file is None:
                        continue
                    path = skill_file
                    if excluded_link(path):
                        continue
                    if policy is not None:
                        state = policy.status(path)
                        if state in {"unsafe", "revoked"}:
                            errors.append((str(path), "unauthorized skill path", "OUTSIDE_BOUNDARY"))
                            continue
                        if state != "available":
                            unavailable(path, "skill unavailable during scan")
                            continue
                    if path.is_symlink() and not _is_within_authorized(path, authorized_bases):
                        unavailable(path, "skill symlink target outside authorized roots", "OUTSIDE_BOUNDARY")
                        continue
                    rel = path.relative_to(root).parts
                    plugin, version = (
                        (rel[1], rel[2])
                        if source == "plugin_cache" and len(rel) >= 6 and rel[3] == "skills"
                        else ("", "")
                    )
                    if excluded_identifier(f"plugin:{plugin}"):
                        continue
                    try:
                        before = path.stat()
                        with path.open("rb") as fh:
                            content = fh.read(1_048_576)
                        after = path.stat()
                        if (before.st_mtime_ns, before.st_size) != (after.st_mtime_ns, after.st_size):
                            raise OSError("source changed during scan")
                        digest = hashlib.sha256(content).hexdigest()
                        old = previous.get(str(path))
                        if old and (old["source"], old["plugin"], old["version"], old["digest"]) == (
                            source, plugin, version, digest
                        ) and old["compliance"] == "STANDARD":
                            records.append((
                                old["name"], old["key"], old["description"], old["source"],
                                old["plugin"], old["version"], old["path"], old["digest"],
                                before.st_mtime_ns, before.st_size, old["compliance"],
                            ))
                            self.reused += 1
                            continue
                        name, desc = metadata(content)
                        records.append((
                            name, normalized(name), desc, source, plugin, version, str(path),
                            digest, before.st_mtime_ns, before.st_size, "STANDARD",
                        ))
                    except OSError as exc:
                        unavailable(path, exc)
                    except (UnicodeError, ValueError, yaml.YAMLError) as exc:
                        errors.append((str(path), str(exc), classify_error(exc)))
            self.db.execute("DELETE FROM diagnostics")
            self.db.executemany("INSERT INTO diagnostics(path, error, cause) VALUES (?, ?, ?)", errors)
            self.db.execute("DELETE FROM skills WHERE compliance='STANDARD'")
            self.db.executemany(
                "INSERT OR REPLACE INTO skills VALUES (?,?,?,?,?,?,?,?,?,?,?)", records
            )

    def ingest_catalogs(self, catalogs, *, authorized_bases=None, policy=None, strict=False, transaction=True):
        """Ingest Markdown catalogs (INDEX.md, AWESOME_INDEX.md) with 100% representation."""
        summary = {}
        allowed_bases = list(authorized_bases) if authorized_bases is not None else list(getattr(self, "_authorized_bases", []))
        for _, catalog_path in catalogs:
            # A catalog is a data source, not a grant to read its parent directory.
            if policy is not None:
                continue
            try:
                p = Path(catalog_path).resolve().parent
                if p not in allowed_bases:
                    allowed_bases.append(p)
            except OSError:
                pass
        with self.db if transaction else nullcontext():
            if transaction:
                self.db.execute("BEGIN IMMEDIATE")
            self.db.execute("DELETE FROM catalog_entries")
            self.db.execute("DELETE FROM aliases")
            self.db.execute("DELETE FROM skills WHERE compliance='LEGACY_NON_STANDARD'")

            existing_by_path = {
                str(Path(row["path"]).absolute()).casefold(): dict(row)
                for row in self.db.execute("SELECT * FROM skills") if not excluded_record(dict(row))
            }
            existing_by_real = {}
            for row in existing_by_path.values():
                try:
                    existing_by_real[str(Path(row["path"]).resolve()).casefold()] = row
                except OSError:
                    pass

            cat_rows = []
            alias_rows = []
            legacy_skills = []

            for catalog_name, catalog_path in catalogs:
                if strict and not Path(catalog_path).is_file():
                    raise OSError("catalog unavailable")
                parsed = parse_catalog_markdown(catalog_path, catalog_name)
                counts = {"total": len(parsed), "available": 0, "legacy_non_standard": 0, "missing": 0, "broken_link": 0, "outside_boundary": 0}
                for item in parsed:
                    declared = Path(item["declared_path"])
                    if policy is not None and not declared.is_absolute():
                        declared = Path(catalog_path).parent / declared
                    declared = declared.absolute() if policy is not None else declared
                    if excluded_link(declared):
                        continue
                    declared_str = str(declared)
                    key = normalized(item["catalog_name"])
                    short_key = normalized(item["short_name"])
                    status = "MISSING"
                    compliance = "MISSING"
                    resolved_str = ""
                    target_skill_path = ""

                    denied = policy is not None and policy.status(declared) in {"revoked", "unsafe"}
                    matched = None if denied else existing_by_path.get(str(declared.absolute()).casefold())
                    if not denied and matched is None and declared.is_file():
                        try:
                            resolved_str = str(declared.resolve())
                            matched = existing_by_real.get(resolved_str.casefold())
                        except OSError:
                            resolved_str = ""

                    if denied:
                        status = compliance = "OUTSIDE_BOUNDARY"
                        counts["outside_boundary"] += 1
                    elif matched is not None:
                        status = "AVAILABLE"
                        compliance = matched.get("compliance") or "STANDARD"
                        resolved_str = resolved_str or matched["path"]
                        target_skill_path = matched["path"]
                        counts["available"] += 1
                    elif declared.is_file():
                        if allowed_bases and not _is_within_authorized(declared, allowed_bases):
                            status = "OUTSIDE_BOUNDARY"
                            compliance = "OUTSIDE_BOUNDARY"
                            counts["outside_boundary"] += 1
                        else:
                            # File exists on disk but failed standard YAML scan -> register as LEGACY_NON_STANDARD
                            try:
                                st = declared.stat()
                                content = declared.read_bytes()
                                digest = hashlib.sha256(content).hexdigest()
                                try:
                                    resolved_str = str(declared.resolve())
                                except OSError:
                                    resolved_str = declared_str
                                try:
                                    name, desc = metadata(content)
                                    compliance = "STANDARD"
                                    status = "AVAILABLE"
                                    counts["available"] += 1
                                except Exception:
                                    name = item["short_name"]
                                    desc = item["description"]
                                    compliance = "LEGACY_NON_STANDARD"
                                    status = "LEGACY_NON_STANDARD"
                                    counts["legacy_non_standard"] += 1
                                target_skill_path = declared_str
                                legacy_skills.append((
                                    name, normalized(name), desc, catalog_name, "", "",
                                    declared_str, digest, st.st_mtime_ns, st.st_size, compliance,
                                ))
                                existing_by_path[str(declared.absolute()).casefold()] = {
                                    "path": declared_str, "compliance": compliance
                                }
                            except OSError:
                                status = "BROKEN_LINK"
                                compliance = "BROKEN_LINK"
                                counts["broken_link"] += 1
                    elif declared.is_symlink() or _is_junction(declared.parent):
                        status = "BROKEN_LINK"
                        compliance = "BROKEN_LINK"
                        counts["broken_link"] += 1
                    else:
                        status = "MISSING"
                        compliance = "MISSING"
                        counts["missing"] += 1

                    cat_rows.append((
                        catalog_name, item["catalog_name"], key, item["namespace"],
                        item["short_name"], item["category"], item["description"],
                        declared_str, resolved_str, status, compliance,
                    ))
                    if target_skill_path:
                        for ak, aname in {
                            (key, item["catalog_name"]),
                            (short_key, item["short_name"]),
                        }:
                            if ak:
                                alias_rows.append((ak, target_skill_path, catalog_name, aname))

                summary[catalog_name] = counts

            self.db.executemany(
                "INSERT OR IGNORE INTO skills VALUES (?,?,?,?,?,?,?,?,?,?,?)", legacy_skills
            )
            self.db.executemany(
                "INSERT OR REPLACE INTO catalog_entries VALUES (?,?,?,?,?,?,?,?,?,?,?)", cat_rows
            )
            self.db.executemany(
                "INSERT OR IGNORE INTO aliases VALUES (?,?,?,?)", alias_rows
            )
        return summary

    def catalog_coverage(self):
        rows = self.db.execute(
            "SELECT catalog, status, COUNT(*) AS n FROM catalog_entries GROUP BY catalog, status"
        )
        cov = {}
        for row in rows:
            cat = cov.setdefault(row["catalog"], {"total": 0})
            cat[row["status"].lower()] = row["n"]
            cat["total"] += row["n"]
        return cov

    def available_path(self, path):
        return (self.policy is None or self.policy.status(path) == "available") and Path(path).is_file() and not excluded_path(path)

    def resolve(self, requested):
        results = []
        for raw in requested:
            if excluded_identifier(raw):
                results.append({"requested": raw, "status": "NOT_FOUND", "matches": []})
                continue
            namespace, sep, name = raw.partition(":")
            if not sep:
                name, namespace = namespace, ""
            plugin, _, version = namespace.partition("@")
            market, slash, qualified_plugin = plugin.partition("/")
            if slash:
                plugin = qualified_plugin
            else:
                market = ""
            norm_key = normalized(name)
            rows = [
                dict(row) for row in self.db.execute(
                    "SELECT * FROM skills WHERE key=? ORDER BY plugin DESC, source, path",
                    (norm_key,),
                ) if not excluded_record(dict(row)) and not excluded_link(row["path"]) and self.available_path(row["path"])
            ]
            # Fallback to catalog aliases (strict: never strip an explicit namespace)
            if not rows:
                alias_paths = [
                    r["target_path"] for r in self.db.execute(
                        "SELECT DISTINCT target_path FROM aliases WHERE alias_key=?",
                        (norm_key,),
                    )
                ]
                if alias_paths:
                    placeholders = ",".join("?" for _ in alias_paths)
                    rows = [
                        dict(row) for row in self.db.execute(
                            f"SELECT * FROM skills WHERE path IN ({placeholders}) ORDER BY plugin DESC, source, path",
                            alias_paths,
                        ) if not excluded_record(dict(row)) and not excluded_link(row["path"]) and self.available_path(row["path"])
                    ]
            for row in rows:
                row["marketplace"] = marketplace(row)
                row.setdefault("compliance", "STANDARD")
            matches = []
            for row in rows:
                if market and normalized(market) != normalized(row["marketplace"]):
                    continue
                if plugin and normalized(plugin) != normalized(row["plugin"]):
                    continue
                if version and version != row["version"]:
                    continue
                mirrors = [
                    other for other in rows
                    if other["digest"] == row["digest"] and
                    (not other["plugin"] or
                     (other["marketplace"], other["plugin"], other["version"]) ==
                     (row["marketplace"], row["plugin"], row["version"]))
                ]
                if not row["plugin"] and any(
                    other["plugin"] and other["digest"] == row["digest"] for other in rows
                ):
                    continue
                if mirrors[0]["path"] != row["path"]:
                    continue
                identity = [normalized(row["plugin"]), row["key"], row["version"]]
                if not row["plugin"] and len({other["digest"] for other in rows if not other["plugin"]}) > 1:
                    identity.append(row["path"])
                row["identity"] = hashlib.sha256(repr(identity).encode()).hexdigest()
                variant = [row["identity"], row["marketplace"], row["digest"]]
                row["variant_id"] = hashlib.sha256(repr(variant).encode()).hexdigest()
                row["locations"] = [other["path"] for other in mirrors]
                row["enablement"] = "UNKNOWN"
                matches.append(row)

            if matches:
                status = "FOUND" if len(matches) == 1 else "AMBIGUOUS"
            else:
                missing_row = self.db.execute(
                    "SELECT status FROM catalog_entries WHERE key=? AND status IN ('MISSING', 'BROKEN_LINK', 'OUTSIDE_BOUNDARY') LIMIT 1",
                    (norm_key,),
                ).fetchone()
                status = missing_row["status"] if missing_row else "NOT_FOUND"

            results.append({
                "requested": raw,
                "status": status,
                "matches": matches,
            })
        return results

    def counts(self):
        return [dict(row) for row in self.db.execute(
            "SELECT source, count(*) AS files, count(DISTINCT key) AS names FROM skills GROUP BY source"
        )]
