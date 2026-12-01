"""Deterministic pipeline steps, so the mechanical part of a run is identical every time.

Usage:
  pipeline.py begin <n> <new|edit|humanize> "<request>"   Zotero check, git snapshot, start or resume the run
  pipeline.py finish <n> [--pdf] [--pdfa] [--force] [--no-commit]
        diagrams -> quality check -> source verification -> build -> compliance report -> provenance -> state
        -> git snapshot (begin also records the author's hand edits since the last run, see provenance.py)
        finish first checks that the chapter's prose is fully humanized (humanize.py), unless --skip-humanizer

Exit code 2 = a step failed (the output says which and what to fix); nothing after it was run.
"""
from __future__ import annotations

import argparse
import json
import subprocess
import sys
from pathlib import Path

from common import ROOT, chapter_dir, chapter_file, die, ensure_zotero, init_cli, load_config, project

SCRIPTS = ROOT / "scripts"


def run(script: str, *args: str, show: bool = True) -> subprocess.CompletedProcess:
    cmd = [sys.executable, str(SCRIPTS / script), *args, "--project", project().slug]
    r = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace")
    if show and (r.stdout or r.stderr).strip():
        print((r.stdout + (r.stderr if r.returncode not in (0, 2) else "")).rstrip())
    return r


def state(n: int) -> dict:
    p = chapter_dir(n) / "state.json"
    return json.loads(p.read_text(encoding="utf-8")) if p.exists() else {}


def done(n: int, stage: str, note: str = "") -> None:
    if state(n).get("current"):
        run("state.py", "done", str(n), stage, note, show=False)


def cmd_begin(a, cfg):
    if (cfg.get("zotero") or {}).get("enabled", True):
        ensure_zotero(cfg)
    s = state(a.n).get("current")
    if s:
        print(f"chapter {a.n} has a run IN PROGRESS (mode={s['mode']}); resuming it, not starting again.")
        run("state.py", "show", str(a.n))
        return
    run("provenance.py", "scan", str(a.n), show=False)       # hand edits since the last assistant draft
    run("project.py", "commit", f"before: {a.mode} chapter {a.n}")
    run("state.py", "start", str(a.n), a.mode, a.request)
    run("provenance.py", "record-begin", str(a.n), a.mode, a.request, show=False)


def step(title: str, r: subprocess.CompletedProcess, n: int, stage: str | None, ok_codes=(0,)) -> None:
    if r.returncode not in ok_codes:
        print(f"\nSTOPPED at '{title}' (exit {r.returncode}). Fix the problems above and run pipeline.py finish {n} again.")
        sys.exit(2)
    if stage:
        done(n, stage, title)


def humanizer_gate(n: int, cfg: dict) -> None:
    """New text must not reach a build un-humanized (projects with the humanizer enabled)."""
    if not (cfg.get("humanizer") or {}).get("enabled", True):
        return
    plan = chapter_dir(n) / "humanize" / "plan.json"
    if plan.exists():
        print(f"\nSTOPPED: chapter {n} has an unfinished humanizer plan. Finish it (humanize.py next {n} / put) "
              f"and run humanize.py apply {n}, then pipeline.py finish {n} again.")
        sys.exit(2)
    r = run("humanize.py", "status", str(n), show=False)
    row = next((ln.split() for ln in r.stdout.splitlines() if ln.startswith(f"c{n} ")), [])
    pct = row[2] if len(row) > 2 else "-"
    if pct in ("100%", "-"):
        return
    if pct == "0%":                                   # never humanized: remind, the author decides when to spend words
        print(f"note: chapter {n} has not been humanized yet. Use 'Humanize a chapter' in the menu "
              f"(humanize.py plan {n}) when you are ready.")
        return
    log = project().dissertation / "humanizer_log.json"
    runs = [x for x in (json.loads(log.read_text(encoding="utf-8")).get("runs", []) if log.exists() else [])
            if x.get("target") == str(n)]
    if runs and runs[-1].get("partial"):              # stopped on purpose (e.g. out of Grubby words)
        print(f"note: chapter {n} is {pct} humanized (the last humanizer run was partial). The rest is picked up "
              f"with humanize.py plan {n} --changed when there are Grubby words again.")
        return
    print(f"\nSTOPPED: chapter {n} was humanized before, but only {pct} of its prose is humanized now: new or "
          f"edited text has not been. Run humanize.py plan {n} --changed, send the chunks to Grubby (Academic), "
          f"apply, then run finish again (--skip-humanizer builds anyway).")
    sys.exit(2)


def cmd_finish(a, cfg):
    n = a.n
    if not chapter_file(n).exists():
        die(f"{chapter_file(n)} does not exist")
    if not a.skip_humanizer:
        humanizer_gate(n, cfg)
    print(f"== diagrams (chapter {n}) ==")
    step("diagrams", run("diagrams.py", str(n)), n, "diagrams")
    print("\n== quality check ==")
    step("check", run("check.py", str(n)), n, None, ok_codes=(0,) if not a.force else (0, 2))
    print("\n== source verification ==")
    r = run("refs.py", "verify", "--chapter", str(n))
    step("verify", r, n, "check", ok_codes=(0,) if not a.force else (0, 2))
    if not a.no_commit:
        run("project.py", "commit", f"chapter {n}: checked", show=False)
    print("\n== build ==")
    extra = [x for x, on in (("--pdf", a.pdf), ("--pdfa", a.pdfa), ("--force", True)) if on]
    r = run("build.py", "chapter", str(n), *extra)          # already checked above
    step("build", r, n, "build")
    built = next((ln.split()[1] for ln in r.stdout.splitlines() if ln.startswith("BUILT ")), "")
    print("\n== guideline compliance ==")
    run("guidelines.py", "compliance", str(n), show=False)
    print(f"written: {project().rel(chapter_dir(n) / 'compliance.md')}")
    print("\n== similarity, terminology and defence brief ==")
    run("similarity.py", str(n), "--html")
    run("style.py", "terms", show=False)
    run("defence.py", str(n))
    if (chapter_dir(n) / "revisions.md").exists() and state(n).get("current", {}).get("mode") == "edit":
        run("build.py", "changes", str(n))
        run("build.py", "redline", str(n))
    done(n, "report", built)
    run("provenance.py", "record-finish", str(n), "--build", Path(built).name if built else "", show=False)
    run("provenance.py", "log", show=False)
    run("state.py", "finish", str(n), show=False)
    if not a.no_commit:
        run("project.py", "commit", f"chapter {n}: built {Path(built).name if built else ''}".strip())
    print(f"\nDONE chapter {n}: {built}")


def main():
    init_cli()
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    b = sub.add_parser("begin"); b.add_argument("n", type=int); b.add_argument("mode", choices=["new", "edit", "humanize"])
    b.add_argument("request")
    f = sub.add_parser("finish"); f.add_argument("n", type=int)
    f.add_argument("--pdf", action="store_true"); f.add_argument("--pdfa", action="store_true")
    f.add_argument("--force", action="store_true"); f.add_argument("--no-commit", action="store_true")
    f.add_argument("--skip-humanizer", action="store_true", help="build without the humanizer check")
    a = ap.parse_args()
    cfg = load_config()
    {"begin": cmd_begin, "finish": cmd_finish}[a.cmd](a, cfg)


if __name__ == "__main__":
    main()
