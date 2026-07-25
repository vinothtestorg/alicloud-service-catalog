#!/usr/bin/env python3
"""Rebuild index.json — the single BU-facing menu of available claims."""
import json
import pathlib

import yaml

root = pathlib.Path(__file__).resolve().parents[1] / "catalog"
matrix = yaml.safe_load((root / "template-matrix.yaml").read_text())["modules"]

pins_file = root / "platform-pins.yaml"
pins = {}
if pins_file.exists():
    pins = yaml.safe_load(pins_file.read_text()).get("pins") or {}

index = {"claims": []}
for schema_file in sorted(root.glob("claim-schemas/*/*.json")):
    s = json.loads(schema_file.read_text())
    mod = s["x-module"]["name"]
    entry = {
        "type": mod,
        "claimSchema": f"{mod}/{schema_file.stem}",
        "schema_path": str(schema_file.relative_to(root.parent)),
        "module_version": matrix.get(mod, {}).get("module_version"),
        "required": [r for r in s["required"] if r not in ("type", "claimSchema")],
        "optional": [
            p
            for p in s["properties"]
            if p not in s["required"] and p not in ("type", "claimSchema")
        ],
    }
    sizes = s["properties"].get("size", {}).get("enum")
    if sizes:
        entry["sizes"] = sizes
    # Advertised so a BU can see what is fixed for them, and why their manifest
    # cannot set it.
    if mod in pins:
        entry["platform_pinned"] = sorted(pins[mod])
    index["claims"].append(entry)

(root.parent / "index.json").write_text(json.dumps(index, indent=2) + "\n")
print("index rebuilt:", [c["claimSchema"] for c in index["claims"]])
