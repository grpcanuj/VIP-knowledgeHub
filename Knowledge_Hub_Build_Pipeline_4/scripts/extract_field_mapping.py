#!/usr/bin/env python3
"""
extract_field_mapping.py
-------------------------
One extractor for the CV07 (Shippeo), CV08 (2020M), CV09 (Transics / ZF SCALAR) and CV10 (FMS) interfaces. It reads ONLY
the field-mapping workbooks in source_docs/ (CV07_FieldMapping.xlsx ... CV10_FieldMapping.xlsx); no Word document is
used. The workbooks name their columns differently; COMMON_COLUMNS maps every name they use onto the common field values.

Per interface listed on the workbook's index sheet it writes, into the interface's domain folder:
    fields.draft.yaml       one record per payload path, in the common schemas/field.schema.json
    interfaces.draft.yaml   the interface plus one field reference per field
    REVIEW_REPORT.md        rows not modelled as fields, and open (TBC) values

A field record holds only the common values (COMMON_COLUMNS below, Payload Level included) at the top level. Mandatory,
Key, Nullability / Default, Constraints & Validation, Mapping Rules and Example Value are stored as objects {interface id: value}, e.g.
mandatory: {CV09_01: M}. Other
workbook columns are not extracted. Message / Part only decides the field reference's io (request / response / ...).

Fields are identified by their payload path (Payload Level + field name, e.g. trip-legs-assetid), never by their row
number. Rows with the same path and message leg (the repeated rows of an array) are one field whose values
are all kept, separated by ' | '; the same path in another leg gets the leg as id suffix (-response). The same field of
another interface of the same family (CV07_01..03) is merged into one record by promote_drafts.py.

Usage:
    python3 scripts/extract_field_mapping.py --all                      # every CV*_FieldMapping.xlsx in source_docs/
    python3 scripts/extract_field_mapping.py <xlsx> [--id CV09_02] [--out-dir <domain-dir>]
Then promote_drafts.py -> validate_all.py as for every other family.
"""
import argparse
import re
import sys
from pathlib import Path

import pandas as pd
import yaml

INTERFACE_ID = re.compile(r"^CV\d{2}[a-z]?_\d{2}[a-z]?$")
VERBS = "GET|POST|PUT|PATCH|DELETE"
OPEN_VALUE = re.compile(r"\[TBC|\bTBC\b|\bTBD\b|OPEN:|to define|to confirm", re.IGNORECASE)
# Payload levels that name no parent object: the field name is the whole path.
NO_PARENT_LEVELS = {"", "root", "path", "query", "—", "-", "*"}

# Workbook column (lower case, single spaces) -> common field value. Columns of different workbooks that mean the same
# thing share a value. Columns not listed here are not extracted.
COMMON_COLUMNS = {
    "field name": "field_name",
    "payload level": "payload_level",
    "data type": "data_type",
    "mandatory": "mandatory",
    "format / allowed values": "format_allowed_values",
    "constraints & validation": "constraints_validation",
    "field description": "description",
    "description": "description",
    "null / absent handling": "nullability_default",
    "andsoft source": "andsoft_column",
    "andsoft target": "andsoft_column",
    "andsoft tms table / column": "andsoft_column",
    "andsoft e-tms table / column": "andsoft_column",
    "andsoft oms table / column": "andsoft_column",
    "andsoft oms source": "andsoft_column",
    "andsoft oms target": "andsoft_column",
    "andsoft table": "andsoft_table",
    "andsoft column": "andsoft_column",
    "andsoft target table": "andsoft_table",
    "andsoft target column": "andsoft_column",
    "andsoft target table.column (type)": "andsoft_column",
    "key": "key",
    "example value": "example_value",
    "nullability / default": "nullability_default",
    "mapping rules": "mapping_rules",
    "mapping rules & transformation": "mapping_rules",
    "fixed value / b2bi transformation rule (cat mapping)": "mapping_rules",
}
COMMON_ORDER = ["field_name", "payload_level", "data_type", "mandatory", "key", "nullability_default", "format_allowed_values",
                "constraints_validation", "description", "andsoft_column", "mapping_rules", "example_value"]
# Common values stored as an object {interface id: value}, because they can differ per interface.
PER_INTERFACE = ("mandatory", "key", "nullability_default", "constraints_validation", "mapping_rules", "example_value")
# Columns that describe where a field sits in a message; they go on the interface's field reference, not on the field.
POSITION_COLUMNS = {"message part": "message_part", "message / part": "message_part"}
ROW_COLUMN = "#"


def cell_text(value):
    """Cell as the workbook shows it: trimmed text, None when empty."""
    if value is None:
        return None
    if isinstance(value, float) and value.is_integer():
        value = int(value)  # pandas reads whole numbers as floats (27 -> 27.0); the workbook shows 27
    text = str(value).replace("\r\n", "\n").replace("\r", "\n").strip()
    return text or None


def header_name(text):
    return " ".join((text or "").split())


def slugify(value):
    return re.sub(r"[^a-z0-9_-]+", "-", value.strip().lower()).strip("-")


def sheet_cells(df):
    """The sheet as rows of cell text (None for an empty cell); NaN cells of the frame count as empty."""
    return [[None if pd.isna(c) else cell_text(c) for c in row] for row in df.itertuples(index=False, name=None)]


def header_row(rows):
    """(row index, column index of '#') of the field table's header, or None."""
    for i, row in enumerate(rows):
        if ROW_COLUMN in row:
            return i, row.index(ROW_COLUMN)
    return None


def is_mandatory(mark):
    """'M', or 'M (POST)' / 'M (e-FMS)': mandatory with a qualifier."""
    return (mark or "").startswith("M")


def finish_common(common):
    """AndSoft Table + AndSoft Column -> andsoft_column 'TABLE.COLUMN'; a '—' Mandatory cell means no mark."""
    table = common.pop("andsoft_table", None)
    joined = ".".join(part for part in (table, common.get("andsoft_column")) if part)
    if joined:
        common["andsoft_column"] = joined
    if common.get("mandatory") in ("—", "-"):
        del common["mandatory"]


# --------------------------------------------------------------------------------------------------------------
# Workbook reading
# --------------------------------------------------------------------------------------------------------------

def read_index(frames, family):
    """Rows of the workbook's index sheet (the sheet named after the family) as dicts keyed by header."""
    rows = sheet_cells(frames[family])
    hi = next(i for i, row in enumerate(rows) if "Interface" in row)
    col = rows[hi].index("Interface")
    headers = rows[hi][col:]
    entries = []
    for row in rows[hi + 1:]:
        if row[col]:
            entries.append({h: row[col + j] for j, h in enumerate(headers) if h})
    return entries


def mapping_sheet_name(frames, entry):
    """The index's Mapping Sheet name, or the sheet whose name starts with the interface id."""
    named = entry.get("Mapping Sheet")
    if named in frames:
        return named
    matches = [n for n in frames if n.startswith(entry["Interface"] + "_")]
    return matches[0] if len(matches) == 1 else None


def read_mapping_sheet(df):
    """(rows, skipped rows) of one interface sheet. A row is {'row', 'common', 'position'}."""
    cells = sheet_cells(df)
    found = header_row(cells)
    if found is None:
        return None
    hi, col = found
    columns = []
    for h in cells[hi][col:]:
        norm = header_name(h).lower()
        if h is None:
            columns.append(None)
        elif norm == ROW_COLUMN:
            columns.append(("row", None))
        elif norm in COMMON_COLUMNS:
            columns.append(("common", COMMON_COLUMNS[norm]))
        elif norm in POSITION_COLUMNS:
            columns.append(("position", POSITION_COLUMNS[norm]))
        else:
            columns.append(None)
    if not any(c == ("common", "field_name") for c in columns):
        return None
    data, skipped = [], []
    for offset, line in enumerate(cells[hi + 1:], start=hi + 2):
        row = {"row": None, "common": {}, "position": {}}
        for j, column in enumerate(columns):
            value = line[col + j] if column and col + j < len(line) else None
            if not value:
                continue
            kind, key = column
            if kind == "row":
                row["row"] = value
            else:
                # Several columns of one sheet for the same common value (e.g. Mapping Rules + B2BI rule) are all kept.
                row[kind][key] = f"{row[kind][key]} | {value}" if key in row[kind] else value
        finish_common(row["common"])
        if not (row["row"] or row["common"]):
            continue
        if row["common"].get("field_name") and (row["row"] or "").isdigit():
            row["row"] = int(row["row"])
            data.append(row)
        else:
            skipped.append((offset, row["common"]))
    return data, skipped


# --------------------------------------------------------------------------------------------------------------
# Collapsing rows into fields
# --------------------------------------------------------------------------------------------------------------

def payload_path(level, name):
    if (level or "").lower() in NO_PARENT_LEVELS or name == level or name.startswith(level + "."):
        return name
    return f"{level}.{name}"


def io_of(message_part):
    part = (message_part or "").lower()
    if "internal" in part or "not sent" in part:
        return "internal"
    if "webhook" in part:
        return "webhook"
    return "response" if "response" in part else "request"


def join_distinct(values):
    """Distinct values in order, separated by ' | '."""
    return " | ".join(dict.fromkeys(v for v in values if v))


def build_fields(rows, interface_id):
    """(field records, field references) for the rows of one interface. A field is identified by its payload path
    (Payload Level + field name), never by its row number: the id is the family (cv07, cv09b, ...) plus the slugged
    path, plus the leg for response / webhook / internal fields. Rows with the same path and leg (e.g. the repeated
    'tags.label' rows of an array) are one field whose values are all kept, separated by ' | '. promote_drafts.py merges
    the same field of the other interfaces of the same family (CV07_01..03) into one record the same way."""
    groups = {}
    for row in rows:
        name = row["common"]["field_name"]
        path = payload_path(row["common"].get("payload_level") or "", name)
        io = io_of(row["position"].get("message_part"))
        groups.setdefault((path, io), []).append(row)

    family = interface_id.split("_")[0].lower()
    fields, refs = [], []
    for (path, io), group in groups.items():
        field_id = f"{family}-{slugify(path)}" + ("" if io == "request" else f"-{io}")

        record = {"field_id": field_id}
        for column in COMMON_ORDER:
            values = [row["common"][column] for row in group if row["common"].get(column)]
            if column == "description":
                values = [v for v in values if v != "TBD"]
            if column in ("field_name", "payload_level"):
                values = values[:1]
            joined = join_distinct(values)
            if joined:
                record[column] = {interface_id: joined} if column in PER_INTERFACE else joined
        record.setdefault("description", "TBD")
        fields.append(record)

        refs.append({
            "field_id": field_id,
            "leaf_name": group[0]["common"]["field_name"].rsplit(".", 1)[-1],
            "required": all(is_mandatory(row["common"].get("mandatory")) for row in group),
            "io": io,
            "path": path,
        })
    return fields, refs


# --------------------------------------------------------------------------------------------------------------
# Interface record
# --------------------------------------------------------------------------------------------------------------

def parse_direction(direction):
    match = re.match(r"^\s*(.+?)\s*→\s*(.+?)\s*(?:\(.*\))?\s*$", direction or "")
    return (match.group(1), match.group(2)) if match else ("TBD", "TBD")


def parse_operations(text):
    """Endpoints from 'POST /vehicules · PUT / PATCH /vehicules/{id} (XML)': 'PUT / PATCH' gives one endpoint per verb;
    '…/' stands for the base path and is dropped; the trailing (XML) / (JSON) stays in the name."""
    endpoints = []
    for part in re.split(r"\s*·\s*", text or ""):
        match = re.match(rf"^((?:{VERBS})(?:\s*/\s*(?:{VERBS}))*)\s+(.+?)(?:\s*\[.*\])?$", part.strip())
        if not match:
            continue
        path = match.group(2)
        note = re.search(r"\s*\(([^)]*)\)$", path)
        if note:
            path = path[: note.start()]
        path = path.replace("…", "", 1) if path.startswith("…") else path
        for verb in re.split(r"\s*/\s*", match.group(1)):
            endpoints.append({"name": f"{verb} {path}" + (f" ({note.group(1)})" if note else ""), "method": verb, "path": path})
    return endpoints


def build_interface(entry, refs):
    """Interface record limited to what the workbook's index sheet gives, plus the links the workbook lacks."""
    source, target = parse_direction(entry.get("Direction"))
    endpoints = parse_operations(entry.get("Operations") or entry.get("Endpoint"))
    record = {
        "id": entry["Interface"],
        "name": entry.get("Name") or entry["Interface"],
        "source_system": source,
        "target_system": target,
        "direction": entry.get("Direction") or "TBD",
    }
    if endpoints:
        record["method"] = endpoints[0]["method"]
        record["endpoint_url"] = endpoints[0]["path"]
        record["endpoints"] = endpoints
    record.update({"base_url": "TBD", "yaml_specification": "TBD", "fields": refs})
    return record


def open_values(fields, refs):
    """(field_id, path, [(column, value)]) for every field with a common value still marked TBC / TBD / OPEN."""
    first_path = {}
    for ref in refs:
        first_path.setdefault(ref["field_id"], ref["path"])
    found = []
    for field in fields:
        # A description of exactly "TBD" is the extractor's own default for a missing one, not a workbook value.
        flat = {c: next(iter(v.values())) if isinstance(v, dict) else v for c, v in field.items()}
        cells = [(c, flat[c]) for c in COMMON_ORDER if isinstance(flat.get(c), str) and OPEN_VALUE.search(flat[c])
                 and not (c == "description" and flat[c] == "TBD")]
        if cells:
            found.append((field["field_id"], first_path[field["field_id"]], cells))
    return found


# --------------------------------------------------------------------------------------------------------------
# Output
# --------------------------------------------------------------------------------------------------------------

def one_line(value, limit=140):
    text = " ".join(str(value).split())
    return text if len(text) <= limit else text[: limit - 1] + "…"


def review_report(entry, interface_id, workbook_name, sheet, fields, refs, rows, skipped, opens, ignored_sheets):
    lines = [
        f"# Extraction review report - {interface_id}",
        "",
        f"Source workbook: `{workbook_name}`, sheet `{sheet}` (no Word document is read)",
        "",
        f"- Leaf fields extracted: **{len(fields)}** fields from **{len(rows)}** workbook rows (rows with the same payload path and leg are merged)",
        f"- Field references written to the interface: {len(refs)}",
        f"- Index sheet entry: {entry.get('Name', '')} | {entry.get('Direction', '')}",
    ]
    if entry.get("Mapping Sheet") and entry.get("Mapping Sheet") != sheet:
        lines.append(f"- The index sheet names the mapping sheet `{entry['Mapping Sheet']}`, which does not exist; sheet `{sheet}` was used.")
    lines += [
        "",
        "## Workbook and schema notes",
        "",
        "- Fields use `schemas/field.schema.json`: the common values (Payload Level included) at the top level; other workbook columns "
        "are not extracted. The Mandatory mark (`required`), the row's request / response / webhook / internal leg (`io`, from "
        "Message / Part) and its `path` are on the interface's field references.",
        "- Fields are identified by their payload path (Payload Level + field name), not by their row number. Rows with the same "
        "path and leg are one field with all their values separated by ' | '; the same path in another leg gets the leg as "
        "id suffix (`-response`). The field's place in the message is on the interface's field reference.",
        "- A field with no Field Description in the workbook gets the description `TBD`.",
        "- `andsoft_column` holds AndSoft Source / Target / (e-)TMS Table / Column, whichever the sheet has; separate AndSoft Table and AndSoft Column columns (CV10) and AndSoft Target Table and AndSoft Target Column columns (CV04) are joined as `TABLE.COLUMN`. A Mandatory mark `—` means no mark; a mark with a qualifier such as `M (POST)` is kept as written.",
    ]
    if skipped:
        lines += ["", "## Rows not modelled as fields", ""]
        lines += [f"- sheet row {n}: " + one_line(" | ".join(str(v) for v in values.values() if v)) for n, values in skipped]
    lines += ["", "## Needs human review before promoting", ""]
    if opens:
        for fid, path, cells in opens:
            shown = "; ".join(f"`{column}` = {one_line(value, 100)}" for column, value in cells)
            lines.append(f"- `{fid}` (path `{path}`): still open in the workbook - {shown}")
    else:
        lines.append("None.")
    lines += [
        "",
        "## Defaults applied automatically (confirm or correct)",
        "",
        "- The interface record holds only what the index sheet gives (id, name, source / target system split at `→` in the Direction cell, direction, endpoints) and the field references; `base_url` and `yaml_specification` are not in the workbook and are `TBD`; there is no `ticket_pr` (it is left out when the source gives none).",
        "- Endpoints come from the Operations / Endpoint cell; a leading `…/` (base path not given) is dropped.",
        "- `io` follows the Message / Part text: `Response…` = response, `Webhook…` = webhook, `…internal…` = internal, anything else (and sheets without the column) = request.",
    ]
    if ignored_sheets:
        lines += ["", "## Workbook sheets not used", ""]
        lines += [f"- `{name}`: {why}" for name, why in ignored_sheets]
    return "\n".join(lines) + "\n"


def dump_yaml(path, header, data):
    with open(path, "w", encoding="utf-8") as fh:
        fh.write(header)
        yaml.safe_dump(data, fh, sort_keys=False, allow_unicode=True, width=100)


def domain_dir_for(domains_dir, interface_id, name):
    prefix = interface_id.lower() + "_"
    for d in sorted(domains_dir.iterdir()) if domains_dir.exists() else []:
        if d.is_dir() and d.name.lower().startswith(prefix):
            return d
    return domains_dir / (prefix + re.sub(r"[^a-z0-9]+", "_", name.lower()).strip("_")[:60])


def extract_workbook(xlsx, only_id=None, out_dir=None, domains_dir=Path("domains")):
    # header=None keeps every row (the field table's header is found by its '#' cell); dtype=object keeps cell values as
    # they are; keep_default_na=False stops pandas turning real text such as "None", "null" or "NA" into empty cells.
    frames = pd.read_excel(xlsx, sheet_name=None, header=None, dtype=object, keep_default_na=False)
    family = xlsx.name.split("_")[0]
    if family not in frames:
        raise RuntimeError(f"{xlsx.name}: no index sheet named {family!r}")
    index = read_index(frames, family)

    interfaces = [e for e in index if INTERFACE_ID.match(e["Interface"])]
    if only_id:
        interfaces = [e for e in interfaces if e["Interface"] == only_id]
        if not interfaces:
            raise RuntimeError(f"{only_id} is not listed on the index sheet of {xlsx.name}.")

    sheets = {}
    for entry in interfaces:
        name = mapping_sheet_name(frames, entry)
        parsed = read_mapping_sheet(frames[name]) if name else None
        if parsed is None:
            raise RuntimeError(f"{entry['Interface']}: no field-mapping sheet found in {xlsx.name} (index says {entry.get('Mapping Sheet')!r}).")
        sheets[entry["Interface"]] = (name, parsed)

    used_sheets = {name for name, _ in sheets.values()} | {family}
    ignored = [(name, "not a field table (code list, event list or transco data); not extracted")
               for name in frames if name not in used_sheets]
    for entry in interfaces:
        interface_id = entry["Interface"]
        sheet, (rows, skipped) = sheets[interface_id]
        fields, refs = build_fields(rows, interface_id)
        interface = build_interface(entry, refs)

        target_dir = Path(out_dir) if out_dir else domain_dir_for(Path(domains_dir), interface_id, entry.get("Name", ""))
        target_dir.mkdir(parents=True, exist_ok=True)
        header = f"# Draft extracted from {xlsx.name}, sheet {sheet}, for {interface_id}. Review REVIEW_REPORT.md, then run promote_drafts.py.\n\n"
        dump_yaml(target_dir / "fields.draft.yaml", header, {"fields": fields})
        dump_yaml(target_dir / "interfaces.draft.yaml", header, {"interfaces": [interface]})
        (target_dir / "REVIEW_REPORT.md").write_text(
            review_report(entry, interface_id, xlsx.name, sheet, fields, refs, rows, skipped,
                          open_values(fields, refs), ignored),
            encoding="utf-8",
        )
        print(f"{interface_id}: {len(fields)} field(s) from {len(rows)} row(s), {len(refs)} reference(s) -> {target_dir}")


def main():
    ap = argparse.ArgumentParser(description="Extract CV07-CV10 interfaces from their field-mapping workbooks.")
    ap.add_argument("workbook", nargs="?", help="CV0x_FieldMapping.xlsx (omit with --all)")
    ap.add_argument("--all", action="store_true", help="every CV*_FieldMapping.xlsx in --source-dir")
    ap.add_argument("--id", help="only this interface, e.g. CV09_02")
    ap.add_argument("--out-dir", help="domain folder to write (single interface only)")
    ap.add_argument("--source-dir", default="source_docs")
    ap.add_argument("--domains-dir", default="domains")
    args = ap.parse_args()

    if args.all == bool(args.workbook):
        ap.error("give either a workbook path or --all")
    if args.all:
        workbooks = sorted(Path(args.source_dir).glob("CV*_FieldMapping.xlsx"))
        if not workbooks:
            sys.exit(f"No CV*_FieldMapping.xlsx workbook found in {args.source_dir}")
    else:
        workbooks = [Path(args.workbook)]
    for xlsx in workbooks:
        extract_workbook(xlsx, args.id, args.out_dir, Path(args.domains_dir))


if __name__ == "__main__":
    main()
