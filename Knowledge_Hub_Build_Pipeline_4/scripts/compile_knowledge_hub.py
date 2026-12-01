#!/usr/bin/env python3
"""
compile_knowledge_hub.py
--------------------------
The actual "static-site compile pipeline that turns validated YAML into the
Glossary, Interface Index, Flow Diagram, and Traceability HTML pages" that
the Full Stack Developer JD describes. This is the step that replaces the
React app's hand-typed src/data/exampleData.js with a generated file of the
exact same shape, so NONE of the four page components (GlossaryPage,
InterfaceIndexPage, FlowViewPage, TraceabilityPage) need to change - they
already import FIELDS / INTERFACES / FLOWS / REQUIREMENTS from that module
and call getField()/getInterface()/getRequirement(). Only where that module
comes from changes: from a human typing demo values, to this script reading
every domains/*/{fields,interfaces,flows}.yaml.

Run validate_all.py first (or let this script call it) - compiling
unvalidated YAML would bake broken cross-references straight into the UI.

Usage:
    python3 compile_knowledge_hub.py --out ../t1_app/src/data/exampleData.generated.js
"""
import argparse
import glob
import json
import subprocess
import sys
from pathlib import Path

import yaml

STATUS_LABEL = {
    "mandatory": "Mandatory on every record",
    "conditional": "Conditional - present only when the triggering business rule applies",
    "optional": "Optional",
}


def load_yaml(path):
    p = Path(path)
    if not p.exists():
        return {}
    with open(p) as fh:
        return yaml.safe_load(fh) or {}


MANDATORY_LABEL = {
    "M": STATUS_LABEL["mandatory"],
    "C": STATUS_LABEL["conditional"],
    "O": STATUS_LABEL["optional"],
}

_IFACE_LOOKUP_CACHE = {}


def compile_field(fid, domain, f, field_to_interfaces):
    """Hub entry for a field (common field schema); the owner is the sender of the first interface using it."""
    interfaces = [_IFACE_LOOKUP_CACHE[i] for i in sorted(field_to_interfaces.get(fid, [])) if i in _IFACE_LOOKUP_CACHE]
    owner = interfaces[0].get("source_system", "TBD") if interfaces else "TBD"
    entry = {
        "id": fid,
        "definition": f.get("description") or f["field_name"],
        "owner": owner,
        "usedIn": sorted(field_to_interfaces.get(fid, [])),
        "businessTerm": f["field_name"],
        "object": domain,
        "dataType": f.get("data_type", "—"),
        "length": "—",
        "allowedValues": f.get("format_allowed_values", "—"),
        "mandatory": {i: MANDATORY_LABEL.get(v[:1], "Not specified in the source") for i, v in (f.get("mandatory") or {}).items()},
        "sourceSystem": owner,
        "targetSystems": ", ".join(sorted({i["target_system"] for i in interfaces})) or "—",
        "transformationRules": f.get("mapping_rules", {}),
        "dataQualityRules": f.get("constraints_validation", {}),
        "leafName": f["field_name"],
    }
    if f.get("andsoft_column"):
        entry["andsoftField"] = f["andsoft_column"]
    for source, target in (("key", "key"), ("nullability_default", "nullabilityDefault"), ("example_value", "exampleValue")):
        if f.get(source):
            entry[target] = f[source]
    if f.get("payload_level"):
        entry["payloadLevel"] = f["payload_level"]
    return entry


def compile_fields(all_fields, field_to_interfaces):
    return [compile_field(fid, domain, f, field_to_interfaces) for fid, (domain, f) in sorted(all_fields.items())]


def base_url_of(endpoint):
    """The endpoint's extracted base_url; for interfaces extracted before base_url existed, the url minus its path."""
    if endpoint.get("base_url"):
        return endpoint["base_url"]
    url, path = endpoint.get("url", ""), endpoint.get("path", "")
    return url[: -len(path)] if url and path and url.endswith(path) else ""


def compile_interfaces(all_interfaces):
    out = []
    field_to_interfaces = {}
    for iid, (domain, i) in all_interfaces.items():
        _IFACE_LOOKUP_CACHE[iid] = i
        for fref in i.get("fields", []):
            field_to_interfaces.setdefault(fref["field_id"], set()).add(iid)

    for iid, (domain, i) in sorted(all_interfaces.items()):
        out.append({
            "id": iid,
            "name": i.get("name", iid),
            "source": i.get("source_system", "TBD"),
            "target": i.get("target_system", "TBD"),
            **({"direction": i["direction"]} if i.get("direction") else {}),
            "baseUrl": i.get("base_url") or next((b for b in map(base_url_of, i.get("endpoints") or []) if b), "TBD"),
            "fields": [fref["field_id"] for fref in i.get("fields", [])],
            "fieldRefs": [
                {"id": fid, "io": io}
                for fid, io in dict.fromkeys((fref["field_id"], fref.get("io", "request")) for fref in i.get("fields", []))
            ],
            "fieldLeafNames": {
                fref["field_id"]: fref["leaf_name"]
                for fref in reversed(i.get("fields", [])) if fref.get("leaf_name")
            },
            "usedByRequirement": i.get("used_by_requirement"),
            **({"ticketPr": i["ticket_pr"]} if i.get("ticket_pr") else {}),
            "yamlSpecification": i.get("yaml_specification") or "TBD",
            "endpoints": [
                {
                    "name": e.get("name", ""),
                    "method": e.get("method", ""),
                    "path": e.get("path", ""),
                    "url": e.get("url", ""),
                    "baseUrl": base_url_of(e) or "TBD",
                    "direction": e.get("direction", ""),
                    "idempotent": e.get("idempotent", ""),
                }
                for e in i.get("endpoints") or []
            ],
        })
    return out, field_to_interfaces


def generate_mermaid(flow):
    lines = ["flowchart TD"]
    steps = flow.get("steps", [])
    node_id = lambda n: f"S{n}"
    for s in steps:
        label = s["description"].replace('"', "'")
        lines.append(f'  {node_id(s["step"])}["{label}"]')
    for a, b in zip(steps, steps[1:]):
        iid = b.get("interface_id")
        if iid:
            lines.append(f'  {node_id(a["step"])} -->|"{iid}"| {node_id(b["step"])}')
        else:
            lines.append(f'  {node_id(a["step"])} --> {node_id(b["step"])}')
    return "\n".join(lines)


def compile_flows(all_flows):
    out = []
    for flid, (domain, fl) in sorted(all_flows.items()):
        out.append({
            "id": flid,
            "name": fl.get("name", flid),
            "deliverable": "#5",
            "description": (fl.get("description") or "").strip(),
            "interfaces": sorted({s["interface_id"] for s in fl.get("steps", []) if s.get("interface_id")}),
            "diagram": generate_mermaid(fl),
        })
    return out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--domains-dir", default="domains")
    ap.add_argument("--schemas-dir", default="schemas")
    ap.add_argument("--out", required=True)
    ap.add_argument("--skip-validate", action="store_true")
    args = ap.parse_args()

    if not args.skip_validate:
        r = subprocess.run(
            [sys.executable, str(Path(__file__).parent / "validate_all.py"),
             "--domains-dir", args.domains_dir, "--schemas-dir", args.schemas_dir],
            capture_output=True, text=True,
        )
        print(r.stdout)
        if r.returncode != 0:
            print(r.stderr, file=sys.stderr)
            print("Refusing to compile: validate_all.py found errors. Fix them first.", file=sys.stderr)
            sys.exit(1)

    domain_dirs = sorted(d for d in glob.glob(f"{args.domains_dir}/*") if Path(d).is_dir())

    all_fields, all_interfaces, all_flows = {}, {}, {}
    for d in domain_dirs:
        domain = Path(d).name
        for rec in (load_yaml(f"{d}/fields.yaml").get("fields") or []):
            all_fields[rec["field_id"]] = (domain, rec)
        for rec in (load_yaml(f"{d}/interfaces.yaml").get("interfaces") or []):
            all_interfaces[rec["id"]] = (domain, rec)
        for rec in (load_yaml(f"{d}/flows.yaml").get("flows") or []):
            all_flows[rec["id"]] = (domain, rec)

    interfaces_out, field_to_interfaces = compile_interfaces(all_interfaces)
    fields_out = compile_fields(all_fields, field_to_interfaces)
    flows_out = compile_flows(all_flows)

    js = []
    js.append("// AUTO-GENERATED by compile_knowledge_hub.py - do not hand-edit.")
    js.append("// Source of truth is domains/*/{fields,interfaces,flows}.yaml - edit those and recompile.")
    js.append(f"// Compiled from {len(domain_dirs)} domain(s): {', '.join(Path(d).name for d in domain_dirs)}")
    js.append("")
    js.append(f"export const FIELDS = {json.dumps(fields_out, indent=2)};")
    js.append("")
    js.append(f"export const INTERFACES = {json.dumps(interfaces_out, indent=2)};")
    js.append("")
    js.append(f"export const FLOWS = {json.dumps(flows_out, indent=2)};")
    js.append("")
    js.append("// Requirements/test-evidence are owned by Tower 2 (system of record for test")
    js.append("// execution) - Tower 1 holds only a thin pointer, refreshed via the Tower 2 API/")
    js.append("// event feed, not redefined here. Populate via a requirements.yaml per domain,")
    js.append("// or wire the live Tower 2 query, once that integration is built.")
    js.append("export const REQUIREMENTS = [];")
    js.append("")
    js.append("export function getField(id) {\n  return FIELDS.find((f) => f.id === id);\n}")
    js.append("export function getInterface(id) {\n  return INTERFACES.find((i) => i.id === id);\n}")
    js.append("export function getRequirement(id) {\n  return REQUIREMENTS.find((r) => r.id === id);\n}")

    out_path = Path(args.out)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text("\n".join(js) + "\n")

    print(f"\nCompiled {len(fields_out)} fields, {len(interfaces_out)} interfaces, {len(flows_out)} flows -> {out_path}")


if __name__ == "__main__":
    main()
