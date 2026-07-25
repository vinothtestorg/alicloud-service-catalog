#!/usr/bin/env python3
"""Catalog consistency guard — runs on every PR before Governance merges.

Closes the two-sources-of-truth gap: the `size` enum is authored in each module's
claim-schema.yaml overlay while the values it resolves to live in this repo's
sizing maps, so the two can silently drift and blow up at render time with a bare
KeyError. This asserts they agree, and that nothing sensitive ever lands here
(the repo is readable by every workflow the access policy admits).
"""
import json
import pathlib
import sys

import yaml

ROOT = pathlib.Path(__file__).resolve().parents[1]
CATALOG = ROOT / "catalog"
FORBIDDEN_SUFFIXES = (".tfstate", ".tfstate.backup", ".pem", ".key", ".p12", ".pfx")
FORBIDDEN_NAMES = ("credentials.tfrc.json", ".env", "terraform.tfvars")

errors: list[str] = []

matrix = yaml.safe_load((CATALOG / "template-matrix.yaml").read_text())["modules"]
schemas = sorted(CATALOG.glob("claim-schemas/*/*.json"))
if not schemas:
    errors.append("no claim schemas found under catalog/claim-schemas/")

for schema_file in schemas:
    s = json.loads(schema_file.read_text())
    mod = s["x-module"]["name"]
    ref = f"{mod}/{schema_file.stem}"

    if mod not in matrix:
        errors.append(f"{ref}: no template-matrix entry for '{mod}'")
        continue
    for key in ("module_source", "module_version", "template"):
        if not matrix[mod].get(key):
            errors.append(f"{ref}: template-matrix entry is missing '{key}'")

    enum = s["properties"].get("size", {}).get("enum")
    sizing_file = CATALOG / "sizing-maps" / f"{mod}.yaml"
    if enum is None:
        if sizing_file.exists():
            errors.append(f"{ref}: sizing map exists but the schema exposes no 'size'")
        continue
    if not sizing_file.exists():
        errors.append(f"{ref}: schema exposes 'size' but sizing-maps/{mod}.yaml is missing")
        continue
    sizes = yaml.safe_load(sizing_file.read_text())["sizes"]
    missing = [v for v in enum if v not in sizes]
    extra = [v for v in sizes if v not in enum]
    if missing:
        errors.append(f"{ref}: sizing map does not cover size(s) {missing}")
    if extra:
        errors.append(f"{ref}: sizing map defines size(s) {extra} the schema does not allow")
    shapes = {tuple(sorted(sizes[v])) for v in enum if v in sizes}
    if len(shapes) > 1:
        errors.append(f"{ref}: sizing map entries resolve to inconsistent key sets {shapes}")

for path in ROOT.rglob("*"):
    if not path.is_file() or ".git/" in str(path):
        continue
    if path.name in FORBIDDEN_NAMES or path.name.endswith(FORBIDDEN_SUFFIXES):
        errors.append(f"forbidden file in a broadly-readable repo: {path.relative_to(ROOT)}")

if errors:
    print("CATALOG GUARD FAILED:")
    for e in errors:
        print("  -", e)
    sys.exit(1)
print(f"catalog guard OK: {len(schemas)} claim schema(s), all sizes resolvable")
