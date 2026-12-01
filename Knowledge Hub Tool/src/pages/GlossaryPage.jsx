import { Fragment, useMemo, useState } from "react";
import { Link, useSearchParams } from "react-router-dom";
import { FIELDS, INTERFACES } from "../data/exampleData";
import { KV } from "../components/DetailParts";

const USED_IN_PREVIEW = 3;
const INTERFACE_BY_ID = Object.fromEntries(INTERFACES.map((i) => [i.id, i]));
const FIELD_BY_ID = Object.fromEntries(FIELDS.map((f) => [f.id, f]));

// The search matches the field name only (not ids, descriptions, rules or other values).
const SEARCH_INDEX = new Map(FIELDS.map((f) => [f.id, (f.leafName || f.id).toLowerCase()]));

// "Payload Level - field name"; just the field name when the source gives no payload level.
function fieldTitle(field) {
  const level = field.payloadLevel;
  const name = field.leafName || field.id;
  return level && level !== "—" ? `${level} - ${name}` : name;
}

function UsedIn({ ids }) {
  const shown = ids.slice(0, USED_IN_PREVIEW);
  const hidden = ids.length - shown.length;
  return (
    <div className="used-list">
      {shown.map((id) => (
        <Link
          key={id}
          className="used-chip"
          title={INTERFACE_BY_ID[id]?.name || id}
          to={`/interfaces?id=${id}`}
          onClick={(e) => e.stopPropagation()}
        >
          {id}
        </Link>
      ))}
      {hidden > 0 && <span className="more-chip">+{hidden}</span>}
    </div>
  );
}

function validationRulesText(rules) {
  return (rules || [])
    .map((r) => [r.rule, [r.errorCode, r.errorMessage].filter(Boolean).join(" ")].filter(Boolean).join(" — "))
    .join("; ");
}

// A per-interface object {interface id: value}: the bare value when it is the same everywhere, else "CV09_01: x; CV09_02: y".
function perInterfaceText(values) {
  const entries = Object.entries(values || {});
  if (new Set(entries.map(([, value]) => value)).size <= 1) return entries[0]?.[1] || "";
  return entries.map(([id, value]) => `${id}: ${value}`).join("; ");
}

function FieldDetail({ field }) {
  const rows = [
    ["Description", field.definition],
    ["Data type", field.dataType],
    ["Length", field.length],
    ["Allowed values", field.allowedValues],
    ...(field.idempotent !== undefined ? [["Idempotency check", field.idempotent ? "Yes" : "No"]] : []),
    ["Example value", perInterfaceText(field.exampleValue)],
    ["Source system", field.sourceSystem],
    ["Target systems", field.targetSystems],
    ["AndSoft field", field.andsoftField],
    ["Validation rules", validationRulesText(field.validationRules)],
  ].filter(([, value]) => value && value !== "—");
  return (
    <div className="detail field-detail">
      <div className="detail-head">
        <div>
          <div className="detail-title">{fieldTitle(field)}</div>
        </div>
      </div>
      <KV rows={rows} />
    </div>
  );
}

export default function GlossaryPage() {
  const [searchParams, setSearchParams] = useSearchParams();
  const deepLinkId = searchParams.get("field");
  const deepLinkField = FIELD_BY_ID[deepLinkId];
  const [query, setQuery] = useState("");
  const [interfaceId, setInterfaceId] = useState("");
  const [openId, setOpenId] = useState(deepLinkId);
  const [lastDeepLinkId, setLastDeepLinkId] = useState(deepLinkId);

  if (lastDeepLinkId !== deepLinkId) {
    setLastDeepLinkId(deepLinkId);
    setOpenId(deepLinkId);
  }

  const filtered = useMemo(() => {
    if (deepLinkField) return [deepLinkField];
    const q = query.trim().toLowerCase();
    if (!q && !interfaceId) return [];
    return FIELDS.filter((field) => {
      if (q && !SEARCH_INDEX.get(field.id).includes(q)) return false;
      if (interfaceId && !field.usedIn.includes(interfaceId)) return false;
      return true;
    });
  }, [deepLinkField, query, interfaceId]);

  const hasFilter = Boolean(deepLinkField || query.trim() || interfaceId);

  const resetView = () => {
    setOpenId(null);
  };

  const clearAll = () => {
    setQuery("");
    setInterfaceId("");
    resetView();
    if (deepLinkField) setSearchParams({});
  };

  return (
    <>
      <div className="panel-head">
        <h2>Glossary — Field-Level Data Dictionary</h2>
        <div className="hint">{FIELDS.length} fields</div>
      </div>
      <div className="search">
        <input
          type="search"
          aria-label="Search glossary fields"
          placeholder="Search by field name… e.g. externalTripId"
          value={query}
          onChange={(e) => {
            setQuery(e.target.value);
            resetView();
          }}
        />
        <select
          className="filter-select"
          aria-label="Filter glossary by interface"
          value={interfaceId}
          onChange={(e) => {
            setInterfaceId(e.target.value);
            resetView();
          }}
        >
          <option value="">Choose an interface</option>
          {INTERFACES.map((iface) => (
            <option key={iface.id} value={iface.id}>
              {iface.id} — {iface.name}
            </option>
          ))}
        </select>
        {hasFilter && (
          <button type="button" className="search-clear" onClick={clearAll}>
            Clear
          </button>
        )}
      </div>
      <div className="glossary-results-meta" aria-live="polite">
        {deepLinkField
          ? "Showing the field you followed from an interface"
          : hasFilter
            ? `${filtered.length} ${filtered.length === 1 ? "field" : "fields"} found`
            : "Choose an interface or search to view fields"}
      </div>
      {hasFilter && filtered.length === 0 && (
        <div className="no-results">No fields match the current search and filters.</div>
      )}
      {filtered.length > 0 && (
      <div className="table-wrap">
        <table className="glossary-table">
          <thead>
            <tr>
              <th>Field</th>
              <th>Description</th>
              <th>Data type</th>
              <th>Used in</th>
              <th></th>
            </tr>
          </thead>
          <tbody>
            {filtered.map((f) => {
              const isOpen = openId === f.id;
              return (
                <Fragment key={f.id}>
                  <tr
                    className={"grow" + (isOpen ? " sel" : "")}
                    onClick={() => setOpenId(isOpen ? null : f.id)}
                  >
                    <td>
                      <div className="cell-title">{fieldTitle(f)}</div>
                    </td>
                    <td>
                      <div className="clamp-2" title={f.definition}>
                        {f.definition}
                      </div>
                    </td>
                    <td className="fid">{f.dataType}</td>
                    <td>
                      <UsedIn ids={f.usedIn} />
                    </td>
                    <td className="viewlink">{isOpen ? "Hide" : "View"}</td>
                  </tr>
                  {isOpen && (
                    <tr className="detail-row">
                      <td colSpan={5}>
                        <FieldDetail field={f} />
                      </td>
                    </tr>
                  )}
                </Fragment>
              );
            })}
          </tbody>
        </table>
      </div>
      )}
      <div className="foot-note">
        Search matches field names. Combine a search with an interface filter to narrow results. Click a row to see
        its full details.
      </div>
    </>
  );
}
