import { Fragment, useEffect, useMemo, useRef, useState } from "react";
import { useParams } from "react-router-dom";
import { parse } from "yaml";
import { SPECS } from "../data/yamlSpecs";

const HTTP_METHODS = ["get", "post", "put", "patch", "delete", "head", "options"];

function resolveRef(doc, node) {
  let current = node;
  const seen = new Set();
  while (current && current.$ref && !seen.has(current.$ref)) {
    seen.add(current.$ref);
    current = current.$ref
      .replace(/^#\//, "")
      .split("/")
      .reduce((acc, key) => acc?.[key], doc);
  }
  return current || {};
}

function refName(node) {
  return node?.$ref ? node.$ref.split("/").pop() : null;
}

function typeLabel(doc, schema) {
  const resolved = resolveRef(doc, schema);
  if (resolved.type === "array") {
    return `array<${typeLabel(doc, resolved.items)}>`;
  }
  const base = resolved.type || (resolved.properties ? "object" : "—");
  return resolved.format ? `${base} (${resolved.format})` : base;
}

function constraintsOf(resolved) {
  const parts = [];
  if (resolved.enum) parts.push(`One of: ${resolved.enum.join(", ")}`);
  if (resolved.maxLength != null) parts.push(`Max length ${resolved.maxLength}`);
  if (resolved.minLength != null) parts.push(`Min length ${resolved.minLength}`);
  if (resolved.pattern) parts.push(`Pattern ${resolved.pattern}`);
  if (resolved.minimum != null) parts.push(`Min ${resolved.minimum}`);
  if (resolved.maximum != null) parts.push(`Max ${resolved.maximum}`);
  if (resolved.default != null) parts.push(`Default ${resolved.default}`);
  if (resolved.example != null) parts.push(`Example ${JSON.stringify(resolved.example)}`);
  return parts.join(" · ");
}

// Flattens a (possibly nested, $ref-based) schema into dotted-path rows.
function flattenSchema(doc, schema, path = "", required = true, stack = [], rows = []) {
  const name = refName(schema);
  const resolved = resolveRef(doc, schema);
  const isCycle = name && stack.includes(name);

  if (path) {
    rows.push({
      path,
      type: typeLabel(doc, schema),
      required,
      description: [resolved.description, constraintsOf(resolved)].filter(Boolean).join(" — "),
    });
  }
  if (isCycle) return rows;
  const nextStack = name ? [...stack, name] : stack;

  const target = resolved.type === "array" ? resolveRef(doc, resolved.items) : resolved;
  const itemName = resolved.type === "array" ? refName(resolved.items) : null;
  if (itemName && nextStack.includes(itemName)) return rows;
  const childStack = itemName ? [...nextStack, itemName] : nextStack;
  const prefix = resolved.type === "array" ? `${path}[]` : path;

  const props = target.properties || {};
  const requiredSet = new Set(target.required || []);
  for (const [key, child] of Object.entries(props)) {
    flattenSchema(doc, child, prefix ? `${prefix}.${key}` : key, requiredSet.has(key), childStack, rows);
  }
  return rows;
}

function schemaOf(doc, content) {
  const media = content?.["application/json"] || Object.values(content || {})[0];
  return media?.schema;
}

function buildEndpoints(doc) {
  const endpoints = [];
  for (const [path, item] of Object.entries(doc.paths || {})) {
    for (const method of HTTP_METHODS) {
      const op = item?.[method];
      if (!op) continue;
      const requestSchema = schemaOf(doc, resolveRef(doc, op.requestBody).content);
      const extensions = Object.entries(op).filter(([k]) => k.startsWith("x-"));
      endpoints.push({
        key: `${method} ${path}`,
        method: method.toUpperCase(),
        path,
        op,
        requestName: refName(requestSchema),
        requestSchemaListed: Boolean(doc.components?.schemas?.[refName(requestSchema)]),
        requestFields: requestSchema ? flattenSchema(doc, requestSchema) : [],
        parameters: (op.parameters || []).map((p) => resolveRef(doc, p)),
        responses: Object.entries(op.responses || {}).map(([code, r]) => {
          const resolved = resolveRef(doc, r);
          const schema = schemaOf(doc, resolved.content);
          return { code, description: resolved.description || "—", schema: schema ? refName(schema) : null };
        }),
        extensions,
      });
    }
  }
  return endpoints;
}

function formatExtension(value) {
  return typeof value === "string" ? value : JSON.stringify(value);
}

function SchemaRecord({ schema, doc }) {
  const resolved = resolveRef(doc, schema.schema);
  return (
    <div className="record open">
      <div className="record-head">
        <div>
          <div className="record-title">{schema.name}</div>
          <div className="record-sub">
            Type: <em>{typeLabel(doc, schema.schema)}</em>
            {resolved.additionalProperties != null && (
              <>
                {" "}&nbsp;·&nbsp; Additional properties: <em>{String(resolved.additionalProperties)}</em>
              </>
            )}
          </div>
        </div>
      </div>
      {(resolved.description || constraintsOf(resolved)) && (
        <div className="record-grid">
          <div>
            <h4>Description / Constraints</h4>
            <p>{[resolved.description?.trim(), constraintsOf(resolved)].filter(Boolean).join(" — ")}</p>
          </div>
        </div>
      )}
      {schema.fields.length > 0 && (
        <>
          <h4 className="ib-subhead">Fields</h4>
          <FieldsTable fields={schema.fields} />
        </>
      )}
    </div>
  );
}

function FieldsTable({ fields }) {
  return (
    <table className="meta-table spec-fields-table">
      <thead>
        <tr>
          <th>Field</th>
          <th>Type</th>
          <th>Required</th>
          <th>Description / Constraints</th>
        </tr>
      </thead>
      <tbody>
        {fields.map((f) => (
          <tr key={f.path}>
            <td className="fid">{f.path}</td>
            <td>{f.type}</td>
            <td>{f.required ? "Yes" : "No"}</td>
            <td>{f.description || "—"}</td>
          </tr>
        ))}
      </tbody>
    </table>
  );
}

function EndpointRecord({ endpoint, doc, onOpenSchema }) {
  const { op } = endpoint;
  return (
    <div className="record open">
      <div className="record-head">
        <div>
          <div className="record-title">{endpoint.method} {endpoint.path}</div>
          <div className="record-sub">
            Operation: <em>{op.operationId || "—"}</em>
            {endpoint.requestName && (
              <>
                {" "}&nbsp;·&nbsp; Request schema: <em>{endpoint.requestName}</em>
              </>
            )}
          </div>
        </div>
        <div className="record-head-actions">
          {(op.tags || []).map((t) => (
            <div key={t} className="pill pill-int">{t}</div>
          ))}
        </div>
      </div>
      <div className="record-grid">
        <div>
          <h4>Description</h4>
          <p>{op.description?.trim() || op.summary || "—"}</p>
        </div>
        {endpoint.requestSchemaListed && (
          <div>
            <h4>Request Body</h4>
            <p>
              Schema:{" "}
              <button type="button" className="used-chip" onClick={() => onOpenSchema(endpoint.requestName)}>
                {endpoint.requestName}
              </button>
            </p>
          </div>
        )}
        <div>
          <h4>Responses</h4>
          {endpoint.responses.length ? (
            endpoint.responses.map((r) => (
              <p key={r.code}>
                <strong>{r.code}</strong> — {r.description}
                {r.schema ? ` (${r.schema})` : ""}
              </p>
            ))
          ) : (
            <p>—</p>
          )}
        </div>
        {endpoint.extensions.map(([key, value]) => (
          <div key={key}>
            <h4>{key}</h4>
            <p>{formatExtension(value)}</p>
          </div>
        ))}
      </div>
      {endpoint.parameters.length > 0 && (
        <>
          <h4 className="ib-subhead">Parameters</h4>
          <table className="meta-table spec-params-table">
            <thead>
              <tr>
                <th>Name</th>
                <th>In</th>
                <th>Type</th>
                <th>Required</th>
                <th>Description</th>
              </tr>
            </thead>
            <tbody>
              {endpoint.parameters.map((p) => (
                <tr key={`${p.in}-${p.name}`}>
                  <td className="fid">{p.name}</td>
                  <td>{p.in}</td>
                  <td>{p.schema ? typeLabel(doc, p.schema) : "—"}</td>
                  <td>{p.required ? "Yes" : "No"}</td>
                  <td>{p.description || "—"}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </>
      )}
      {endpoint.requestFields.length > 0 && !endpoint.requestSchemaListed && (
        <>
          <h4 className="ib-subhead">Request Fields</h4>
          <FieldsTable fields={endpoint.requestFields} />
        </>
      )}
    </div>
  );
}

export default function SpecViewPage() {
  const { file } = useParams();
  const raw = SPECS[file];
  const [openKey, setOpenKey] = useState(null);
  const pendingScroll = useRef(null);

  const openSchema = (name) => {
    pendingScroll.current = name;
    setOpenKey(`schema:${name}`);
  };

  useEffect(() => {
    if (!pendingScroll.current) return;
    document.getElementById(`spec-schema-${pendingScroll.current}`)?.scrollIntoView({ behavior: "smooth", block: "start" });
    pendingScroll.current = null;
  }, [openKey]);

  const { doc, error } = useMemo(() => {
    if (!raw) return { doc: null, error: null };
    try {
      return { doc: parse(raw), error: null };
    } catch (e) {
      return { doc: null, error: e.message };
    }
  }, [raw]);

  const endpoints = useMemo(() => (doc ? buildEndpoints(doc) : []), [doc]);
  const schemas = useMemo(
    () =>
      doc
        ? Object.entries(doc.components?.schemas || {}).map(([name, schema]) => ({
            name,
            schema,
            fields: flattenSchema(doc, schema),
          }))
        : [],
    [doc]
  );

  if (!raw || !doc) {
    return (
      <>
        <div className="panel-head">
          <h2>YAML Specification</h2>
        </div>
        <div className="no-results">
          {error ? `Could not parse ${file}: ${error}` : `No YAML specification named "${file}" was found.`}
        </div>
      </>
    );
  }

  const info = doc.info || {};
  const servers = doc.servers || [];

  return (
    <>
      <div className="panel-head">
        <h2>YAML Specification — {info.title || file}</h2>
        <div className="hint">OpenAPI {doc.openapi}</div>
      </div>
      <div className="record open" style={{ marginTop: 0 }}>
        <div className="record-head">
          <div>
            <div className="record-title">{file}</div>
            <div className="record-sub">
              Version: <em>{info.version || "—"}</em> &nbsp;·&nbsp; Endpoints: <em>{endpoints.length}</em>
            </div>
          </div>
        </div>
        <div className="record-grid">
          <div>
            <h4>Description</h4>
            <p>{info.description?.trim() || "—"}</p>
          </div>
          <div>
            <h4>Base URL</h4>
            {servers.length ? (
              servers.map((s) => (
                <p key={s.url}>
                  <span className="path">{s.url}</span>
                  {s.description ? ` — ${s.description}` : ""}
                </p>
              ))
            ) : (
              <p>—</p>
            )}
          </div>
          {(doc.tags || []).length > 0 && (
            <div>
              <h4>Tags</h4>
              {doc.tags.map((t) => (
                <p key={t.name}>
                  <strong>{t.name}</strong>
                  {t.description ? ` — ${t.description}` : ""}
                </p>
              ))}
            </div>
          )}
          {servers.flatMap((s) =>
            Object.entries(s.variables || {}).map(([name, v]) => (
              <div key={`${s.url}-${name}`}>
                <h4>Server variable: {name}</h4>
                <p>
                  Default: {String(v.default)}
                  {v.enum ? ` · One of: ${v.enum.join(", ")}` : ""}
                  {v.description ? ` · ${v.description}` : ""}
                </p>
              </div>
            ))
          )}
        </div>
      </div>
      <h4 className="ib-subhead">Endpoints</h4>
      <div className="glossary-table-wrap">
        <table className="glossary-table spec-list-table spec-endpoints-table">
          <thead>
            <tr>
              <th>Method / Path</th>
              <th>Operation</th>
              <th>Description</th>
              <th></th>
            </tr>
          </thead>
          <tbody>
            {endpoints.map((e) => {
              const isOpen = openKey === e.key;
              return (
                <Fragment key={e.key}>
                  <tr className={"grow" + (isOpen ? " sel" : "")} onClick={() => setOpenKey(isOpen ? null : e.key)}>
                    <td className="fid">{e.method} {e.path}</td>
                    <td>{e.op.operationId || "—"}</td>
                    <td>{e.op.description?.trim() || e.op.summary || "—"}</td>
                    <td className="viewlink">{isOpen ? "Hide record" : "View full record"}</td>
                  </tr>
                  {isOpen && (
                    <tr className="detail-row">
                      <td colSpan={4} className="record-cell">
                        <EndpointRecord endpoint={e} doc={doc} onOpenSchema={openSchema} />
                      </td>
                    </tr>
                  )}
                </Fragment>
              );
            })}
          </tbody>
        </table>
      </div>
      {(doc.components?.responses && Object.keys(doc.components.responses).length > 0) && (
        <>
          <h4 className="ib-subhead">Responses</h4>
          <table className="meta-table spec-responses-table">
            <thead>
              <tr>
                <th>Name</th>
                <th>Description</th>
                <th>Body schema</th>
              </tr>
            </thead>
            <tbody>
              {Object.entries(doc.components.responses).map(([name, r]) => {
                const schema = schemaOf(doc, r.content);
                return (
                  <tr key={name}>
                    <td className="fid">{name}</td>
                    <td>{r.description || "—"}</td>
                    <td>{schema ? refName(schema) || typeLabel(doc, schema) : "—"}</td>
                  </tr>
                );
              })}
            </tbody>
          </table>
        </>
      )}
      {schemas.length > 0 && (
        <>
          <h4 className="ib-subhead">Schemas</h4>
          <div className="glossary-table-wrap">
            <table className="glossary-table spec-list-table spec-schemas-table">
              <thead>
                <tr>
                  <th>Schema</th>
                  <th>Type</th>
                  <th>Description</th>
                  <th></th>
                </tr>
              </thead>
              <tbody>
                {schemas.map((s) => {
                  const key = `schema:${s.name}`;
                  const isOpen = openKey === key;
                  const resolved = resolveRef(doc, s.schema);
                  return (
                    <Fragment key={key}>
                      <tr
                        id={`spec-schema-${s.name}`}
                        className={"grow" + (isOpen ? " sel" : "")}
                        onClick={() => setOpenKey(isOpen ? null : key)}
                      >
                        <td className="fid">{s.name}</td>
                        <td>{typeLabel(doc, s.schema)}</td>
                        <td>{resolved.description?.trim() || "—"}</td>
                        <td className="viewlink">{isOpen ? "Hide record" : "View full record"}</td>
                      </tr>
                      {isOpen && (
                        <tr className="detail-row">
                          <td colSpan={4} className="record-cell">
                            <SchemaRecord schema={s} doc={doc} />
                          </td>
                        </tr>
                      )}
                    </Fragment>
                  );
                })}
              </tbody>
            </table>
          </div>
        </>
      )}
      <div className="foot-note">
        Rendered from the published OpenAPI file. Click an endpoint or schema to see its fields, parameters and responses.
      </div>
    </>
  );
}
