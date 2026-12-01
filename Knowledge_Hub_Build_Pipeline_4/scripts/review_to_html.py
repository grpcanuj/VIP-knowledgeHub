#!/usr/bin/env python3
"""Turn every domain's REVIEW_REPORT.md into one standalone HTML page of missing / TBD data.

For each interface the page shows:
  1. Missing / TBD interface values - top-level keys of interfaces.yaml that are TBD, null, empty, or whose
     nested values (endpoints, ...) contain TBD.
  2. Table checks, listed only when KO (nothing is said about OK):
       - request table: KO when the interface has no request fields, or when any request field has neither a Mandatory
         nor a Key value (every such field is listed under the fields);
       - response table: KO when it exists and any response field lacks a mapping rule, a nullability / default value
         or a constraints & validation value (every one of the three must be non-empty; the gaps are listed per field).
     Webhook and internal (not sent) fields count as request fields, as in the Hub's Request table.
  3. One table per KO type, listing the fields as "Payload Level - field name" (not the field id): no description (missing
     or TBD), no data type, request fields with neither Key nor Mandatory, response fields missing one of the three
     columns, and other field values containing TBD. Tables without rows are not shown.
  4. The interface's REVIEW_REPORT.md, rendered in full (items to confirm, defaults, assumptions, gaps).
Fields are looked up across all domains (a field shared by the interfaces of one family lives in one domain's file).

Usage:
    python3 scripts/review_to_html.py [--domains-dir domains] [--out output/REVIEW_MISSING_DATA.html]
"""
import argparse
import html
from pathlib import Path

import markdown
import yaml

# Keys that never carry a value in the documents; listed as "not set" rather than TBD.
OPTIONAL_BY_DESIGN = {"deduplication_strategy", "monitoring", "acceptance_criteria", "test_data_ref", "volume_profile"}


def load(path, key):
    return yaml.safe_load(path.read_text(encoding="utf-8"))[key]


def is_missing(value):
    return value is None or value == "" or value == [] or value == {} or value == "TBD"


def nested_tbd(value, path):
    """(dotted path, value) for every string below `value` that contains TBD."""
    if isinstance(value, dict):
        for key, child in value.items():
            yield from nested_tbd(child, f"{path}.{key}")
    elif isinstance(value, list):
        for index, child in enumerate(value):
            yield from nested_tbd(child, f"{path}[{index}]")
    elif isinstance(value, str) and "TBD" in value:
        yield path, value


def missing_interface_values(iface):
    rows = []
    for key, value in iface.items():
        if key == "fields":
            continue
        if is_missing(value):
            shown = "TBD" if value == "TBD" else "not set"
            kind = "design" if key in OPTIONAL_BY_DESIGN and value != "TBD" else "missing"
            rows.append((key, shown, kind))
        else:
            rows.extend((path, found, "missing") for path, found in nested_tbd(value, key))
    return rows


REQUEST_LEGS = ("request", "webhook", "internal")
RESPONSE_COLUMNS = (("mapping_rules", "mapping"), ("nullability_default", "nullability / default"),
                    ("constraints_validation", "constraints & validation"))


def value_for(field, key, interface_id):
    """The field's value of a per-interface column (an object {interface id: value}) for this interface."""
    value = field.get(key)
    return value.get(interface_id) if isinstance(value, dict) else value


def has_key_or_mandatory(field, interface_id):
    return any((value_for(field, key, interface_id) or "").strip() for key in ("key", "mandatory"))


def missing_response_columns(field, interface_id):
    return [label for key, label in RESPONSE_COLUMNS if not (value_for(field, key, interface_id) or "").strip()]


def has_description(field):
    parts = [p for p in str(field.get("description") or "").split(" | ") if p.strip()]
    return any(p != "TBD" for p in parts)


def field_title(field):
    """'Payload Level - field name', as the Glossary heading shows it."""
    level = field.get("payload_level")
    return f"{level} - {field['field_name']}" if level and level != "—" else field["field_name"]


def field_gaps(iface, registry):
    """KO tables of one interface: {title: [(field, detail), ...]}; a table is only present when it has rows."""
    gaps = {"Fields with no description": [], "Fields with no data type": [],
            "Request fields with neither Key nor Mandatory": [],
            "Response fields missing mapping, nullability / default or constraints & validation": [],
            "Other fields with TBD values": []}
    keys = list(gaps)
    seen = set()
    for ref in iface.get("fields", []):
        field = registry.get(ref["field_id"])
        leg = ref.get("io", "request")
        if field is None or (ref["field_id"], leg) in seen:
            continue
        seen.add((ref["field_id"], leg))
        title = field_title(field)
        if not has_description(field):
            gaps[keys[0]].append((title, ""))
        if not field.get("data_type"):
            gaps[keys[1]].append((title, ""))
        if leg in REQUEST_LEGS:
            if not has_key_or_mandatory(field, iface["id"]):
                gaps[keys[2]].append((title, ""))
        else:
            absent = missing_response_columns(field, iface["id"])
            if absent:
                gaps[keys[3]].append((title, "missing: " + ", ".join(absent)))
        for column, value in field.items():
            text = " | ".join(value.values()) if isinstance(value, dict) else value
            if column != "description" and isinstance(text, str) and "TBD" in text:
                gaps[keys[4]].append((title, f"{column} = {text}"))
    return {name: rows for name, rows in gaps.items() if rows}


def table_checks(iface, registry):
    """Reasons why the interface's request / response table is KO (empty list = fine, not reported)."""
    by_leg = {"request": [], "response": []}
    for ref in iface.get("fields", []):
        field = registry.get(ref["field_id"])
        if field is not None:
            by_leg["request" if ref.get("io", "request") in REQUEST_LEGS else "response"].append(field)
    reasons = []
    request = by_leg["request"]
    if not request:
        reasons.append(("Request table", "KO: no request table"))
    else:
        missing = sum(1 for f in request if not has_key_or_mandatory(f, iface["id"]))
        if missing:
            reasons.append(("Request table", f"KO: {missing} of {len(request)} request fields have neither Key nor Mandatory"))
    response = by_leg["response"]
    missing = sum(1 for f in response if missing_response_columns(f, iface["id"]))
    if missing:
        reasons.append(("Response table", f"KO: {missing} of {len(response)} response fields lack mapping, nullability / default or constraints & validation"))
    return reasons


def table(headers, rows):
    head = "".join(f"<th>{html.escape(h)}</th>" for h in headers)
    body = "".join(
        "<tr>" + "".join(f"<td>{cell if cell.startswith('<') else html.escape(cell)}</td>" for cell in row) + "</tr>"
        for row in rows
    )
    return f"<table><thead><tr>{head}</tr></thead><tbody>{body}</tbody></table>"


def badge(text, kind):
    return f'<span class="badge {kind}">{html.escape(text)}</span>'


def render_interface(domain, iface, registry, report_md):
    interface_id = iface["id"]
    values = missing_interface_values(iface)
    missing = [v for v in values if v[2] == "missing"]
    by_design = [v for v in values if v[2] == "design"]
    gaps = field_gaps(iface, registry)
    gap_count = sum(len(rows) for rows in gaps.values())
    checks = table_checks(iface, registry)

    parts = [f'<details class="iface" id="{interface_id}"><summary>',
             f"<strong>{interface_id}</strong> <span class=\"name\">{html.escape(iface['name'])}</span>",
             *([badge(f"{len(missing)} interface TBD/missing", "bad")] if missing else []),
             *([badge(f"{len(checks)} table KO", "bad")] if checks else []),
             *([badge(f"{gap_count} field gaps", "warn")] if gap_count else []),
             "</summary>"]

    parts.append("<h3>Missing / TBD interface values</h3>")
    if missing:
        parts.append(table(["Key", "Value"], [(k, badge(v, "bad")) for k, v, _ in missing]))
    else:
        parts.append("<p class=\"muted\">None.</p>")
    if by_design:
        parts.append("<p class=\"muted\">Not stated in the document (left empty on purpose): "
                     + ", ".join(f"<code>{html.escape(k)}</code>" for k, _, _ in by_design) + "</p>")

    parts.append("<h3>Request / response tables</h3>")
    if checks:
        parts.append(table(["Table", "Check"], [(name, badge(reason, "bad")) for name, reason in checks]))
    else:
        parts.append("<p class=\"muted\">None.</p>")

    for name, rows in gaps.items():
        parts.append(f"<h3>{html.escape(name)} ({len(rows)})</h3>")
        if any(detail for _, detail in rows):
            parts.append(table(["Field", "Detail"], rows))
        else:
            parts.append(table(["Field"], [(title,) for title, _ in rows]))

    parts.append("<h3>Review report</h3>")
    if report_md:
        report = markdown.markdown(report_md, extensions=["tables", "sane_lists", "fenced_code"])
        parts.append(f'<div class="report">{report}</div>')
    else:
        parts.append("<p class=\"muted\">No REVIEW_REPORT.md in this domain folder.</p>")
    parts.append("</details>")
    return "".join(parts), len(missing), gap_count, len(by_design), checks


PAGE = """<!doctype html>
<html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">
<title>Missing / TBD data - Integration Knowledge Hub</title>
<style>
:root {{ --bg:#fff; --alt:#f6f8fa; --text:#1b1f24; --muted:#57606a; --border:#d8dee4; --accent:#0b3d66; }}
@media (prefers-color-scheme: dark) {{ :root {{ --bg:#0d1117; --alt:#161b22; --text:#e6edf3; --muted:#8b949e; --border:#30363d; --accent:#58a6ff; }} }}
body {{ margin:0; font:15px/1.5 system-ui,-apple-system,Segoe UI,sans-serif; background:var(--bg); color:var(--text); }}
main {{ max-width:1100px; margin:0 auto; padding:24px 20px 60px; }}
h1 {{ margin:0 0 4px; color:var(--accent); }} h3 {{ margin:18px 0 6px; font-size:15px; }}
.muted {{ color:var(--muted); font-size:13px; }}
table {{ border-collapse:collapse; width:100%; margin:6px 0 10px; font-size:13px; }}
th, td {{ border:1px solid var(--border); padding:5px 8px; text-align:left; vertical-align:top; }}
th {{ background:var(--alt); }}
code {{ background:var(--alt); padding:1px 4px; border-radius:4px; font-size:12px; }}
details.iface {{ border:1px solid var(--border); border-radius:8px; margin:8px 0; padding:0 14px 10px; }}
details.iface > summary {{ cursor:pointer; padding:10px 0; list-style-position:outside; }}
.name {{ color:var(--muted); margin:0 8px; font-size:13px; }}
.badge {{ display:inline-block; border-radius:10px; padding:1px 9px; font-size:12px; margin-left:4px; border:1px solid var(--border); }}
.bad {{ background:#fde8e8; color:#9b1c1c; }} .warn {{ background:#fef3c7; color:#92400e; }} .ok {{ background:#dcfce7; color:#166534; }}
.report {{ background:var(--alt); border-radius:6px; padding:4px 14px; }} .report h1, .report h2 {{ font-size:14px; }}
.report ul {{ padding-left:20px; }} .report li {{ margin:2px 0; }}
#q {{ width:100%; padding:8px 10px; margin:10px 0; border:1px solid var(--border); border-radius:6px; background:var(--bg); color:var(--text); }}
.hidden {{ display:none; }}
</style></head><body><main>
<h1>Missing / TBD data</h1>
<p class="muted">Generated from every domain's <code>REVIEW_REPORT.md</code> plus the TBD / empty values in
<code>interfaces.yaml</code> and <code>fields.yaml</code>. Only KO items are listed: fields without description or data
type, request fields without a Key or Mandatory value, response fields without mapping, nullability / default or constraints & validation values. {count} interfaces. Click an interface to expand it.</p>
<h3>Summary</h3>
{summary}
<input id="q" placeholder="Filter interfaces (e.g. CV08, owner, base_url, TBD)...">
<div id="list">{sections}</div>
<script>
const q = document.getElementById('q');
q.addEventListener('input', () => {{
  const term = q.value.toLowerCase();
  document.querySelectorAll('details.iface').forEach(d => {{
    const hit = !term || d.textContent.toLowerCase().includes(term);
    d.classList.toggle('hidden', !hit);
    if (term && hit) d.open = true;
  }});
}});
</script></main></body></html>
"""


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--domains-dir", default="domains")
    parser.add_argument("--out", default="output/REVIEW_MISSING_DATA.html")
    args = parser.parse_args()

    sections, summary_rows = [], []
    registry = {}
    for fields_file in sorted(Path(args.domains_dir).glob("*/fields.yaml")):
        registry.update({f["field_id"]: f for f in load(fields_file, "fields")})
    domains = sorted(d for d in Path(args.domains_dir).iterdir() if d.is_dir() and (d / "interfaces.yaml").exists())
    for domain in domains:
        iface = load(domain / "interfaces.yaml", "interfaces")[0]
        report = domain / "REVIEW_REPORT.md"
        text, missing, placeholders, by_design, checks = render_interface(
            domain, iface, registry, report.read_text(encoding="utf-8") if report.exists() else "")
        ko = dict(checks)
        sections.append(text)
        summary_rows.append((f'<a href="#{iface["id"]}">{iface["id"]}</a>', domain.name, str(missing), str(by_design), str(placeholders),
                             badge("KO", "bad") if "Request table" in ko else "", badge("KO", "bad") if "Response table" in ko else ""))

    summary = table(["Interface", "Domain folder", "Interface TBD/missing", "Left empty (not in doc)", "Field gaps", "Request table", "Response table"], summary_rows)
    out = Path(args.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(PAGE.format(count=len(domains), summary=summary, sections="".join(sections)), encoding="utf-8")
    print(f"Wrote {out} ({len(domains)} interfaces)")


if __name__ == "__main__":
    main()
