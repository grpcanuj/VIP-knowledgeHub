#!/usr/bin/env python3
"""
run_pipeline.py
---------------
Runs the whole Knowledge Hub pipeline in order (see PIPELINE_STEPS.txt), from the pipeline folder:

  1  EXTRACT   extract_field_mapping.py --all, extract_cv14_vli3.py --all  (input documents -> *.draft.yaml)
  2  PROMOTE   promote_drafts.py                                           (drafts -> fields.yaml / interfaces.yaml)
  3  VALIDATE  validate_all.py                                             (gate)
  4  COMPILE   compile_knowledge_hub.py -> output/exampleData.generated.js (copied into the UI)
  4b OPENAPI   generate_openapi.py      -> output/openapi                  (copied into the UI public/ folder)
  5  REPORTS   run reports, findings trackers, review reports, missing-data page -> --reports-dir
  6  PUBLISH   the UI build itself runs afterwards (deploy/windows/build.ps1)

Steps 1-4b are fatal: a failure stops the run before anything is published. Step 5 problems are warnings.
Open values (TBD / TBC) inside the documents are findings listed in the reports, not failures.

Usage (from the pipeline folder):
    python scripts/run_pipeline.py --ui-dir "<ui folder>" [--docs-dir <folder with the input documents>]
"""
import argparse
import html
import os
import shutil
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path

import yaml

PY = sys.executable
SOURCE_PATTERNS = ("CV*_FieldMapping.xlsx", "CATVIP CV14_*.docx")
GENERATED_DOMAIN_FILES = ("*.draft.yaml", "fields.yaml", "interfaces.yaml", "REVIEW_REPORT.md", "RUN_REPORT_*.md")


def run(args, fatal=True, label=""):
    print(f"\n$ {' '.join(str(a) for a in args)}", flush=True)
    rc = subprocess.call([PY, *map(str, args)])
    if rc != 0:
        msg = f"{label or args[0]} exited with {rc}"
        if fatal:
            sys.exit(f"ERROR: {msg}")
        print(f"WARNING: {msg} (continuing)", flush=True)
    return rc


def run_captured(args, log, label):
    r = subprocess.run([PY, *map(str, args)], capture_output=True, text=True, encoding="utf-8", errors="replace")
    log.append(f"$ {' '.join(str(a) for a in args)}\n{r.stdout}{r.stderr}")
    if r.returncode != 0:
        log.append(f"WARNING: {label} exited with {r.returncode} (continuing)")
    return r.returncode


def interface_reports(iface_id, d, reports):
    """Tracker, run report and HTML pages of one interface; touches only its own files, so it can run in parallel."""
    log, pages, trackers = [], [], []
    dest = reports / d.name
    dest.mkdir(parents=True, exist_ok=True)
    tracker = dest / f"{iface_id}_Findings_Tracker.xlsx"
    if run_captured(["scripts/generate_findings_tracker.py", "--domain-dir", d, "--domain-name", d.name,
                     "--interface-id", iface_id, "--out", tracker], log, f"tracker {iface_id}") == 0:
        trackers.append((iface_id, tracker.name, tracker.relative_to(reports).as_posix()))
    run_captured(["scripts/generate_run_report.py", "--domain-dir", d, "--interface-id", iface_id],
                 log, f"run report {iface_id}")
    for name in (f"RUN_REPORT_{iface_id}.md", "REVIEW_REPORT.md"):
        md = d / name
        if not md.is_file():
            continue
        page = dest / (md.stem + ".html")
        if run_captured(["scripts/md_to_html.py", md, "--out", page, "--title", f"{iface_id} - {md.stem}"],
                        log, f"html {iface_id} {name}") == 0:
            pages.append((iface_id, md.stem, page.relative_to(reports).as_posix()))
    return "\n".join(log), pages, trackers


def clean_generated(out, ui, domains):
    """Start from nothing a previous run produced, so stale files can never pass as fresh results."""
    shutil.rmtree(out, ignore_errors=True)
    shutil.rmtree(ui / "public" / "openapi", ignore_errors=True)
    for d in domains.iterdir() if domains.is_dir() else []:
        for pattern in GENERATED_DOMAIN_FILES:
            for f in d.glob(pattern):
                f.unlink()


def list_interfaces(domains):
    found = []
    for d in sorted(p for p in domains.iterdir() if p.is_dir()):
        path = d / "interfaces.yaml"
        if path.is_file():
            for i in (yaml.safe_load(path.read_text(encoding="utf-8")) or {}).get("interfaces") or []:
                found.append((i["id"], d))
    return found


def write_index(reports, pages, trackers):
    def li(items):
        return "\n".join(f'<li><b>{html.escape(i)}</b> &ndash; <a href="{html.escape(p)}">{html.escape(t)}</a></li>'
                         for i, t, p in sorted(items))

    body = (
        "<h2>Missing / TBD data</h2>"
        + ('<p><a href="REVIEW_MISSING_DATA.html">REVIEW_MISSING_DATA.html</a></p>'
           if (reports / "REVIEW_MISSING_DATA.html").is_file() else "<p>Not generated.</p>")
        + f"<h2>Run and review reports</h2><ul>{li(pages) or '<li>None generated.</li>'}</ul>"
        + f"<h2>Findings trackers (Excel)</h2><ul>{li(trackers) or '<li>None generated.</li>'}</ul>"
    )
    (reports / "index.html").write_text(
        "<!doctype html><meta charset='utf-8'><title>Pipeline reports</title>"
        "<body style='font-family:Segoe UI,Arial,sans-serif;margin:2rem'><h1>Pipeline reports</h1>"
        f"{body}<p><a href='../'>Back to the Knowledge Hub</a> | <a href='../openapi/'>OpenAPI specs</a></p></body>",
        encoding="utf-8",
    )


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--ui-dir", required=True)
    ap.add_argument("--docs-dir", default="source_docs")
    ap.add_argument("--reports-dir", default="output/reports")
    args = ap.parse_args()

    ui = Path(args.ui_dir)
    docs = Path(args.docs_dir)
    reports = Path(args.reports_dir)
    out = Path("output")
    domains = Path("domains")

    if not (ui / "package.json").is_file():
        sys.exit(f"ERROR: --ui-dir is not the UI folder: {ui}")
    sources = [f for pattern in SOURCE_PATTERNS for f in docs.glob(pattern)] if docs.is_dir() else []
    if not sources:
        sys.exit(f"ERROR: no input documents ({' / '.join(SOURCE_PATTERNS)}) in {docs.resolve()}")

    clean_generated(out, ui, domains)
    reports.mkdir(parents=True, exist_ok=True)
    domains.mkdir(exist_ok=True)

    print(f"\n== Step 1: extract from {docs} ({len(sources)} documents)")
    run(["scripts/extract_field_mapping.py", "--all", "--source-dir", docs, "--domains-dir", domains], label="extract workbooks")
    run(["scripts/extract_cv14_vli3.py", "--all", "--source-dir", docs, "--domains-dir", domains], label="extract CV14 documents")
    if not list(domains.glob("*/interfaces.draft.yaml")):
        sys.exit("ERROR: the extraction produced no interface drafts")

    print("\n== Step 2: promote")
    run(["scripts/promote_drafts.py"])

    print("\n== Step 3: validate")
    run(["scripts/validate_all.py"])

    print("\n== Step 4: compile")
    generated = out / "exampleData.generated.js"
    run(["scripts/compile_knowledge_hub.py", "--out", generated])
    shutil.copyfile(generated, ui / "src" / "data" / "exampleData.generated.js")

    print("\n== Step 4b: OpenAPI")
    run(["scripts/generate_openapi.py", "--domains-dir", domains, "--out-dir", out / "openapi"])
    shutil.copytree(out / "openapi", ui / "public" / "openapi", dirs_exist_ok=True)

    print("\n== Step 5: reports")
    pages, trackers = [], []
    with ThreadPoolExecutor(max_workers=min(8, os.cpu_count() or 2)) as pool:
        jobs = [pool.submit(interface_reports, i, d, reports) for i, d in list_interfaces(domains)]
        for job in as_completed(jobs):
            log, p, t = job.result()
            print(log, flush=True)
            pages += p
            trackers += t
    run(["scripts/review_to_html.py", "--domains-dir", domains, "--out", reports / "REVIEW_MISSING_DATA.html"],
        fatal=False, label="missing-data page")
    write_index(reports, pages, trackers)

    print(f"\nPipeline finished. Reports: {reports.resolve()}")


if __name__ == "__main__":
    main()
