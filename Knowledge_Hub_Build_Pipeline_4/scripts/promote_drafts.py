#!/usr/bin/env python3
"""Promote reviewed *.draft.yaml to final YAML for every domain that has a draft (CV07_02/03, CV09, CV14, ...).

A field is one record per payload path within one interface family (CV07_01..03, CV09_01..04, ...; field_id = family +
slugged Payload Level + field name, plus the leg for response / webhook / internal fields), whichever interfaces of that
family use it. A draft field whose field_id already exists, in this run or in
a domain that is not re-promoted, is merged into that record instead of being duplicated: the per-interface objects
(mandatory, key, nullability_default, constraints_validation, mapping_rules, example_value = {interface id: value})
are combined, every other value (description, data type, ...) is concatenated with " | " when it differs, and the file
of the domain that owns the record is rewritten. Interfaces keep their own field references.

Usage: python3 scripts/promote_drafts.py [domain-folder-prefix]   e.g. cv14_17
"""
import re
import sys
from pathlib import Path

import yaml

DOMAINS = Path("domains")
# Reviewer calls: fields the source doc leaves optional/TBD that are conditional rather than mandatory.
STATUS_OVERRIDES = {
    "cv14-clientidentification-agency": "C",
    "cv14-documentproperties-additionalconditions": "C",
}
PER_INTERFACE = ("mandatory", "key", "nullability_default", "constraints_validation", "mapping_rules", "example_value")
KEEP_FIRST = ("field_id", "field_name", "payload_level")
SEP = " | "


def load(path, key):
    return yaml.safe_load(path.read_text(encoding="utf-8"))[key]


def draft_targets():
    targets = {}
    for d in sorted(DOMAINS.iterdir()):
        if d.is_dir() and (d / "interfaces.draft.yaml").exists():
            targets[d.name] = load(d / "interfaces.draft.yaml", "interfaces")[0]["id"]
    return targets


def dump(path, header, key, records):
    with open(path, "w", encoding="utf-8") as fh:
        fh.write(header)
        yaml.safe_dump({key: records}, fh, sort_keys=False, allow_unicode=True, width=100)


def join_values(existing, new):
    """Distinct values of a field, separated by ' | '; a description of TBD only while nothing else is known."""
    parts = [p for p in existing.split(SEP) if p and p != "TBD"]
    parts += [p for p in new.split(SEP) if p and p != "TBD" and p not in parts]
    return SEP.join(parts) or "TBD"


def merge_fields(kept, new):
    for key, value in new.items():
        if key in KEEP_FIRST:
            continue
        if key in PER_INTERFACE:
            kept[key] = {**kept.get(key, {}), **value}
        elif isinstance(value, str):
            kept[key] = join_values(kept[key], value) if key in kept else value


def main():
    only = sys.argv[1] if len(sys.argv) > 1 else ""
    targets = {n: i for n, i in draft_targets().items() if n.startswith(only)}
    # Seed with every promoted domain that is not being (re)promoted so their fields can be merged into.
    seen, owner, outputs, loaded = {}, {}, {}, {}
    for d in sorted(DOMAINS.iterdir()):
        if d.is_dir() and d.name not in targets and (d / "fields.yaml").exists():
            loaded[d.name] = load(d / "fields.yaml", "fields")
            for f in loaded[d.name]:
                seen[f["field_id"]] = f
                owner[f["field_id"]] = d.name
    touched = set()
    for name, iface_id in targets.items():
        d = DOMAINS / name
        fields = load(d / "fields.draft.yaml", "fields")
        interfaces = load(d / "interfaces.draft.yaml", "interfaces")
        kept, reused = [], 0
        for f in fields:
            fid = f["field_id"]
            if fid in STATUS_OVERRIDES and f.get("mandatory"):
                f["mandatory"] = {i: STATUS_OVERRIDES[fid] for i in f["mandatory"]}
            existing = seen.get(fid)
            if existing is None:
                kept.append(f)
                seen[fid] = f
                owner[fid] = name
            else:
                reused += 1
                merge_fields(existing, f)
                touched.add(owner[fid])
        header = f"# Promoted from the drafts for {iface_id} after review of the extraction report.\n\n"
        outputs[name] = (header, kept)
        dump(d / "interfaces.yaml", header, "interfaces", interfaces)
        print(f"{iface_id}: {len(kept)} fields written, {reused} merged into existing fields")
    # Written last, so merges into records of earlier domains are included.
    for name, (header, kept) in outputs.items():
        dump(DOMAINS / name / "fields.yaml", header, "fields", kept)
    for name in touched - set(outputs):
        text = (DOMAINS / name / "fields.yaml").read_text(encoding="utf-8")
        header = text.split("\nfields:", 1)[0] + "\n"
        dump(DOMAINS / name / "fields.yaml", header, "fields", loaded[name])


if __name__ == "__main__":
    main()
