import { useMemo, useState } from "react";
import { REQUIREMENTS, INTERFACES } from "../data/exampleData";

const LINKED_COUNT = INTERFACES.filter((i) => i.usedByRequirement).length;

function TicketLink({ value }) {
  if (!value) return "—";
  if (!/^https?:\/\//.test(value)) return value;
  return (
    <a href={value} target="_blank" rel="noopener noreferrer">
      Open ↗
    </a>
  );
}

export default function TraceabilityPage() {
  const [query, setQuery] = useState("");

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
        <h2>Traceability — Requirement → Interface → Test → Evidence</h2>
        <div className="hint">Deliverable #6</div>
      </div>

      <div className="stat-row">
        <div className="stat">
          <div className="n">{REQUIREMENTS.length}</div>
          <div className="l">Requirements</div>
        </div>
        <div className="stat">
          <div className="n">{INTERFACES.length}</div>
          <div className="l">Interfaces</div>
        </div>
        <div className="stat">
          <div className="n">{LINKED_COUNT}</div>
          <div className="l">Linked to a requirement</div>
        </div>
      </div>

      {REQUIREMENTS.length === 0 && (
        <div className="empty-card">
          <strong>No requirements loaded yet.</strong> Requirement → interface → test → evidence chains will appear
          here once Tower 2 publishes its requirements and test evidence. Until then, each interface shows its
          ticket status below.
        </div>
      )}

      <div className="search">
        <input
          type="search"
          aria-label="Search interfaces"
          placeholder="Search interfaces by ID, name, source or target…"
          value={query}
          onChange={(e) => setQuery(e.target.value)}
        />
      </div>

      <div className="table-wrap">
        <table>
          <thead>
            <tr>
              <th>ID</th>
              <th>Interface</th>
              <th>Source → Target</th>
              <th>Requirement</th>
              <th>Ticket / PR</th>
            </tr>
          </thead>
          <tbody>
            {filtered.map((i) => (
              <tr key={i.id}>
                <td className="fid">{i.id}</td>
                <td>{i.name}</td>
                <td>
                  {i.source} → {i.target}
                </td>
                <td>
                  {i.usedByRequirement ? (
                    <span className="pill pill-status-passed">{i.usedByRequirement}</span>
                  ) : (
                    <span className="pill pill-neutral">Not linked</span>
                  )}
                </td>
                <td>
                  <TicketLink value={i.ticketPr} />
                </td>
              </tr>
            ))}
            {filtered.length === 0 && (
              <tr>
                <td colSpan={6} className="no-results">
                  No interfaces match "{query}".
                </td>
              </tr>
            )}
          </tbody>
        </table>
      </div>

      <div className="foot-note">
        Requirement links come from each interface's linked requirement in the compiled model. Evidence and test
        status are not shown until that data is available.
      </div>
    </>
  );
}
