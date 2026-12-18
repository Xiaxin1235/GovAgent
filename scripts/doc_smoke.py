"""Check a GovAgent source distribution, including a downloaded source archive."""

from __future__ import annotations

import argparse
import hashlib
import json
import re
import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
MANIFEST = ROOT / "PUBLIC_SOURCE_MANIFEST.json"
PROVENANCE = {
    "GovAgent_1.1_tree_sha256": "a6d0dbb536e2a3278782e0e710c6dd48ed6aea901d0b3404b1ebe8d273657b92",
    "GovAgent_1.2_tree_sha256": "57e28aeaf71b9ca880fdeea5bedda02fb14f3fab75cacc3930f8f8cd9daa2406",
    "GovAgent_1.3_runtime_source_sha256": "5974e51c9c447151a940817705f42541663d04a10ea6689860b2119225b098b9",
    "EduTA_Fix9_frozen_source_fingerprint": "13a34b27f40357eb7bf07c34000f151b15c6f9e5877119c64be5dd1edbb910b5",
}
CORE = {
    "README.md",
    "govagent/runner.py",
    "govagent/analysis.py",
    "govagent/web.py",
    "apps/govagent/index.html",
    "docs/govagent-demo.png",
    "docs/EDUTA.md",
    "examples/questions.jsonl",
    "examples/verdicts.jsonl",
    "tests/r3/r3_cases.json",
    "run_app.py",
    "run_eduta.py",
    "scripts/doc_smoke.py",
    "evaluation/baselines/tool_calling_chart/tool_layer.py",
}


def check(condition, message):
    if not condition:
        raise ValueError(message)


def excluded(name):
    p = Path(name)
    return (
        name.startswith(("data/", "private/", "output/", ".venv/", "reports/"))
        or any(part.startswith(".env") for part in p.parts)
        or p.name.lower()
        in {"providers.json", "llm_config.json", "research_dataset.json", "geography_registry.json"}
        or p.suffix.lower()
        in {
            ".csv",
            ".tsv",
            ".log",
            ".sqlite",
            ".sqlite3",
            ".db",
            ".zip",
            ".xlsx",
            ".dpapi",
            ".key",
            ".pem",
            ".parquet",
            ".docx",
            ".pdf",
        }
        or (p.suffix.lower() == ".jsonl" and name not in CORE)
    )


def index():
    """Read exactly the staged Git blobs. Ignore unrelated local work and ignored files."""
    command = ["git", "-C", str(ROOT)]
    items = subprocess.check_output([*command, "ls-files", "--stage", "-z"]).split(b"\0")
    paths = {}
    for item in items:
        if not item:
            continue
        info, name = item.decode("utf-8").split("\t", 1)
        mode, oid, stage = info.split()
        if name == MANIFEST.name:
            continue
        check(stage == "0" and mode in {"100644", "100755"}, f"Unexpected index entry: {name}")
        check(not excluded(name), f"Remove private or generated file from index: {name}")
        paths[name] = oid
    check(CORE <= paths.keys(), "Stage the full source distribution first")
    data = subprocess.check_output(
        [*command, "cat-file", "--batch"], input=("\n".join(paths.values()) + "\n").encode("ascii")
    )
    hashes = {}
    offset = 0
    for name, oid in paths.items():
        end = data.index(b"\n", offset)
        actual, kind, size = data[offset:end].decode("ascii").split()
        check(oid == actual and kind == "blob", f"Unreadable blob: {name}")
        offset = end + 1
        hashes[name] = hashlib.sha256(data[offset : offset + int(size)]).hexdigest()
        offset += int(size) + 1
    return hashes


def build():
    hashes = index()
    metadata = {
        "project": "GovAgent",
        "default_method": "1.3",
        "paper_primary_method": "1.2",
        "research_sources": PROVENANCE,
        "scope": "Public adaptation. The SHA-256 map covers Git blobs except this manifest. Research identifiers above refer to the source snapshots before adaptation.",
        "sha256": dict(sorted(hashes.items())),
    }
    MANIFEST.write_text(
        json.dumps(metadata, indent=2, ensure_ascii=False) + "\n", encoding="utf-8", newline="\n"
    )


def verify():
    manifest = json.loads(MANIFEST.read_bytes())
    check(
        manifest["project"] == "GovAgent" and manifest["research_sources"] == PROVENANCE,
        "Unexpected source identifiers",
    )
    files = manifest["sha256"]
    check(CORE <= files.keys(), "Missing public source entries")
    count = 0
    for name, digest in files.items():
        p = ROOT / name
        check(p.resolve().is_relative_to(ROOT) and not excluded(name), f"Invalid entry: {name}")
        content = p.read_bytes()
        check(hashlib.sha256(content).hexdigest() == digest, f"SHA-256 mismatch: {name}")
        if p.suffix == ".py":
            compile(content, name, "exec")
        if p.suffix == ".json":
            json.loads(content)
        if p.suffix == ".jsonl":
            for line in content.splitlines():
                json.loads(line)
        if p.suffix == ".md":
            for href in re.findall(r"!?\[[^\]\n]*\]\(([^)\n ]+)\)", content.decode("utf-8")):
                if href.startswith(("https://", "http://", "#", "mailto:")):
                    continue
                linked = (p.parent / href.split("#")[0]).resolve()
                check(
                    linked.is_relative_to(ROOT) and linked.is_file(),
                    f"Missing local target in {name}: {href}",
                )
                check(
                    linked == MANIFEST or linked.relative_to(ROOT).as_posix() in files,
                    f"Unlisted target in {name}: {href}",
                )
                count += 1
    print(f"Verified {len(files)} public files and {count} local documentation links.")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--write-manifest",
        action="store_true",
        help="maintainers only: rebuild the public manifest from the reviewed Git index",
    )
    if parser.parse_args().write_manifest:
        build()
    verify()
