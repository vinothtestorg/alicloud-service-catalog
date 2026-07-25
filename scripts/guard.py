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

# --- checks specific to repos that publish more than one claimable unit ---------
# A module repo publishes ONE version per tag; `//modules/<name>` selects a
# directory inside that single release. So every claim sourced from the same repo
# MUST pin the same version, and each claim's source must end with the subpath its
# schema was built from. Neither is enforceable by JSON Schema.
subpaths = {}
for schema_file in schemas:
    s = json.loads(schema_file.read_text())
    xm = s["x-module"]
    subpaths[xm["name"]] = xm.get("registry_subpath", "")

by_repo: dict[str, list[tuple[str, str]]] = {}
for mod, entry in matrix.items():
    source = entry.get("module_source", "")
    repo, _, sub = source.partition("//")
    by_repo.setdefault(repo, []).append((mod, entry.get("module_version", "")))

    if mod in subpaths:
        want = subpaths[mod]
        if sub != want:
            errors.append(
                f"{mod}: module_source subpath is '{sub or '(root)'}' but the schema "
                f"was built from '{want or '(root)'}'"
            )

for repo, entries in by_repo.items():
    versions = {v for _, v in entries}
    if len(versions) > 1:
        detail = ", ".join(f"{m}={v}" for m, v in sorted(entries))
        errors.append(
            f"{repo}: claims from one repo must pin one version (a repo publishes a "
            f"single version per tag), got {detail}"
        )

for mod, entry in matrix.items():
    for field, target in (entry.get("references") or {}).items():
        if target not in matrix:
            errors.append(f"{mod}.references.{field}: target type '{target}' is not in the matrix")
        schema_file = CATALOG / "claim-schemas" / mod / "v1.json"
        if schema_file.exists():
            props = json.loads(schema_file.read_text())["properties"]
            if field not in props:
                errors.append(
                    f"{mod}.references.{field}: the claim schema exposes no '{field}' field"
                )

# --- platform pins ---------------------------------------------------------------
# A pinned field must never also be claimable. If it were, an upgrade would stop
# being one governance action and become a negotiation with every manifest that set
# it — the whole reason these live here.
pins_file = CATALOG / "platform-pins.yaml"
pins = {}
if pins_file.exists():
    pins = yaml.safe_load(pins_file.read_text()).get("pins") or {}

for mod, fields in pins.items():
    if mod not in matrix:
        errors.append(f"platform-pins: '{mod}' is not a claim type in the matrix")
    schema_file = CATALOG / "claim-schemas" / mod / "v1.json"
    if not schema_file.exists():
        errors.append(f"platform-pins: '{mod}' has no claim schema")
        continue
    props = json.loads(schema_file.read_text())["properties"]
    for field in fields:
        if field in props:
            errors.append(
                f"platform-pins: '{mod}.{field}' is pinned but is also exposed on the "
                f"claim surface — a pinned field must not be BU-settable"
            )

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
