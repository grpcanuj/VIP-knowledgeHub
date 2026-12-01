import { Fragment, useMemo, useState } from "react";
import { Link, useSearchParams } from "react-router-dom";
import { FIELDS, INTERFACES } from "../data/exampleData";
import { hasYamlSpec, specUrl } from "../data/yamlSpecs";
import { KV } from "../components/DetailParts";
import { mandatoryLabel, mandatoryPill } from "../components/mandatory";

const FIELD_BY_ID = Object.fromEntries(FIELDS.map((f) => [f.id, f]));

function SpecLink({ file }) {
  if (!hasYamlSpec(file)) return <span className="cell-sub">TBD</span>;
  return (
    <a href={specUrl(file)} target="_blank" rel="noopener noreferrer" onClick={(e) => e.stopPropagation()}>
      Open ↗
    </a>
  );
}

function TicketLink({ value }) {
  if (!/^https?:\/\//.test(value || "")) return value;
  return (
    <a href={value} target="_blank" rel="noopener noreferrer">
      Open ↗
    </a>
  );
}

export default function InterfaceIndexPage() {
  const [searchParams] = useSearchParams();
  const idFromQuery = searchParams.get("id");
  const [query, setQuery] = useState("");
  const [openId, setOpenId] = useState(idFromQuery);
  const [lastIdFromQuery, setLastIdFromQuery] = useState(idFromQuery);

  // A "used in" link from the Glossary opens that interface even if this page is already mounted.
  if (lastIdFromQuery !== idFromQuery) {
    setLastIdFromQuery(idFromQuery);
    if (idFromQuery) {
      setOpenId(idFromQuery);
      setQuery("");
    }
  }

  const filtered = useMemo(() => {
    const q = query.trim().toLowerCase();
    return INTERFACES.filter((i) => {
      if (!q) return true;
      return [i.id, i.name, i.source, i.target].some((value) => value.toLowerCase().includes(q));
    });
  }, [query]);

  return (
    <>
      <div className="panel-head">
        <h2>Interface Index — Interface &amp; Message Catalogue</h2>
        <div className="hint">{INTERFACES.length} interfaces</div>
      </div>
      <div className="search">
        <input
          type="search"
          aria-label="Search interfaces"
          placeholder="Search by ID, name, source or target…"
          value={query}
          onChange={(e) => setQuery(e.target.value)}
        />
        {query && (
          <button type="button" className="search-clear" onClick={() => setQuery("")}>
            Clear
          </button>
        )}
      </div>
      <div className="glossary-results-meta" aria-live="polite">
        Showing {filtered.length} of {INTERFACES.length} interfaces. Select a row for operations and fields.
      </div>
      <div className="table-wrap">
        <table>
          <thead>
            <tr>
              <th>ID</th>
              <th>Interface</th>
              <th>Source → Target</th>
              <th>Operations</th>
              <th>Fields</th>
              <th>Spec</th>
              <th></th>
            </tr>
          </thead>
          <tbody>
            {filtered.map((i) => {
              const isOpen = openId === i.id;
              return (
                <Fragment key={i.id}>
                  <tr
                    className={"grow" + (isOpen ? " sel" : "")}
                    onClick={() => setOpenId(isOpen ? null : i.id)}
                    aria-expanded={isOpen}
                  >
                    <td className="fid">{i.id}</td>
                    <td>{i.name}</td>
                    <td>
                      {i.source} → {i.target}
                    </td>
                    <td>{i.endpoints.length}</td>
                    <td>{new Set(i.fields).size}</td>
                    <td>
                      <SpecLink file={i.yamlSpecification} />
                    </td>
                    <td className="viewlink">{isOpen ? "Hide" : "View"}</td>
                  </tr>
                  {isOpen && (
                    <tr className="detail-row">
                      <td colSpan={7}>
                        <InterfaceDetail iface={i} />
                      </td>
                    </tr>
                  )}
                </Fragment>
              );
            })}
            {filtered.length === 0 && (
              <tr>
                <td colSpan={9} className="no-results">
                  No interfaces match the current search and filter.
                </td>
              </tr>
            )}
          </tbody>
        </table>
      </div>
      <div className="foot-note">
        Each interface links to its team's own published spec where one exists. TBD means no spec has been
        linked yet.
      </div>
    </>
  );
}

// Endpoints grouped by base URL, in document order; an interface may span several base URLs.
function endpointGroupsOf(iface) {
  const groups = new Map();
  for (const e of iface.endpoints || []) {
    const base = e.baseUrl || iface.baseUrl || "TBD";
    if (!groups.has(base)) groups.set(base, []);
    groups.get(base).push(e);
  }
  return [...groups].map(([baseUrl, endpoints]) => ({ baseUrl, endpoints }));
}

// Two tables per interface. The leg comes from the workbook's Message / Part column (CV14: request body / confirmation);
// webhook payloads are received requests, and internal (not sent) fields are listed with the request fields, tagged.
const FIELD_GROUPS = [
  { key: "request", label: "Request", ios: ["request", "webhook", "internal"] },
  { key: "response", label: "Response", ios: ["response"] },
];
const IO_TAG = { webhook: "Webhook", internal: "Not sent" };

function InterfaceDetail({ iface }) {
  const groups = endpointGroupsOf(iface);
  const fieldGroups = FIELD_GROUPS.map(({ key, label, ios }) => ({
    key,
    label,
    refs: (iface.fieldRefs || []).filter((ref) => ios.includes(ref.io)),
  }));
  return (
    <div className="detail">
      <div className="detail-head">
        <div>
          <div className="detail-title">{iface.name}</div>
          <div className="detail-sub">
            <span className="fid">{iface.id}</span> · {iface.source} → {iface.target}
          </div>
        </div>
      </div>

      <div className="detail-grid">
        <section className="detail-card">
          <h4>Overview</h4>
          <KV
            rows={[
              ["Base URL", iface.baseUrl],
              ...(iface.ticketPr ? [["Ticket / PR", <TicketLink key="ticket" value={iface.ticketPr} />]] : []),
              [
                "YAML spec",
                hasYamlSpec(iface.yamlSpecification) ? (
                  <a key="spec" href={specUrl(iface.yamlSpecification)} target="_blank" rel="noopener noreferrer">
                    {iface.yamlSpecification} ↗
                  </a>
                ) : (
                  iface.yamlSpecification || "TBD"
                ),
              ],
              ...(iface.usedByRequirement
                ? [["Requirement", <Link key="req" to="/traceability">{iface.usedByRequirement} ↗</Link>]]
                : []),
            ]}
          />
        </section>

        <section className="detail-card wide">
          <h4>Operations ({iface.endpoints.length})</h4>
          {groups.length === 0 && <p>No operations defined.</p>}
          {groups.map((group) => (
            <div key={group.baseUrl}>
              {groups.length > 1 && <div className="sub-title">{group.baseUrl}</div>}
              <div className="scroll-box">
                <table>
                  <thead>
                    <tr>
                      <th>Name</th>
                      <th>Method</th>
                      <th>Path</th>
                      <th>Direction</th>
                      <th>Idempotent</th>
                    </tr>
                  </thead>
                  <tbody>
                    {group.endpoints.map((e, idx) => (
                      <tr key={`${e.name}-${idx}`}>
                        <td>{e.name || "—"}</td>
                        <td>
                          <span className="method">{e.method}</span>
                        </td>
                        <td className="fid">{e.path}</td>
                        <td>{e.direction || iface.direction || "—"}</td>
                        <td>{e.idempotent || "—"}</td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            </div>
          ))}
        </section>

        {fieldGroups.map(({ key, label, refs }) => (
          <section className="detail-card wide" key={key}>
            <h4>
              {label} ({refs.length})
            </h4>
            {refs.length === 0 && <p>No {label.toLowerCase()} fields.</p>}
            {refs.length > 0 && (
            <div className="scroll-box">
              <table>
                <thead>
                  <tr>
                    <th>Field</th>
                    <th>Data type</th>
                    {key === "request" && <th>Key</th>}
                    <th>Mandatory</th>
                    {key === "response" && (
                      <>
                        <th>Nullability / Default</th>
                        <th>Mapping &amp; transformation</th>
                        <th>Constraints &amp; validation</th>
                      </>
                    )}
                  </tr>
                </thead>
                <tbody>
                  {refs.map(({ id, io }) => {
                    const field = FIELD_BY_ID[id];
                    const mandatory = field?.mandatory?.[iface.id] || "";
                    return (
                      <tr key={`${id}-${io}`}>
                        <td>
                          <Link to={`/glossary?field=${encodeURIComponent(id)}`}>
                            {iface.fieldLeafNames?.[id] || field?.leafName || id}
                          </Link>
                          {IO_TAG[io] && <span className="pill pill-neutral io-tag">{IO_TAG[io]}</span>}
                        </td>
                        <td className="fid">{field?.dataType || "—"}</td>
                        {key === "request" && <td>{field?.key?.[iface.id] || ""}</td>}
                        <td>
                          {mandatory && (
                            <span className={"pill " + mandatoryPill(mandatory)} title={mandatory}>
                              {mandatoryLabel(mandatory)}
                            </span>
                          )}
                        </td>
                        {key === "response" && (
                          <>
                            <td>{field?.nullabilityDefault?.[iface.id] || ""}</td>
                            <td>{field?.transformationRules?.[iface.id] || ""}</td>
                            <td>{field?.dataQualityRules?.[iface.id] || ""}</td>
                          </>
                        )}
                      </tr>
                    );
                  })}
                </tbody>
              </table>
            </div>
            )}
          </section>
        ))}
      </div>

    </div>
  );
}
