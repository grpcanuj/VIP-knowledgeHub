#!/usr/bin/env python3
"""Extract the INFORM VLI3 contract template Word specs (CV14 OMS <-> WMS, CV03, CV16, CV19) to Knowledge Hub draft YAML.

This reads the "CATVIP CV14_NN Integration <SRC> to <DST>-<Name> V1.docx" documents and the single-interface
documents ("CATVIP CV16 Interface Contract and Messages ...", "CV03_SAP_WMS_Interface_Contract_and_Messages.docx"),
which all follow the VLI3 contract template (Versions table, Section 1 interface overview, Section 2 one block per
message). CV14 documents get the id CV14_NN; single-interface documents get the id of their CVnn prefix and read
source / target system from the "Interface <source> - <target>" title line.

One interface is produced per document. Every message ("Message CV14_NN.x", "Message CV16.0x") becomes one entry under
`endpoints`; the fields of all messages are merged into one glossary field list.

Usage:
    python3 scripts/extract_cv14_vli3.py --all                       # every *.docx in source_docs/
    python3 scripts/extract_cv14_vli3.py "<docx>" [--id ID] [--name NAME] [--out-dir DIR]

Output (per domain folder, same layout as the other extractors; schemas in schemas/):
    fields.draft.yaml      records of the common field.schema.json (the common values)
    interfaces.draft.yaml  interface.schema.json record
    REVIEW_REPORT.md       what to confirm before promoting

How the template is read (by table header / "Ref" number, never by fixed position):
    Versions table                       -> ticket_pr
    1.1.3                                -> YAML specification link
    message catalog table                -> cross-check of method / URL per message
    2.2.1                                -> endpoint path, HTTP method, base URL
    2.3.1                                -> request model
    "Response body" tables / common tables named by 2.3.2 (`see table "Visit"`) -> response fields
    "Rules common to all messages"       -> base URL when a message gives none
    "Field | Type | Format / Length | Status | Card. / Default | Description" table -> fields
    "<src> field (source) | <dst> field (target)" table -> oms_field / wms_field (a '?' cell is left out)
    2.9.1 JSON example                   -> checked against the field table
Interface values the Hub does not use (description, owner, frequency, retry policy, status codes, headers, business and
validation rules, ...) are not extracted.
"""
import argparse
import json
import re
import sys
from pathlib import Path

import yaml
from docx import Document
from docx.table import Table
from docx.text.paragraph import Paragraph

INFERRED_BASE_NOTE = "Inferred from another endpoint of this interface; the document gives no URL for this endpoint - confirm"


def slugify(s):
    s = re.sub(r"[^a-z0-9]+", "-", s.strip().lower())
    return re.sub(r"-+", "-", s).strip("-")


def inherit_base_urls(endpoints):
    """Give endpoints without a base_url the base of the first endpoint that has one, marked as inferred."""
    base = next((e["base_url"] for e in endpoints if e.get("base_url")), "")
    for endpoint in endpoints if base else []:
        if not endpoint.get("base_url"):
            endpoint["base_url"] = base
            endpoint["base_url_note"] = INFERRED_BASE_NOTE

URL_VARIABLE = re.compile(r"\{([A-Za-z][\w-]*)\}")
MESSAGE_HEADING = re.compile(r"^Message\s+(CV\d{2}[_.]\d+(?:\.\d+)?)\s*[–—-]\s*(.+)$", re.IGNORECASE)
CV14_FILE = re.compile(r"CV14_(\d{2})\s+Integration\s+(OMS|WMS)\s+to\s+(OMS|WMS)-(.+?)\s+V(\d+)")
SINGLE_FILE = re.compile(r"^(?:CATVIP\s+)?(CV\d{2})(?=[\s_])")
TITLE_SYSTEMS = re.compile(r"^(?:CV\d{2}\s+)?Interface\s+(.+?)\s+[–—-]\s+(.+)$")
UNKNOWN_MARKS = {"", "?", "tbd", "n/a", "-", "–"}
NO_PARENT_LEVELS = {"root", "—"}


# ---------------------------------------------------------------- helpers

def clean(text):
    return re.sub(r"\s+", " ", text or "").strip()


def distinct_cells(row):
    cells, seen = [], set()
    for cell in row.cells:
        if cell._tc in seen:
            continue
        seen.add(cell._tc)
        cells.append(cell)
    return cells


def row_texts(row):
    return [clean(c.text) for c in distinct_cells(row)]


def row_lines(row, index):
    """Non-empty paragraphs/line breaks of one cell (the template packs 'Key: value' lines in one cell)."""
    cells = distinct_cells(row)
    if index >= len(cells):
        return []
    return [clean(line) for line in cells[index].text.split("\n") if clean(line)]


def humanize(path):
    words = []
    for segment in path.replace("[]", "").split(".")[-3:]:
        words.extend(re.sub(r"([a-z0-9])([A-Z])", r"\1 \2", segment).replace("_", " ").split())
    deduped = [w for i, w in enumerate(words) if i == 0 or w.lower() != words[i - 1].lower()]
    return " ".join(deduped).title()


def norm_path(path):
    return (path or "").replace("[]", "").strip().lower()


def key_values(lines, keys):
    """'Key: value' lines -> {lower key: value}; lines without a known key continue the previous value."""
    pattern = re.compile(r"^(%s)\s*:\s*(.*)$" % "|".join(re.escape(k) for k in keys), re.IGNORECASE)
    found, current = {}, None
    for line in lines:
        match = pattern.match(line)
        if match:
            current = match.group(1).lower()
            found[current] = match.group(2).strip()
        elif current:
            found[current] = clean(f"{found[current]} {line}")
    return found


def split_note(text):
    """'rule text (note)' -> ('rule text', 'note'); only a trailing parenthetical becomes the note."""
    match = re.match(r"^(.*?)\s*\(([^()]*)\)\s*$", text)
    if match and match.group(1):
        return match.group(1).strip(), match.group(2).strip()
    return text.strip(), ""


# ---------------------------------------------------------------- document walk

def new_message(msg_id, name):
    return {
        "id": msg_id, "name": name, "refs": {}, "fields": [], "mapping": [], "command_options": {},
        "reference_values": None, "behaviours": {}, "example_lines": [], "example": None, "response_tables": [],
    }


def field_header(head):
    """(index of the Field column, index of an optional 'Payload Level' column before it) when `head` is a field table header."""
    for i, name in enumerate(head):
        if name in ("field", "field name") and len(head) >= i + 5 and "type" in head[i + 1]:
            return i, (i - 1 if i and head[i - 1].startswith("payload level") else None)
    return None


def classify_table(table):
    rows = [row_texts(r) for r in table.rows]
    if not rows:
        return "empty", rows
    head = [h.lower() for h in rows[0]]
    if head[:2] == ["property", "value"]:
        return "versions", rows
    if head[:2] == ["ref", "item"]:
        return "ref", rows
    if head[0] == "message id":
        return "catalog", rows
    if head[0] == "reference":
        return "links", rows
    if field_header(head):
        return "fields", rows
    if "(source)" in head[0]:
        return "mapping", rows
    if head[0] == "request field":
        return "command_options", rows
    if head[0].startswith("property value") or head[0] == "value":
        return "reference_values", rows
    if head[:2] == ["endpoint", "behaviour"]:
        return "behaviours", rows
    if head[0] == "#":
        return "appendix", rows
    return "other", rows


def walk_document(doc):
    info = {
        "front": [], "versions": {}, "links": {}, "refs": {}, "catalog": [], "messages": [],
        "appendix": [], "other_tables": [], "common_tables": {},
    }
    current = None  # message being filled; None = document level
    capture_example = False
    caption = ""  # last body paragraph: names the field table that follows ("Request body: X", "Visit (response of ...)")
    for element in doc.element.body.iterchildren():
        tag = element.tag.split("}")[1]
        if tag == "p":
            paragraph = Paragraph(element, doc)
            text = clean(paragraph.text)
            style = paragraph.style.name or ""
            if style.startswith("Heading"):
                capture_example = False
                if style.startswith("Heading 1"):
                    current = None
                match = MESSAGE_HEADING.match(text) if style.startswith("Heading 2") else None
                if match:
                    current = new_message(match.group(1).upper(), clean(match.group(2)))
                    info["messages"].append(current)
                elif style.startswith("Heading 2"):
                    current = None
                continue
            if not text:
                continue
            caption = text
            if not info["messages"] and not info["versions"] and not info["refs"] and len(info["front"]) < 3:
                info["front"].append(text)
            elif current is not None and re.match(r"^2\.9\.\d+\b", text):
                capture_example = re.match(r"^2\.9\.1\b", text) is not None
            elif current is not None and capture_example:
                current["example_lines"].append(paragraph.text)
        elif tag == "tbl":
            kind, rows = classify_table(Table(element, doc))
            if kind == "versions":
                info["versions"] = {slugify(r[0]): r[1] for r in rows[1:] if len(r) > 1 and r[0]}
            elif kind == "links":
                info["links"].update({r[0].lower(): r[1] for r in rows[1:] if len(r) > 1 and r[0]})
            elif kind == "catalog":
                info["catalog"] = [dict(zip(("id", "name", "method_url", "purpose"), r)) for r in rows[1:] if r and r[0]]
            elif kind == "appendix":
                info["appendix"] = [r for r in rows[1:] if any(c for c in r[1:])]
            elif kind == "ref":
                scope = current["refs"] if current is not None else info["refs"]
                for row in Table(element, doc).rows[1:]:
                    cells = row_texts(row)
                    if len(cells) >= 4 and cells[0]:
                        scope[cells[0]] = {"item": cells[1], "status": cells[2], "lines": row_lines(row, 3)}
            elif current is not None:
                if kind == "fields" and caption.lower().startswith("response"):
                    current["response_tables"].append(parse_field_rows(rows))
                elif kind == "fields":
                    current["fields"].extend(parse_field_rows(rows))
                elif kind == "mapping":
                    current["mapping"] = {"header": rows[0], "rows": rows[1:]}
                elif kind == "command_options":
                    current["command_options"] = {r[0]: r[1] for r in rows[1:] if len(r) > 1}
                elif kind == "reference_values":
                    current["reference_values"] = [r[0] for r in rows[1:] if r and r[0]]
                elif kind == "behaviours":
                    current["behaviours"] = {r[0]: r[1] for r in rows[1:] if len(r) > 1}
            elif kind == "fields":
                name = re.match(r"[A-Za-z]\w*", caption)
                if name:
                    info["common_tables"][name.group(0)] = parse_field_rows(rows)
            else:
                info["other_tables"].append(rows[0])
    for message in info["messages"]:
        message["example"] = loads_example(message["example_lines"])
    return info


def parse_field_rows(rows):
    """Field table (header row first) -> field rows. A payload level is kept only when the table has a 'Payload Level'
    column; then `path` is level + name (unless the name already starts with the level) and `name` stays as written."""
    field_i, level_i = field_header([h.lower() for h in rows[0]])
    parsed = []
    for cells in rows[1:]:
        if len(cells) < field_i + 4 or not cells[field_i]:
            continue
        cells = cells + [""] * (field_i + 6 - len(cells))
        name = cells[field_i]
        level = cells[level_i] if level_i is not None and cells[level_i].lower() not in UNKNOWN_MARKS | NO_PARENT_LEVELS else ""
        path = name if not level or name == level or name.startswith(level + ".") else f"{level}.{name}"
        row = {
            "path": path, "name": name, "type": cells[field_i + 1], "format": cells[field_i + 2],
            "status": cells[field_i + 3].lower(), "card": cells[field_i + 4], "description": cells[field_i + 5],
        }
        if level:
            row["level"] = level
        parsed.append(row)
    return parsed


def loads_example(lines):
    text = "\n".join(re.sub(r"\s//.*$", "", line) for line in lines).strip()
    if not text:
        return None
    try:
        return json.loads(text)
    except ValueError:
        return False


# ---------------------------------------------------------------- field resolution

def parse_type(type_raw, format_raw, description, reference_values):
    """-> (is_array, data_type, format, allowed_values). Types the field schema lacks (object) fall back to string."""
    text = clean(type_raw).lower()
    fmt_raw = clean(format_raw).lower()
    array = text.startswith("array")
    base = re.sub(r"^array of\s+", "", text)
    base = "string" if base == "array" else base
    if base.endswith("(enum)"):
        base = "enum"
    data_type, fmt, allowed = "string", None, None
    if base in ("integer", "boolean"):
        data_type = base
    elif base == "number":
        data_type = "decimal"
    elif base == "enum":
        data_type = "enum"
    if fmt_raw == "date-time":
        data_type, fmt = "datetime", "ISO 8601"
    elif fmt_raw == "date":
        data_type, fmt = "date", "ISO 8601"
    elif fmt_raw == "uuid":
        fmt = "uuid"
    elif fmt_raw == "double":
        fmt = "double"
    elif fmt_raw == "enum":
        data_type = "enum"
    length = re.search(r"max\s*(\d+)", fmt_raw)
    if length:
        fmt = f"max length {length.group(1)}"
    if data_type == "enum":
        listed = re.search(r"allowed values?\s*:\s*(.+?)(?:\.\s|\.?\s*$)", description or "", re.IGNORECASE)
        if listed:
            allowed = [v.strip() for v in listed.group(1).split(",") if v.strip()]
        elif reference_values:
            allowed = list(reference_values)
        if not allowed:
            data_type = "string"
    return array, data_type, fmt, allowed


def status_of(raw):
    raw = (raw or "").strip().lower()
    if raw == "required":
        return "mandatory"
    if raw == "conditional":
        return "conditional"
    return "optional"


def default_of(card):
    match = re.search(r"default:\s*(\S+)", card or "", re.IGNORECASE)
    return match.group(1) if match else ""


def join_descriptions(existing, new):
    """Every distinct description of a field, separated by ' | '; TBD only while nothing else is known."""
    if new == "TBD" or new in existing.split(" | "):
        return existing
    return new if existing == "TBD" else f"{existing} | {new}"


def resolve_message_leaves(message):
    """Leaf rows of one message: containers (object rows that have child rows) are dropped, but their
    Required status is folded into each descendant's `required` (a required child of an optional parent is not required)."""
    rows = message["fields"]
    by_path = {norm_path(r["path"]): r for r in rows}
    leaves, childless_objects = [], []
    for row in rows:
        key = norm_path(row["path"])
        has_children = any(norm_path(o["path"]).startswith(key + ".") for o in rows)
        is_object = clean(row["type"]).lower() in ("object", "array of object")
        if is_object and has_children:
            continue
        if is_object:
            childless_objects.append(row["path"])
        parts = key.split(".")
        ancestors = [by_path.get(".".join(parts[:i])) for i in range(1, len(parts))]
        row = dict(row)
        row["parent_required"] = all(a["status"] == "required" for a in ancestors if a is not None)
        leaves.append(row)
    return leaves, childless_objects


def andsoft_side(mapping):
    """Index of the OMS (AndSoft) column in the mapping table header, and of the source column."""
    header = [h.lower() for h in mapping.get("header", [])]
    oms = next((i for i, h in enumerate(header) if h.startswith("oms")), None)
    source = next((i for i, h in enumerate(header) if "(source)" in h), 0)
    return oms, source


def mapping_lookup(message):
    """normalised target-side path -> {'andsoft_field', 'source_field', 'note'} for the known (non-'?') cells."""
    mapping = message["mapping"]
    if not mapping:
        return {}
    oms_i, source_i = andsoft_side(mapping)
    target_i = 1 - source_i if source_i in (0, 1) else 1
    result = {}
    for cells in mapping["rows"]:
        cells = cells + [""] * (3 - len(cells))
        if len(cells) < 2:
            continue
        # The payload path is the WMS-side column; the OMS-side column holds the AndSoft field once filled in.
        wms_i = 1 - oms_i if oms_i in (0, 1) else target_i
        path = cells[wms_i]
        entry = {}
        if clean(cells[wms_i]).lower() not in UNKNOWN_MARKS:
            entry["wms_field"] = clean(cells[wms_i])
        if oms_i is not None and clean(cells[oms_i]).lower() not in UNKNOWN_MARKS:
            entry["andsoft_field"] = clean(cells[oms_i])
            entry["oms_field"] = clean(cells[oms_i])
        if clean(cells[source_i]).lower() not in UNKNOWN_MARKS and norm_path(cells[source_i]) != norm_path(path):
            entry["source_field"] = clean(cells[source_i])
        if len(cells) > 2 and clean(cells[2]):
            entry["note"] = clean(cells[2])
        result[norm_path(path)] = entry
    for field, option in message["command_options"].items():
        result.setdefault(norm_path(field), {}).setdefault("note", f"WMS command option: {option}")
    return result


def build_fields(messages, source_system, family="cv14"):
    """Merge every leaf (across messages) into glossary fields keyed by field_id plus interface field references."""
    fields, refs, notes = {}, {}, {"childless": [], "conflicts": [], "unmapped": 0, "unmapped_fields": {}, "mapped": 0, "required_differs": []}
    for message in messages:
        leaves, childless = resolve_message_leaves(message)
        notes["childless"].extend(f"{message['id']}: {p}" for p in childless)
        mapped = mapping_lookup(message)
        message["leaf_paths"] = set()
        for leaf in leaves:
            array, data_type, fmt, allowed = parse_type(leaf["type"], leaf["format"], leaf["description"], message["reference_values"])
            path = leaf["path"] + ("[]" if array and not leaf["path"].endswith("[]") else "")
            fid = f"{family}-{slugify(norm_path(path))}"
            description = leaf["description"]
            default = default_of(leaf["card"])
            if default and "default" not in description.lower():
                description = f"{description} Default: {default}.".strip()
            extra = mapped.get(norm_path(leaf["path"]), {})
            if extra.get("note"):
                description = f"{description} {extra['note']}.".strip().replace("..", ".")
            description = description or "TBD"
            record = fields.get(fid)
            if record is None:
                record = {
                    "field_id": fid, "leaf_name": leaf["path"], "name": humanize(path), "description": description,
                    "data_type": data_type, "status": status_of(leaf["status"]), "source_system": source_system,
                    "quality_rules": [], "_statuses": set(), "field_name": leaf["name"],
                }
                if leaf.get("level"):
                    record["payload_level"] = leaf["level"]
                if fmt:
                    record["format"] = fmt
                if allowed:
                    record["allowed_values"] = allowed
                fields[fid] = record
            else:
                record["description"] = join_descriptions(record["description"], description)
                if (record["data_type"], record.get("format")) != (data_type, fmt):
                    notes["conflicts"].append(
                        f"`{path}` is {record['data_type']}/{record.get('format')} in an earlier message but {data_type}/{fmt} in {message['id']}")
            record["_statuses"].add(status_of(leaf["status"]))
            for side in ("oms_field", "wms_field"):
                if extra.get(side):
                    record.setdefault(side, extra[side])
            key = (fid, "request", path)
            required = leaf["status"] == "required" and leaf["parent_required"]
            ref = refs.setdefault(key, {
                "field_id": fid, "leaf_name": leaf["path"], "required": required, "io": "request", "path": path,
                "endpoints": [], "_required_by": {},
            })
            ref["_required_by"][message["name"]] = required
            ref["required"] = ref["required"] and required
            if message["name"] not in ref["endpoints"]:
                ref["endpoints"].append(message["name"])
            for target, source_key in (("source_field", "source_field"), ("andsoft_field", "andsoft_field"), ("target_field", "note")):
                if extra.get(source_key):
                    ref.setdefault(target, extra[source_key])
            if extra:
                notes["mapped"] += 1
            else:
                notes["unmapped"] += 1
                notes["unmapped_fields"].setdefault(fid, leaf["path"])
            message["leaf_paths"].add(norm_path(path))
        for response in message.get("response_fields", []):
            fid = f"{family}-{slugify(response['path'])}"
            record = fields.setdefault(fid, {
                "field_id": fid, "leaf_name": response["path"], "name": humanize(response["path"]),
                "description": response["description"], "data_type": response["data_type"],
                "status": "optional" if not response["required"] else "mandatory", "source_system": "WMS",
                "quality_rules": [], "_statuses": {"optional" if not response["required"] else "mandatory"},
                **({"format": response["format"]} if response["format"] else {}),
                **({"allowed_values": response["allowed_values"]} if response.get("allowed_values") else {}),
                **({"field_name": response["name"]} if response.get("name") else {}),
                **({"payload_level": response["level"]} if response.get("level") else {}),
            })
            record["description"] = join_descriptions(record["description"], response["description"])
            ref = refs.setdefault((fid, "response", response["path"]), {
                "field_id": fid, "leaf_name": response["path"], "required": response["required"], "io": "response",
                "path": response["path"], "endpoints": [], "_required_by": {},
            })
            if message["name"] not in ref["endpoints"]:
                ref["endpoints"].append(message["name"])
    for record in fields.values():
        statuses = record.pop("_statuses")
        record["status"] = statuses.pop() if len(statuses) == 1 else "conditional"
    interface_refs = []
    for ref in refs.values():
        required_by = ref.pop("_required_by")
        if len(set(required_by.values())) > 1:
            notes["required_differs"].append(
                f"`{ref['path']}`: required in {', '.join(m for m, r in required_by.items() if r)}; "
                f"optional/conditional in {', '.join(m for m, r in required_by.items() if not r)}")
        interface_refs.append(ref)
    return fields, interface_refs, notes


# ---------------------------------------------------------------- message-level content

def parse_response_body(message):
    """'Confirmation (HTTP 200): messageId (string (uuid), optional) - ...' -> response field dicts."""
    lines = message["refs"].get("2.3.2", {}).get("lines", [])
    found = []
    for line in lines:
        match = re.search(
            r"Confirmation\s*\(HTTP\s*(\d{3})\)\s*:\s*(\w+)\s*\(([a-z]+)(?:\s*\(([^)]*)\))?\s*,\s*(optional|required)\)(?:\s*[–—-]\s*([^;.]+))?",
            line, re.IGNORECASE)
        if match:
            _, name, base, fmt, req, text = match.groups()
            data_type = "string" if base.lower() == "string" else base.lower()
            found.append({
                "path": name, "data_type": data_type, "format": (fmt or "").strip() or None,
                "required": req.lower() == "required",
                "description": (text.strip().rstrip(".") + ".") if text and text.strip() else "TBD",
            })
    return found


def response_table_fields(rows):
    """Leaf rows of a response field table -> response field dicts (same shape as parse_response_body)."""
    leaves, _ = resolve_message_leaves({"fields": rows})
    found = []
    for leaf in leaves:
        array, data_type, fmt, allowed = parse_type(leaf["type"], leaf["format"], leaf["description"], None)
        found.append({
            "path": leaf["path"] + ("[]" if array and not leaf["path"].endswith("[]") else ""),
            "data_type": data_type, "format": fmt, "allowed_values": allowed, "name": leaf["name"], "level": leaf.get("level"),
            "required": leaf["status"] == "required" and leaf["parent_required"],
            "description": leaf["description"] or "TBD",
        })
    return found


def parse_response_tables(message, common_tables):
    """Response fields of the message's own 'Response body' tables and of the common tables its 2.3.2 refers to
    (`see table "Visit" in the common section`)."""
    tables = list(message["response_tables"])
    text = " ".join(message["refs"].get("2.3.2", {}).get("lines", []))
    tables += [common_tables[name] for name in re.findall(r'table\s+"([A-Za-z]\w*)"', text) if name in common_tables]
    return [field for rows in tables for field in response_table_fields(rows)]


# ---------------------------------------------------------------- JSON example check

def example_paths(node, prefix=""):
    if isinstance(node, dict):
        for key, value in node.items():
            yield from example_paths(value, f"{prefix}{key}.")
    elif isinstance(node, list):
        if node:
            yield from example_paths(node[0], prefix[:-1] + "[].")
    else:
        yield prefix[:-1]


def example_gaps(message):
    if not message["example"]:
        return []
    documented = message.get("leaf_paths", set())
    containers = {norm_path(f["path"]) for f in message["fields"]}
    gaps = []
    for path in sorted(set(example_paths(message["example"]))):
        plain = norm_path(path)
        if plain and plain not in documented and plain not in containers:
            gaps.append(f"{message['id']}: `{path}` is in the JSON example but not in the field table")
    return gaps


# ---------------------------------------------------------------- interface assembly

def system_token(name):
    return re.sub(r"[^A-Z0-9]+", "", name.upper())


def identify(path, doc):
    """-> (interface id, name, source system, target system, family) from the file name (CV14_NN documents, one
    interface per document) or, for single-interface documents (CV03, CV16, CV19), from the CVnn prefix and the
    'Interface <source> - <target>' title line."""
    match = CV14_FILE.search(path.stem)
    if match:
        number, source, target, doc_name, _ = match.groups()
        doc_snake = re.sub(r"(?<=[a-z0-9])(?=[A-Z])", "_", doc_name).upper()
        return f"CV14_{number}", f"CV14_{number}_{source}_2_{target}_{doc_snake}", source, target, "cv14"
    match = SINGLE_FILE.match(path.stem)
    if not match:
        raise ValueError(f"Unexpected file name: {path.name}")
    prefix = match.group(1).upper()
    titles = (TITLE_SYSTEMS.match(clean(p.text)) for p in doc.paragraphs[:8])
    title = next((t for t in titles if t), None)
    if not title:
        raise ValueError(f"{path.name}: no 'Interface <source> - <target>' title line to read the systems from.")
    source, target = clean(title.group(1)), clean(title.group(2))
    return prefix, f"{prefix}_{system_token(source)}_2_{system_token(target)}", source, target, prefix.lower()


MANDATORY_MARK = {"mandatory": "M", "conditional": "C", "optional": "O"}


def stored_field(record, interface_id):
    """The field as stored, in the common field schema: the workbook-style common values.
    field_name is the Field cell as written; payload_level is stored only when the table has a 'Payload Level' column."""
    format_parts = [record["format"]] if record.get("format") else []
    if record.get("allowed_values"):
        format_parts.append("Allowed: " + ", ".join(record["allowed_values"]))
    stored = {
        "field_id": record["field_id"], "field_name": record.get("field_name") or record["leaf_name"], "data_type": record["data_type"],
        "mandatory": {interface_id: MANDATORY_MARK[record["status"]]}, "description": record["description"],
    }
    if format_parts:
        stored["format_allowed_values"] = "; ".join(format_parts)
    if record.get("quality_rules"):
        stored["constraints_validation"] = {interface_id: "; ".join(record["quality_rules"])}
    if record.get("payload_level"):
        stored["payload_level"] = record["payload_level"]
    return stored


INTERFACE_KEYS = ("id", "name", "source_system", "target_system", "method", "endpoint_url", "base_url",
                  "ticket_pr", "yaml_specification", "fields")
ENDPOINT_KEYS = ("name", "method", "path", "url")
REFERENCE_KEYS = ("field_id", "leaf_name", "required", "io", "path", "fixed_value")


def stored_interface(iface):
    """The interface record as stored: identity, systems, endpoints, field references and the three document links.
    The full record stays in memory for the review report."""
    record = {k: iface[k] for k in INTERFACE_KEYS if k in iface}
    record["endpoints"] = [{k: e[k] for k in ENDPOINT_KEYS if k in e} for e in iface["endpoints"]]
    record["fields"] = [{k: ref[k] for k in REFERENCE_KEYS if k in ref} for ref in iface["fields"]]
    return record


def common_base_url(info):
    """Base URL given once for the whole document ('Base URL: https://{server}/rest/{mandant}/catgate' in the common rows)."""
    for ref in ("2.2.2", "2.11.2"):
        match = re.search(r"Base URL:\s*(\S+)", " ".join(info["refs"].get(ref, {}).get("lines", [])))
        if match and match.group(1).upper() != "TBD":
            return match.group(1)
    return ""


def build_endpoint_records(info):
    """One record per message: name, method, path, url, base_url (plus the message id and request model for the review report)."""
    records = []
    for message in info["messages"]:
        refs = message["refs"]
        operation = key_values(refs.get("2.2.1", {}).get("lines", []), ["Endpoint", "HTTP method", "Base URL", "operationId"])
        path = operation.get("endpoint", "")
        base = (operation.get("base url") or common_base_url(info)).rstrip("/")
        message["catalog"] = next((c for c in info["catalog"] if c["id"].upper() == message["id"]), {})
        record = {
            "name": message["name"], "message_id": message["id"],
            "method": (operation.get("http method") or "POST").upper(), "path": path,
            "url": f"{base}{path}" if base else path,
        }
        if base:
            record["base_url"] = base
        body = re.match(r"^Request body:\s*([A-Za-z0-9_]+)", " ".join(refs.get("2.3.1", {}).get("lines", [])))
        record["message_models"] = [body.group(1)] if body else []
        records.append(record)
    inherit_base_urls(records)
    for record in records:
        record.setdefault("base_url", "TBD")
    return records


def extract_one(docx_path, interface_id=None, name=None, out_dir=None, domains_dir=Path("domains")):
    docx_path = Path(docx_path)
    doc = Document(str(docx_path))
    default_id, default_name, source_system, target_system, family = identify(docx_path, doc)
    interface_id = interface_id or default_id
    name = name or default_name
    out_dir = Path(out_dir) if out_dir else domains_dir / name.lower()

    info = walk_document(doc)
    messages = info["messages"]
    if not messages:
        raise RuntimeError(f"{docx_path.name}: no 'Message CVnn...' section found - not a VLI3-template document.")
    for message in messages:
        message["response_fields"] = parse_response_body(message) + parse_response_tables(message, info["common_tables"])

    fields, interface_fields, notes = build_fields(messages, source_system, family)
    if not fields:
        raise RuntimeError(f"{docx_path.name}: no payload fields could be extracted.")

    endpoint_records = build_endpoint_records(info)
    primary = endpoint_records[0]
    iface = {
        "id": interface_id, "name": name, "source_system": source_system, "target_system": target_system,
        "method": primary["method"], "endpoint_url": primary["url"], "base_url": primary["base_url"],
    }
    ticket = info["versions"].get("ticket-pr") or info["links"].get("jira ticket")
    if ticket and ticket.strip().upper() != "TBD":
        iface["ticket_pr"] = ticket
    iface["yaml_specification"] = info["links"].get("openapi / yaml specification") or "TBD"
    iface.update({"endpoints": endpoint_records, "fields": interface_fields})

    out_dir.mkdir(parents=True, exist_ok=True)
    header = f"# AUTO-GENERATED DRAFT from {docx_path.name} - review before promoting.\n"
    with (out_dir / "fields.draft.yaml").open("w", encoding="utf-8") as fh:
        fh.write(f"{header}# Domain: {name}\n\n")
        yaml.safe_dump({"fields": [stored_field(r, interface_id) for r in fields.values()]}, fh, sort_keys=False, allow_unicode=True, width=100)
    with (out_dir / "interfaces.draft.yaml").open("w", encoding="utf-8") as fh:
        fh.write(f"{header}\n")
        yaml.safe_dump({"interfaces": [stored_interface(iface)]}, fh, sort_keys=False, allow_unicode=True, width=100)
    identity = key_values(info["refs"].get("1.1.1", {}).get("lines", []), ["Interface ID", "Name", "Description", "Version"])
    write_review_report(out_dir / "REVIEW_REPORT.md", docx_path, name, iface, info, identity, fields, notes, family)
    print(f"{interface_id}: {len(endpoint_records)} message(s), {len(fields)} field(s) -> {out_dir}")
    return iface


def write_review_report(path, docx_path, name, iface, info, identity, fields, notes, family):
    endpoint_records = iface["endpoints"]
    messages = info["messages"]
    declared = re.match(r"^(\d+)\s+message", " ".join(info["refs"].get("1.4.1", {}).get("lines", [])))
    lines = [f"# Extraction review report - {name}", "", f"Source document: `{docx_path.name}`", ""]
    lines += [
        f"- Interface: **{iface['source_system']} -> {iface['target_system']}**",
        f"- Messages found: **{len(messages)}**; document declares: **{declared.group(1) if declared else 'n/a'}**; catalog rows: **{len(info['catalog'])}**",
        f"- Unique glossary fields extracted: **{len(fields)}** ({len(iface['fields'])} interface field reference(s))",
        "", "## Messages", "",
    ]
    for e in endpoint_records:
        lines.append(f"- **{e['message_id']} {e['name']}**: `{e['method']} {e['url']}` - model: {', '.join(e['message_models']) or 'none'}; "
                     f"{len([f for f in iface['fields'] if e['name'] in f['endpoints'] and f['io'] == 'request'])} request field(s)")
    lines += ["", "## Needs human review before promoting", ""]
    for fid, field_path in notes["unmapped_fields"].items() if family == "cv14" else []:
        lines.append(f"- `{fid}` (path `{field_path}`): OMS field not supplied in the template (shown as '?' or TBD) - confirm with AndSoft before build.")
    lines += ["", "## Defaults applied automatically (confirm or correct)", ""]
    if declared and int(declared.group(1)) != len(messages):
        lines.append(f"- The document declares {declared.group(1)} message(s) but {len(messages)} message section(s) were found.")
    if identity.get("interface id") and identity["interface id"] != iface["id"]:
        lines.append(f"- Interface ID in section 1.1.1 (`{identity['interface id']}`) differs from the file name (`{iface['id']}`).")
    for message in messages:
        catalog = message.get("catalog") or {}
        endpoint = next((e for e in endpoint_records if e["message_id"] == message["id"]), None)
        if not catalog:
            lines.append(f"- {message['id']} is not listed in the message catalog table.")
        elif endpoint and catalog.get("method_url", "").replace(" ", "") != f"{endpoint['method']}{endpoint['path']}".replace(" ", ""):
            lines.append(f"- {message['id']}: catalog says `{catalog.get('method_url')}` but section 2.2.1 says `{endpoint['method']} {endpoint['path']}`.")
        if not message["fields"]:
            lines.append(f"- {message['id']}: no field table found.")
        if message["example"] is False:
            lines.append(f"- {message['id']}: the 2.9.1 JSON example could not be parsed.")
    without_example = [m["id"] for m in messages if m["example"] is None]
    if without_example:
        lines.append(f"- No 2.9.1 JSON example for: {', '.join(without_example)} (field table could not be cross-checked).")
    variables = sorted({v for e in endpoint_records for v in URL_VARIABLE.findall(e["url"])})
    if variables:
        lines.append(f"- URL variables with no value in the document: {', '.join('`{' + v + '}`' for v in variables)}. Real host / tenant values must come from INFORM / the customer.")
    inferred = [e["message_id"] for e in endpoint_records if e.get("base_url_note", "").startswith("Inferred")]
    if inferred:
        lines.append("- `base_url` inferred from another message (no URL in the document for it); confirm: " + ", ".join(inferred))
    if any(e["base_url"] == "TBD" for e in endpoint_records):
        lines.append("- No base URL (stored as `TBD`) for: " + ", ".join(e["message_id"] for e in endpoint_records if e["base_url"] == "TBD") + ".")
    if notes["childless"]:
        lines.append("- Object rows without child rows (stored as string fields): " + "; ".join(f"`{p}`" for p in notes["childless"]))
    for text in notes["conflicts"]:
        lines.append(f"- Type conflict between messages: {text}")
    if notes["required_differs"]:
        lines.append("- Requiredness differs between messages (interface field marked required only if required everywhere):")
        lines += [f"  - {t}" for t in notes["required_differs"]]
    gaps = [g for m in messages for g in example_gaps(m)]
    if gaps:
        lines += ["", "## JSON example vs field table", ""] + [f"- {g}" for g in gaps]
    lines.append("")
    path.write_text("\n".join(lines), encoding="utf-8")


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("docx_path", nargs="?")
    parser.add_argument("--all", action="store_true", help="extract every VLI3-template Word document (*.docx) in --source-dir")
    parser.add_argument("--source-dir", default="source_docs")
    parser.add_argument("--domains-dir", default="domains")
    parser.add_argument("--id")
    parser.add_argument("--name")
    parser.add_argument("--out-dir")
    args = parser.parse_args()

    if args.all:
        paths = sorted(p for p in Path(args.source_dir).glob("*.docx") if not p.name.startswith("~$"))
        if not paths:
            sys.exit(f"No Word documents found in {args.source_dir}")
        for path in paths:
            extract_one(path, domains_dir=Path(args.domains_dir))
    elif args.docx_path:
        extract_one(args.docx_path, args.id, args.name, args.out_dir, Path(args.domains_dir))
    else:
        parser.error("give a docx path or --all")


if __name__ == "__main__":
    main()
