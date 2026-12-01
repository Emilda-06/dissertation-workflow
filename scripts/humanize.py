"""Humanizer stage: prepares text for the Grubby.ai AI Humanizer (Academic / Turnitin mode), checks what comes
back, and writes it into the chapter without touching anything that must stay exact.

University AI policy (CLAUDE.md, project.yaml ai_policy): AI use is allowed, the AI-detection score must stay
below 10%, and humanizers are approved to get there. This workflow uses Grubby.ai, Academic (Turnitin) mode.
The humanizer itself runs through the Grubby MCP server (tool `humanize_text`, mode `academic`), which only the
assistant can call. This script does everything around that call deterministically:

  plan   -> split all prose into chunks Grubby handles well: 50-300 words (Grubby's limits), aiming at ~220,
            ending at section or paragraph breaks where possible (parts of a split paragraph are joined again)
  next   -> print the next chunk to send to Grubby
  put    -> store Grubby's result for a chunk and validate it: every citation, cross-reference, number and
            direct quote must survive unchanged, and the paragraph structure must match
  apply  -> write all validated chunks into the files (only the planned blocks change), log the run for the
            provenance record and the AI-use statement

Never sent (kept exactly as written): headings, tables and table captions, figures and their captions, code,
equations, block quotes, footnote definitions, divs, HTML comments (requirement markers are lifted out and put
back), YAML front matter, short label-like lists, everything under a References/Bibliography heading, and the
AI-use declaration (front_matter/05-ai-use.md).

Targets: a chapter number (2), an appendix letter (A), `front` (front matter), or `all`.
Chunk ids carry their target: c2-007, A-003, front-002.

Usage:
  humanize.py plan <target|all> [--changed] [--section TEXT] [--budget N] [--force]
        --budget N: only chunks that fit N Grubby words are sent now; the rest wait ('deferred')
  humanize.py next [<target|all>] [--list]       the next chunk to send (reviews first)
  humanize.py next <chunk-id> [--para N]         one chunk, or only its paragraph N (to re-send it alone)
  humanize.py put <chunk-id> [--file F]          (no --file: read the result from stdin)
  humanize.py put <chunk-id> --para N [--file F] splice a re-sent paragraph into the stored result
  humanize.py put <chunk-id> --merge [--file F]  accept a result whose paragraphs Grubby merged into one
  humanize.py recheck <chunk-id>                  validate the stored result again (after exact small repairs)
  humanize.py accept <chunk-id> ["note"]          the reviewer read a NEEDS REVIEW result: the meaning is right
  humanize.py skip <chunk-id> ["reason"]          keep the original text for this chunk
  humanize.py status [<target|all>]
  humanize.py apply <target|all> [--partial] [--allow-skipped]
  humanize.py discard <target|all>
  humanize.py score <target|all> <percent> [--section "<heading>" ...] [--detector D] [--note T]
        record the AI score the author got (e.g. Turnitin); exit 2 if it is at or above the policy limit

Chunking is optimal and complete: every eligible word is sent exactly once, in chunks of 50-300 words that aim
at ~220 (dynamic programming over sentence boundaries, preferring section and paragraph breaks). A short
selection (a small edit, a tiny appendix) is padded with its neighbouring paragraphs so it is never too small
and keeps its context. Nothing is skipped unless you skip it, and apply refuses to leave skipped text behind
silently.

Exit code 2 = validation failed or the plan is incomplete (the output says what to fix).
"""
from __future__ import annotations

import argparse
import hashlib
import json
import re
import shutil
import sys
from collections import Counter
from dataclasses import asdict, dataclass, field
from datetime import datetime
from pathlib import Path

from chapterdoc import HEADING_RE, REF_USE, classify
from common import (FRONT_RE, appendix_dir, appendix_file, chapter_dir, chapter_file, die, existing_appendices,
                    existing_chapters, find_citekeys, init_cli, load_config, project, save_json)

TOOL = "Grubby.ai AI Humanizer"
MODE_LABELS = {"academic": "Academic (Turnitin)", "gptzero": "GPTZero", "zerogpt": "ZeroGPT"}
# Grubby's MCP tool humanize_text takes exactly two settings: text and mode (academic | gptzero | zerogpt).
# Academic is the mode Grubby builds for Turnitin, the university's detector, so it is the only mode this
# workflow uses unless project.yaml says otherwise on purpose.
# Account limits (words per request, balance) differ per Grubby plan, so none are hard-coded here: they are
# read from check_quota at run time and passed to `plan --request-min/--request-max/--budget`.
# The chunk sizes below are the workflow's preference (Turnitin-sized segments that stay reviewable), not
# account limits; change them in project.yaml.
DEFAULTS = {"enabled": True, "mode": "academic", "chunk_min": 100, "chunk_target": 220, "chunk_max": 300,
            "exclude_front": ["05-ai-use.md"], "repair_max_share": 0.10, "repair_max_span": 8}
GRUBBY_MIN = 50                                   # smallest chunk we plan (enough context), a preference

COMMENT_RE = re.compile(r"<!--.*?-->", re.S)
LIST_ITEM_RE = re.compile(r"^\s*([-*+]|\d+[.)])\s+")
REFS_HEADING_RE = re.compile(r"^#{1,6}\s+(references|bibliography|reference list|works cited)\b", re.I)
NUMBER_RE = re.compile(r"(?<![\w@:.-])\d+(?:[.,]\d+)*(?:\s?%)?")
QUOTE_RE = re.compile(r"[\"“]([^\"“”]{3,}?)[\"”]")
FORM_RE = re.compile(r"[☐☑☒□○]|\[\s?[xX ]?\s?\]\s|_{4,}")
SENTENCE_SPLIT = re.compile(r"(?<=[.!?])\s+(?=[A-Z@\[\"“])")


def now() -> str:
    return datetime.now().isoformat(timespec="seconds")


POLICY_DEFAULTS = {"ai_use_allowed": True, "max_ai_score": 10, "detector": "Turnitin", "humanizer_allowed": True,
                   "approved_by": "the university and the supervisor", "approved_on": ""}


def settings() -> dict:
    cfg = load_config()
    s = {**DEFAULTS, **(cfg.get("humanizer") or {}), "policy": policy(cfg)}
    if s["mode"] not in MODE_LABELS:
        die(f"humanizer.mode '{s['mode']}' is not a Grubby mode; use academic (Turnitin), gptzero or zerogpt")
    if s["mode"] != "academic" and str(s["policy"].get("detector", "")).lower() == "turnitin":
        print(f"warning: humanizer.mode is '{s['mode']}', but the university checks with Turnitin; Grubby's "
              "Academic mode is the one built for Turnitin (set humanizer.mode: academic)", file=sys.stderr)
    return s


def policy(cfg: dict | None = None) -> dict:
    """The university's AI policy for this project (project.yaml 'ai_policy')."""
    cfg = load_config() if cfg is None else cfg
    return {**POLICY_DEFAULTS, **(cfg.get("ai_policy") or {})}


def log_file() -> Path:
    return project().dissertation / "humanizer_log.json"


def load_log() -> dict:
    f = log_file()
    data = json.loads(f.read_text(encoding="utf-8")) if f.exists() else {}
    data.setdefault("runs", [])
    data.setdefault("scores", [])
    return data


def latest_scores() -> dict[str, dict]:
    """The most recent AI-detection score recorded per target ('all' = the whole dissertation)."""
    out: dict[str, dict] = {}
    for sc in load_log()["scores"]:
        out[sc["target"]] = sc
    return out


def norm(text: str) -> str:
    return " ".join(COMMENT_RE.sub(" ", text).split())


def digest(text: str) -> str:
    return hashlib.sha1(norm(text).encode("utf-8")).hexdigest()[:16]


def words(text: str) -> int:
    return len(norm(text).split())


# ---------------------------------------------------------------- targets

@dataclass
class Target:
    name: str          # "2", "A", "front"
    prefix: str        # chunk id prefix: c2, A, front
    files: list[Path]
    work: Path         # humanize/ working folder
    chapter: int | None = None

    @property
    def plan_file(self) -> Path:
        return self.work / "plan.json"

    @property
    def ledger_file(self) -> Path:
        """One ledger for the whole project: which blocks (by content hash) are already humanized."""
        return project().dissertation / "humanize_ledger.json"


def resolve(name: str) -> Target:
    name = str(name).strip()
    if name.isdigit():
        n = int(name)
        f = chapter_file(n)
        if not f.exists():
            die(f"chapter {n} has no chapter.md yet")
        return Target(str(n), f"c{n}", [f], chapter_dir(n) / "humanize", chapter=n)
    if name.lower() == "front":
        fm = project().dissertation / "front_matter"
        skip = set(settings()["exclude_front"])
        files = sorted(f for f in fm.glob("*.md") if f.name not in skip) if fm.exists() else []
        return Target("front", "front", files, project().dissertation / "humanize")
    if re.fullmatch(r"[A-Za-z]", name):
        f = appendix_file(name)
        if not f.exists():
            die(f"appendix {name.upper()} has no appendix.md")
        return Target(name.upper(), name.upper(), [f], appendix_dir(name) / "humanize")
    die(f"unknown target '{name}': use a chapter number, an appendix letter, 'front' or 'all'")


def all_targets() -> list[Target]:
    out = [resolve(str(n)) for n in existing_chapters()] + [resolve(a) for a in existing_appendices()]
    front = resolve("front")
    return out + ([front] if front.files else [])


def targets(name: str | None) -> list[Target]:
    return all_targets() if name in (None, "all") else [resolve(name)]


def target_of_chunk(cid: str) -> Target:
    prefix = cid.rsplit("-", 1)[0]
    if re.fullmatch(r"c\d+", prefix):
        return resolve(prefix[1:])
    return resolve(prefix)


# ---------------------------------------------------------------- segmentation

@dataclass
class Block:
    start: int
    end: int
    raw: str
    kind: str
    section: str


def segment(text: str) -> list[Block]:
    """Blocks of a Markdown file with their exact character spans (front matter excluded)."""
    m = FRONT_RE.match(text)
    pos = m.end() if m else 0
    lines = text[pos:].splitlines(keepends=True)
    blocks: list[Block] = []
    section, cur_start, cur = "", None, []
    fence = None
    math = False
    off = pos

    def close(end: int, kind: str | None = None):
        nonlocal cur_start, cur
        if cur_start is None:
            return
        raw = text[cur_start:end].rstrip("\r\n")
        k = kind or classify(raw.strip())
        blocks.append(Block(cur_start, cur_start + len(raw), raw, k, section))
        cur_start, cur = None, []

    for line in lines:
        s = line.strip()
        start, off = off, off + len(line)
        if fence:                                     # inside fenced code: one block, blank lines included
            cur.append(line)
            if s.startswith(fence):
                close(off, "code")
                fence = None
            continue
        if math:
            cur.append(line)
            if s.endswith("$$"):
                close(off, "math")
                math = False
            continue
        if s.startswith("```") or s.startswith("~~~"):
            close(start)
            cur_start, cur, fence = start, [line], s[:3]
            continue
        if s.startswith("$$") and not (len(s) > 2 and s.endswith("$$")):
            close(start)
            cur_start, cur, math = start, [line], True
            continue
        if s.startswith(":::"):
            close(start)
            cur_start, cur = start, [line]
            close(off, "div")
            continue
        if not s:
            close(start)
            continue
        if HEADING_RE.match(s) or re.match(r"^#\s", s):
            close(start)
            section = s
            cur_start, cur = start, [line]
            close(off, "heading")
            continue
        if cur_start is None:
            cur_start = start
        cur.append(line)
    close(off)
    if fence or math:
        blocks[-1].kind = "code"
    # mark what must never be humanized
    in_refs = False
    depth = 0
    for b in blocks:
        if b.kind == "heading":
            in_refs = bool(REFS_HEADING_RE.match(b.raw.strip()))
        elif b.kind == "div":
            depth = depth + 1 if re.match(r"^:::+\s*\S", b.raw.strip()) else max(0, depth - 1)
        elif in_refs or depth:
            b.kind = "excluded"
        elif b.raw.lstrip().startswith("[^"):
            b.kind = "footnote"
        elif b.kind == "paragraph" and not norm(b.raw):
            b.kind = "comment"
        elif b.kind == "paragraph" and re.match(r"^\s*(\\|<[a-z]|\$\$)", b.raw):
            b.kind = "raw"
    return blocks


def list_items(raw: str) -> list[str]:
    items: list[str] = []
    for line in raw.splitlines():
        if LIST_ITEM_RE.match(line):
            items.append(line.strip())
        elif items:
            items[-1] += " " + line.strip()
    return items


def eligible(b: Block) -> bool:
    if FORM_RE.search(b.raw):                         # questionnaire / form items stay as respondents saw them
        return False
    if b.kind == "paragraph":
        return words(b.raw) > 0
    if b.kind == "list":
        items = list_items(COMMENT_RE.sub("", b.raw))
        return bool(items) and words(b.raw) >= 25 and words(b.raw) / len(items) >= 6
    return False


def prepare(b: Block) -> tuple[str, list[str], bool]:
    """Text to send (comments removed, one line per paragraph / list item), the comments, comments-first flag."""
    comments = COMMENT_RE.findall(b.raw)
    lead = b.raw.lstrip().startswith("<!--")
    body = COMMENT_RE.sub(" ", b.raw)
    if b.kind == "list":
        text = "\n".join(" ".join(i.split()) for i in list_items(body))
    else:
        text = " ".join(body.split())
    return text, comments, lead


# ---------------------------------------------------------------- plan

def load_ledger(t: Target | None = None) -> dict:
    f = project().dissertation / "humanize_ledger.json"
    return json.loads(f.read_text(encoding="utf-8")) if f.exists() else {"blocks": {}, "runs": []}


def humanized_hashes() -> set[str]:
    return {h for hs in load_ledger()["blocks"].values() for h in hs}


class HumanizedIndex:
    """Which blocks are already humanized. A block still counts after small fixes made after humanizing
    (a hyphen, a restored term, a spelling correction): it matches when >= 90% of its words are unchanged."""

    def __init__(self):
        led = load_ledger()
        self.hashes = {h for hs in led["blocks"].values() for h in hs}
        self.texts = {f: [t.split() for t in ts] for f, ts in led.get("texts", {}).items()}

    def done(self, file: str, raw: str) -> bool:
        if digest(raw) in self.hashes:
            return True
        import difflib
        w = norm(raw).split()
        for t in self.texts.get(file, []):
            if abs(len(t) - len(w)) <= max(3, len(w) // 10):
                if difflib.SequenceMatcher(None, w, t, autojunk=False).ratio() >= 0.9:
                    return True
        return False


def rel(p: Path) -> str:
    return p.resolve().relative_to(project().root.resolve()).as_posix()


def candidates(t: Target) -> list[dict]:
    """Every eligible prose block of the target, in document order."""
    out = []
    for f in t.files:
        text = f.read_text(encoding="utf-8")
        for i, b in enumerate(segment(text)):
            if eligible(b):
                send, comments, lead = prepare(b)
                out.append({"file": rel(f), "index": i, "start": b.start, "end": b.end, "raw": b.raw,
                            "kind": b.kind, "section": b.section, "send": send, "comments": comments,
                            "comments_first": lead, "words": len(send.split())})
    return out


def build_units(t: Target, changed_only: bool, section: str | None, s: dict) -> tuple[list[dict], int]:
    """The blocks to send, padded with neighbouring paragraphs where a selection is too small.

    Grubby needs at least 50 words, and a few sentences on their own lose their context. So every run of
    selected blocks (a new paragraph, an edited sentence, a short appendix) shorter than chunk_min is sent
    together with the paragraphs around it, which are humanized again as well. Nothing is ever left out for
    being too small. Returns (units, number of padding blocks added).
    """
    cand = candidates(t)
    idx = HumanizedIndex() if changed_only else None
    sel = [i for i, u in enumerate(cand)
           if (not section or section.lower() in u["section"].lower())
           and not (idx and idx.done(u["file"], u["raw"]))]
    if not sel:
        return [], 0
    lo = max(GRUBBY_MIN, int(s["chunk_min"]))
    chosen = set(sel)
    runs, cur = [], [sel[0]]
    for i in sel[1:]:
        if i == cur[-1] + 1:
            cur.append(i)
        else:
            runs.append(cur)
            cur = [i]
    runs.append(cur)
    for r in runs:                                    # pad each short run with its neighbours, nearest first
        a, b = r[0], r[-1]
        w = sum(cand[i]["words"] for i in range(a, b + 1))
        step = 0
        while w < lo and (a > 0 or b < len(cand) - 1):
            if (step % 2 == 0 and b < len(cand) - 1) or a == 0:
                b += 1
                if b not in chosen:
                    w += cand[b]["words"]
                    chosen.add(b)
            else:
                a -= 1
                if a not in chosen:
                    w += cand[a]["words"]
                    chosen.add(a)
            step += 1
    picked = set(sel)
    units = [{**cand[i], "padding": i not in picked} for i in sorted(chosen)]
    total = sum(u["words"] for u in units)
    if total < lo:                                    # the whole target is tiny: borrow from a neighbouring target
        order = all_targets()
        names = [x.name for x in order]
        k = names.index(t.name) if t.name in names else -1
        for j in (k - 1, k + 1):
            if total >= lo or k < 0 or not 0 <= j < len(order):
                continue
            extra = candidates(order[j])
            before = j < k
            for u in (reversed(extra) if before else extra):
                if total >= lo:
                    break
                u = {**u, "padding": True, "context": True}   # context only: its own target humanizes it
                units = [u] + units if before else units + [u]
                total += u["words"]
    return units, sum(1 for u in units if u["padding"])


def atoms_of(units: list[dict], amax: int) -> list[dict]:
    """Sentences (or list items): the smallest pieces a chunk boundary may fall between."""
    out = []
    for ui, u in enumerate(units):
        pieces = u["send"].splitlines() if u["kind"] == "list" else SENTENCE_SPLIT.split(u["send"])
        cut = []
        for p in pieces:
            w = p.split()
            if len(w) > amax and u["kind"] != "list":         # a giant sentence: split on words
                cut += [" ".join(w[i:i + amax]) for i in range(0, len(w), amax)]
            else:
                cut.append(p)
        for j, p in enumerate(cut):
            out.append({"unit": ui, "text": p, "words": len(p.split()), "last": j == len(cut) - 1})
    return out


def make_chunks(units: list[dict], s: dict) -> list[dict]:
    """Optimal split into chunks of 50..chunk_max words (dynamic programming over sentence boundaries).

    Every chunk is as close to chunk_target as possible. A chunk prefers to end at a section break, then at a
    paragraph break, and is cut inside a paragraph only when nothing else fits (the parts are joined again
    when the results are applied). Every word is covered: there is no 'too small' or 'too big' remainder.
    """
    lo, aim, cap = max(GRUBBY_MIN, int(s["chunk_min"])), int(s["chunk_target"]), int(s["chunk_max"])
    cap = max(cap, 2 * GRUBBY_MIN + 20)
    amax = max(20, min(120, (cap - GRUBBY_MIN) // 2))
    at = atoms_of(units, amax)
    n = len(at)

    def boundary(i: int) -> float:                    # cost of ending a chunk after atom i
        if i == n - 1:
            return 0.0
        a, b = at[i], at[i + 1]
        if not a["last"]:
            return 25.0                               # inside a paragraph
        ua, ub = units[a["unit"]], units[b["unit"]]
        if ua["file"] != ub["file"] or ua["section"] != ub["section"]:
            return 0.0                                # section or file break: the natural place
        if ub["index"] - ua["index"] > 2:
            return 0.5                                # a figure or table sits between them
        return 1.0                                    # paragraph break

    prefix = [0]
    for x in at:
        prefix.append(prefix[-1] + x["words"])
    hard_min = GRUBBY_MIN if prefix[-1] >= GRUBBY_MIN else 1
    inf = float("inf")
    best = [inf] * (n + 1)
    back = [-1] * (n + 1)
    best[0] = 0.0
    for j in range(1, n + 1):
        for i in range(j - 1, -1, -1):
            w = prefix[j] - prefix[i]
            if w > cap and j - i > 1:
                break
            if w >= hard_min and best[i] < inf:
                c = best[i] + 10 * ((w - aim) / aim) ** 2 + (6 if w < lo else 0) + boundary(j - 1)
                if c < best[j]:
                    best[j], back[j] = c, i
    if best[n] == inf:                                # cannot happen with sentence-sized atoms; be safe anyway
        die("could not split the text into chunks; raise humanizer.chunk_max in project.yaml")
    cuts, j = [], n
    while j > 0:
        cuts.append((back[j], j))
        j = back[j]
    chunks = []
    for i, j in reversed(cuts):
        pieces: list[dict] = []
        for x in at[i:j]:
            if pieces and pieces[-1]["unit"] == x["unit"]:
                sep = "\n" if units[x["unit"]]["kind"] == "list" else " "
                pieces[-1]["text"] += sep + x["text"]
            else:
                pieces.append({"unit": x["unit"], "text": x["text"]})
        chunks.append({"pieces": pieces, "text": "\n\n".join(p["text"] for p in pieces),
                       "words": prefix[j] - prefix[i]})
    count: Counter = Counter(p["unit"] for c in chunks for p in c["pieces"])
    seen: Counter = Counter()
    for c in chunks:
        for p in c["pieces"]:
            p["parts"], p["part"] = count[p["unit"]], seen[p["unit"]]
            seen[p["unit"]] += 1
    return chunks


def cmd_plan(a, s):
    if not s.get("enabled", True):
        die("the humanizer is disabled for this project (humanizer.enabled: false in project.yaml)")
    if a.request_max and a.request_max < int(s["chunk_max"]):   # never send more than the account accepts
        s = {**s, "chunk_max": a.request_max, "chunk_target": min(int(s["chunk_target"]), a.request_max)}
        print(f"chunks capped at {a.request_max} words (the account's max_words_per_request)")
    total, made = 0, []
    budget_left = a.budget
    for t in targets(a.target):
        if t.plan_file.exists() and not a.force:
            p = json.loads(t.plan_file.read_text(encoding="utf-8"))
            left = [c["id"] for c in p["chunks"] if c["status"] in OPEN]
            if left:
                die(f"{t.prefix}: a plan is already in progress ({len(left)} chunk(s) left). Continue it "
                    f"(humanize.py next {t.name}), apply it, or re-plan with --force.", 2)
        units, padding = build_units(t, a.changed, a.section, s)
        if t.work.exists() and a.force:
            shutil.rmtree(t.work / "chunks", ignore_errors=True)
            t.plan_file.unlink(missing_ok=True)
        if not units:
            print(f"{t.prefix}: nothing to humanize" + (" (all prose already humanized)" if a.changed else ""))
            continue
        chunks = make_chunks(units, s)
        cdir = t.work / "chunks"
        cdir.mkdir(parents=True, exist_ok=True)
        for i, c in enumerate(chunks, 1):
            c["id"] = f"{t.prefix}-{i:03d}"
            c["status"] = "pending"
            c["issues"] = []
            if budget_left is not None:               # in document order; a smaller later chunk may still fit
                if c["words"] <= budget_left:
                    budget_left -= c["words"]
                else:
                    c["status"] = "deferred"
            (cdir / f"{c['id']}.in.txt").write_text(c["text"] + "\n", encoding="utf-8")
        if budget_left is not None:
            now_w = sum(c["words"] for c in chunks if c["status"] == "pending")
            later = [c for c in chunks if c["status"] == "deferred"]
            print(f"{t.prefix}: budget: {len(chunks) - len(later)} chunk(s), {now_w} words now; {len(later)} chunk(s), "
                  f"{sum(c['words'] for c in later)} words deferred until there are Grubby words again")
        if padding:
            print(f"{t.prefix}: {padding} neighbouring paragraph(s) added as context so every chunk reaches "
                  f"{max(GRUBBY_MIN, int(s['chunk_min']))} words; they are humanized again too")
        plan = {"target": t.name, "mode": s["mode"], "tool": TOOL, "created": now(), "changed_only": a.changed,
                "section": a.section, "settings": {k: s[k] for k in ("chunk_min", "chunk_target", "chunk_max")},
                "account": {"request_min": a.request_min, "request_max": a.request_max},   # from check_quota
                "units": units, "chunks": chunks}
        save_json(t.plan_file, plan)
        w = sum(c["words"] for c in chunks)
        total += w
        made.append(t)
        sizes = [c["words"] for c in chunks]
        print(f"{t.prefix}: {len(units)} prose block(s) -> {len(chunks)} chunk(s), {w} words "
              f"(chunk sizes {min(sizes)}-{max(sizes)}, mean {w // len(chunks)})")
    if made:
        print(f"\nGrubby words needed: {total} (mode: {MODE_LABELS.get(s['mode'], s['mode'])})"
              + (f"; with --budget {a.budget}, {a.budget - budget_left} words are sent now" if a.budget else "")
              + ". Check the balance with the Grubby MCP tool check_quota before sending.")
        print(f"Next: humanize.py next {a.target}")


# ---------------------------------------------------------------- next / put / skip

def load_plan(t: Target) -> dict:
    if not t.plan_file.exists():
        die(f"{t.prefix}: no humanizer plan. Run humanize.py plan {t.name} first.")
    return json.loads(t.plan_file.read_text(encoding="utf-8"))


def find_chunk(plan: dict, cid: str) -> dict:
    for c in plan["chunks"]:
        if c["id"] == cid:
            return c
    die(f"no chunk {cid} in the plan")


def clean(text: str) -> str:
    text = text.replace("\r\n", "\n").strip()
    text = re.sub(r"^```\w*\n|\n```$", "", text)                       # stray code fence around the result
    text = text.replace("—", " - ").replace("–", "-")
    text = re.sub(r"[ \t]+\n", "\n", text)
    return re.sub(r"\n{3,}", "\n\n", text).strip()


def quotes(text: str) -> list[str]:
    return [q.strip() for q in QUOTE_RE.findall(text) if len(q.split()) >= 3]


def numbers(text: str) -> Counter:
    t = REF_USE.sub(" ", text)
    t = re.sub(r"@[\w:.\-]+", " ", t)
    t = re.sub(r"(?m)^\s*\d+[.)]\s+", " ", t)          # list numbering is formatting, not data
    return Counter(n.replace(" ", "") for n in NUMBER_RE.findall(t))


def split_output(out: str, plan: dict, c: dict) -> tuple[list[str] | None, list[str]]:
    """Map the result back onto the chunk's pieces. Returns (texts per piece or None, problems)."""
    want = len(c["pieces"])
    paras = [p.strip() for p in re.split(r"\n\s*\n", out) if p.strip()]
    kinds = [plan["units"][p["unit"]]["kind"] for p in c["pieces"]]
    if len(paras) != want and "list" in kinds:     # a list may come back with blank lines between its items
        merged: list[str] = []
        for p in paras:
            if merged and LIST_ITEM_RE.match(p) and LIST_ITEM_RE.match(merged[-1].splitlines()[-1]):
                merged[-1] += "\n" + p
            else:
                merged.append(p)
        paras = merged
    if len(paras) != want:
        return None, [f"paragraph count changed: the chunk has {want} paragraph(s), the result has {len(paras)}. "
                      "Put a blank line between paragraphs so they line up with the input, or use --merge to "
                      "accept the result as one paragraph"]
    problems = []
    for p, k, txt in zip(c["pieces"], kinds, paras):
        if k == "list":
            n_in = len(p["text"].splitlines())
            n_out = len([ln for ln in txt.splitlines() if LIST_ITEM_RE.match(ln)])
            if n_in != n_out:
                problems.append(f"a list had {n_in} item(s) and came back with {n_out}; restore the bullets")
    return paras, problems


def validate(plan: dict, c: dict, out: str, merge: bool) -> tuple[list[str], list[str], list[str] | None]:
    errors, warns = [], []
    src = c["text"]
    if not out.strip():
        return ["the result is empty"], [], None
    for label, a_, b_ in (("citation", Counter(find_citekeys(src)), Counter(find_citekeys(out))),
                          ("cross-reference", Counter(REF_USE.findall(src)), Counter(REF_USE.findall(out)))):
        for k in a_ - b_:
            errors.append(f"{label} @{k} is missing (restore it exactly where the claim it supports now sits)")
        for k in b_ - a_:
            errors.append(f"{label} @{k} was added or duplicated; remove it")
    flat_out = " ".join(out.replace("“", '"').replace("”", '"').split())
    for q in quotes(src):
        if " ".join(q.split()) not in flat_out:
            errors.append(f'direct quote changed: "{q[:70]}" must appear word for word, in quotation marks')
    ni, no = numbers(src), numbers(out)
    for n in ni - no:
        errors.append(f"number {n} is missing or changed (numbers and results must stay exactly as written)")
    for n in no - ni:
        errors.append(f"number {n} was introduced by the humanizer; remove it or restore the original figure")
    ratio = words(out) / max(1, words(src))
    if not 0.6 <= ratio <= 1.6:
        warns.append(f"length changed a lot ({int(ratio * 100)}% of the input); check nothing was lost or added")
    if re.search(r"^#{1,6}\s", out, re.M):
        warns.append("the result contains a heading line; headings are never sent, remove it")
    if merge:
        if any(plan["units"][p["unit"]]["kind"] == "list" for p in c["pieces"]):
            errors.append("--merge cannot be used on a chunk that contains a list")
            return errors, warns, None
        if len(c["pieces"]) > 1 and any(p["parts"] > 1 for p in c["pieces"]):
            errors.append("--merge cannot be used here: this chunk starts or ends inside a paragraph. Put blank "
                          "lines back between the paragraphs instead")
            return errors, warns, None
        return errors, warns, [" ".join(out.split())]
    parts, problems = split_output(out, plan, c)
    return errors + problems, warns, parts


OPEN = ("pending", "needs-repair", "needs-review")
CHUNK_ID_RE = re.compile(r"^(?:c\d+|[A-Z]|front)-\d{3}$")


def style_profile() -> dict | None:
    try:
        import style
        return style.load()
    except Exception:                                   # noqa: BLE001 - no style.yaml is fine
        return None


def chunk_files(t: Target, cid: str) -> tuple[Path, Path, Path]:
    d = t.work / "chunks"
    return d / f"{cid}.in.txt", d / f"{cid}.out.txt", d / f"{cid}.raw.txt"


def print_chunk(t: Target, plan: dict, c: dict, left: int) -> None:
    print(f"CHUNK {c['id']} ({c['words']} words, {left} open incl. this one)")
    if c["status"] == "needs-review":
        print("NEEDS REVIEW: read the result against the input for these points:")
        for f in c.get("flags", []):
            print(f"  REVIEW  {f}")
        print(f"  Result: {project().rel(chunk_files(t, c['id'])[1])}. If the meaning is right: humanize.py accept "
              f"{c['id']}. If not: fix single words exactly, or re-send one paragraph (humanize.py next {c['id']} "
              "--para N). Never reword sentences by hand.")
        return
    if c["status"] == "needs-repair":
        print("Previous result needs repair:\n  " + "\n  ".join(c["issues"]))
    print(f"Call: humanize_text(text=<the chunk below, exactly as printed>, mode=\"{plan['mode']}\")  "
          f"[{MODE_LABELS.get(plan['mode'], plan['mode'])}; always pass mode explicitly]. "
          f"Then write humanized_text unchanged to a file and: humanize.py put {c['id']} --file <that file>")
    print(f"Input file: {project().rel(chunk_files(t, c['id'])[0])}")
    print("-----BEGIN CHUNK-----")
    print(c["text"])
    print("-----END CHUNK-----")


def cmd_next(a, s):
    if a.target and CHUNK_ID_RE.match(a.target):          # a specific chunk (or one of its paragraphs)
        t = target_of_chunk(a.target)
        plan = load_plan(t)
        c = find_chunk(plan, a.target)
        if a.para:
            k = a.para
            if not 1 <= k <= len(c["pieces"]):
                die(f"{c['id']} has {len(c['pieces'])} paragraph(s)")
            texts = [c["pieces"][k - 1]["text"]]
            request_min = int((plan.get("account") or {}).get("request_min") or 0)   # the account's, if known
            if len(texts[0].split()) < request_min and k < len(c["pieces"]):
                texts.append(c["pieces"][k]["text"])      # too short for Grubby alone: send it with the next one
            print(f"PARAGRAPH{'S' if len(texts) > 1 else ''} {k}{f'-{k + 1}' if len(texts) > 1 else ''} of "
                  f"{c['id']} ({sum(len(x.split()) for x in texts)} words). Call: humanize_text(text=<below>, "
                  f"mode=\"{plan['mode']}\"), then: humanize.py put {c['id']} --para {k} --file <result>")
            print("-----BEGIN CHUNK-----")
            print("\n\n".join(texts))
            print("-----END CHUNK-----")
            return
        print_chunk(t, plan, c, 1)
        return
    pending, deferred = [], []
    for t in targets(a.target):
        if t.plan_file.exists():
            plan = load_plan(t)
            pending += [(t, plan, c) for c in plan["chunks"] if c["status"] in OPEN]
            deferred += [(t, plan, c) for c in plan["chunks"] if c["status"] == "deferred"]
    if a.list:
        for t, plan, c in pending + deferred:
            print(f"{c['id']}  {c['words']:>4} words  {c['status']}")
        print(f"{len(pending)} open chunk(s), {sum(c['words'] for _, _, c in pending)} words"
              + (f"; {len(deferred)} deferred (over budget), {sum(c['words'] for _, _, c in deferred)} words"
                 if deferred else ""))
        return
    if not pending:
        extra = f" ({len(deferred)} chunk(s) deferred until there are Grubby words again)" if deferred else ""
        print("no chunks waiting" + extra + ". Apply: humanize.py apply " + (a.target or "all"))
        return
    review = [x for x in pending if x[2]["status"] == "needs-review"]
    t, plan, c = (review or pending)[0]                       # finish reviews before sending more
    print_chunk(t, plan, c, len(pending))


def store(t: Target, plan: dict, c: dict, text: str, merge: bool, fresh: bool, s: dict) -> int:
    """Save a result (fresh = straight from Grubby, else a repaired file), auto-fix, validate, and report."""
    import humanize_checks as hc
    _, outf, rawf = chunk_files(t, c["id"])
    out, notes = hc.autofix(clean(text), style_profile())
    errors, warns, parts = validate(plan, c, out, merge)
    if parts:                                                  # put list markers and bold labels back
        changed = False
        for i, p in enumerate(c["pieces"]):
            if plan["units"][p["unit"]]["kind"] == "list" and i < len(parts):
                parts[i], ch = hc.restore_list_format(p["text"], parts[i])
                changed |= ch
        if changed:
            out = "\n\n".join(parts)
            notes.append("list formatting restored (markers and bold labels)")
    if fresh or not rawf.exists():
        rawf.write_text(out + "\n", encoding="utf-8")         # Grubby's own text: the yardstick for repairs
        c["review_ok"] = False
    outf.write_text(out + "\n", encoding="utf-8")
    raw = rawf.read_text(encoding="utf-8").strip()
    # The three safeguards: Grubby writes the text. Repairs restore exact words only, stay small, and never
    # bring back the original (pre-humanizer) wording; anything bigger goes back to Grubby.
    share, longest = hc.repair_size(raw, out)
    max_share, max_span = float(s.get("repair_max_share", 0.10)), int(s.get("repair_max_span", 8))
    if share > max_share or longest > max_span:
        errors.append(f"the repairs change {int(share * 100)}% of Grubby's words (longest change {longest} words); "
                      f"the limit is {int(max_share * 100)}% and {max_span} words in one place. Hand rewording makes "
                      f"the text AI-written again: re-send the paragraph instead (humanize.py next {c['id']} --para N)")
    for run in hc.pasted_original(c["text"], raw, out):
        errors.append(f"original wording pasted back: \"{run}...\". Restore exact single words only, or re-send the "
                      f"paragraph to Grubby (humanize.py next {c['id']} --para N); never put an original sentence back")
    errors += hc.definition_errors(c["text"], out)
    warns += hc.side_effect_warnings(c["text"], out)
    flags = hc.meaning_flags([p["text"] for p in c["pieces"]], parts, c["text"], out) if not errors else []
    c.update({"issues": errors, "warnings": warns, "flags": flags, "autofix": notes, "merged": merge,
              "result": parts if not errors else None, "out_words": words(out), "returned": now(),
              "repair_share": round(share, 3)})
    c["status"] = ("needs-repair" if errors else "needs-review" if flags and not c.get("review_ok") else "done")
    save_json(t.plan_file, plan)
    label = {"needs-repair": "NEEDS REPAIR", "needs-review": "NEEDS REVIEW", "done": "OK"}[c["status"]]
    print(f"{c['id']}: {label} ({c['words']} -> {c['out_words']} words"
          + (f", {int(share * 100)}% repaired by hand" if share else "") + ")")
    for n in notes:
        print(f"  auto-fix {n}")
    for e in errors:
        print(f"  ERROR   {e}")
    if c["status"] == "needs-review":
        for f in flags:
            print(f"  REVIEW  {f}")
        src_paras = [p["text"] for p in c["pieces"]]
        shown = {int(m) for f in flags for m in re.findall(r"^paragraph (\d+):", f)}
        for k in sorted(shown):
            if parts and k <= len(parts):
                print(f"  --- paragraph {k} input:\n    {src_paras[k - 1]}\n  --- paragraph {k} result:\n    {parts[k - 1]}")
        print(f"  Read the result against the input. Right: humanize.py accept {c['id']}. Wrong: fix single words "
              f"exactly in {project().rel(outf)} and run humanize.py recheck {c['id']}, or re-send the paragraph "
              f"(humanize.py next {c['id']} --para N).")
    elif errors:
        print(f"  Fix {project().rel(outf)} (only the exact items listed) and run humanize.py recheck {c['id']}, "
              f"or re-send the broken paragraph: humanize.py next {c['id']} --para N")
    for w in warns:
        print(f"  warning {w}")
    left = sum(1 for x in plan["chunks"] if x["status"] in OPEN)
    print(f"{left} open chunk(s) in {t.prefix}" + ("" if left else f". Next: humanize.py apply {t.name}"))
    return 0 if c["status"] == "done" else 2


def read_result(a) -> str:
    return Path(a.file).read_text(encoding="utf-8-sig") if a.file else sys.stdin.buffer.read().decode("utf-8-sig")


def cmd_put(a, s):
    t = target_of_chunk(a.chunk)
    plan = load_plan(t)
    c = find_chunk(plan, a.chunk)
    if not a.para:
        sys.exit(store(t, plan, c, read_result(a), a.merge, True, s))
    # one re-sent paragraph (or two, when a short one went with the next): splice it into the result and raw
    import humanize_checks as hc
    _, outf, rawf = chunk_files(t, c["id"])
    if not outf.exists():
        die(f"{c['id']} has no result yet; put the whole chunk first")
    new, _ = hc.autofix(clean(read_result(a)), style_profile())
    new_paras = [p.strip() for p in re.split(r"\n\s*\n", new) if p.strip()]
    k = a.para
    for f in (outf, rawf):
        if not f.exists():
            continue
        cur, _ = split_output(f.read_text(encoding="utf-8").strip(), plan, c)
        if cur is None:
            die(f"{c['id']}: the stored result does not line up with the input paragraphs; put the whole chunk "
                "again instead of one paragraph")
        cur[k - 1:k - 1 + len(new_paras)] = new_paras
        f.write_text("\n\n".join(cur) + "\n", encoding="utf-8")
    print(f"{c['id']}: paragraph {k}{f'-{k + len(new_paras) - 1}' if len(new_paras) > 1 else ''} replaced with "
          "Grubby's new result")
    c["review_ok"] = False
    sys.exit(store(t, plan, c, outf.read_text(encoding="utf-8"), c.get("merged", False), False, s))


def cmd_recheck(a, s):
    t = target_of_chunk(a.chunk)
    plan = load_plan(t)
    c = find_chunk(plan, a.chunk)
    f = chunk_files(t, c["id"])[1]
    if not f.exists():
        die(f"{c['id']} has no stored result yet; use put")
    sys.exit(store(t, plan, c, f.read_text(encoding="utf-8"), a.merge or c.get("merged", False), False, s))


def cmd_accept(a, s):
    """The reviewer has read the result against the input and the meaning is right."""
    t = target_of_chunk(a.chunk)
    plan = load_plan(t)
    c = find_chunk(plan, a.chunk)
    if c["status"] != "needs-review":
        die(f"{c['id']} is {c['status']}, not waiting for review")
    c["review_ok"], c["review_note"], c["status"] = True, a.note, "done"
    save_json(t.plan_file, plan)
    left = sum(1 for x in plan["chunks"] if x["status"] in OPEN)
    print(f"{c['id']}: accepted after review. {left} open chunk(s) in {t.prefix}"
          + ("" if left else f". Next: humanize.py apply {t.name}"))


def cmd_skip(a, s):
    t = target_of_chunk(a.chunk)
    plan = load_plan(t)
    c = find_chunk(plan, a.chunk)
    c["status"], c["result"], c["skip_reason"] = "skipped", None, a.reason
    save_json(t.plan_file, plan)
    print(f"{c['id']}: skipped, the original text is kept")


# ---------------------------------------------------------------- apply

def rebuild(u: dict, text: str) -> str:
    if not u["comments"]:
        return text
    cm = " ".join(u["comments"])
    return f"{cm}\n{text}" if u["comments_first"] else f"{text} {cm}"


def cmd_apply(a, s):
    rc = 0
    for t in targets(a.target):
        if not t.plan_file.exists():
            if a.target not in (None, "all"):
                die(f"{t.prefix}: no plan to apply")
            continue
        rc = max(rc, apply_one(t, s, a.allow_skipped, a.partial))
    sys.exit(rc)


def apply_one(t: Target, s: dict, allow_skipped: bool = False, partial: bool = False) -> int:
    plan = load_plan(t)
    left = [c["id"] for c in plan["chunks"] if c["status"] in OPEN]
    deferred = [c for c in plan["chunks"] if c["status"] == "deferred"]
    if deferred and not left:                         # over the --budget: these wait for more Grubby words
        partial = True
    if (left or deferred) and partial:                # e.g. out of Grubby words: apply what is done, the rest
        for c in plan["chunks"]:                      # is picked up later by 'plan --changed'
            if c["status"] in OPEN + ("deferred",):
                c["status"], c["skip_reason"] = "skipped", "not sent yet (partial apply)"
        allow_skipped = True
        print(f"{t.prefix}: partial apply, {len(left) + len(deferred)} chunk(s) not sent yet stay as written; "
              f"humanize.py plan {t.name} --changed picks them up later")
    elif left:
        print(f"{t.prefix}: not applied, {len(left)} chunk(s) still open: {', '.join(left[:8])}"
              + (" ..." if len(left) > 8 else ""))
        return 2
    skipped = [c["id"] for c in plan["chunks"] if c["status"] == "skipped"]
    if skipped and not allow_skipped:
        print(f"{t.prefix}: not applied, {len(skipped)} chunk(s) were skipped ({', '.join(skipped[:8])}), so that "
              "text would stay un-humanized. Send them to Grubby (humanize.py put <id> after a new result), or "
              "pass --allow-skipped if the author decided to keep them as written.")
        return 2
    units = plan["units"]
    new_text: dict[int, list[str | None]] = {i: [None] * 1 for i in range(len(units))}
    drop: set[int] = set()
    for c in plan["chunks"]:
        if c["status"] != "done":
            continue
        if c.get("merged") and len(c["pieces"]) > 1:
            first = c["pieces"][0]["unit"]
            new_text[first] = [c["result"][0]]
            drop |= {p["unit"] for p in c["pieces"][1:]}
            units[first]["merged_comments"] = [cm for p in c["pieces"] for cm in units[p["unit"]]["comments"]]
            continue
        for p, txt in zip(c["pieces"], c["result"]):
            slot = new_text[p["unit"]]
            if p["parts"] > 1:
                if len(slot) != p["parts"]:
                    new_text[p["unit"]] = slot = [None] * p["parts"]
                slot[p["part"]] = txt
            else:
                slot[0] = txt
    by_file: dict[str, list[tuple[int, dict]]] = {}
    for i, u in enumerate(units):
        by_file.setdefault(u["file"], []).append((i, u))
    ledger = load_ledger(t)
    root = project().root
    applied_words_in = applied_words_out = blocks_changed = 0
    for frel, items in by_file.items():
        path = root / frel
        text = path.read_text(encoding="utf-8")
        edits = []
        for i, u in items:
            if u.get("context"):                          # borrowed from another chapter for context only
                continue
            span = (u["start"], u["end"])
            if text[span[0]:span[1]] != u["raw"]:
                hits = [m.start() for m in re.finditer(re.escape(u["raw"]), text)]
                if len(hits) != 1:
                    print(f"{t.prefix}: {frel} changed since the plan was made (a planned paragraph is no longer "
                          f"there). Nothing was written. Re-plan: humanize.py plan {t.name} --force")
                    return 2
                span = (hits[0], hits[0] + len(u["raw"]))
            if i in drop:
                edits.append((span, None, u))
                continue
            slot = new_text.get(i, [None])
            if any(x is None for x in slot):
                continue                                  # skipped chunk: keep the original
            body = ("\n" if u["kind"] == "list" else " ").join(slot)
            if u["kind"] == "list":
                body = "\n".join(ln.strip() for ln in body.splitlines() if ln.strip())
            uu = {**u, "comments": u.get("merged_comments", u["comments"])}
            edits.append((span, rebuild(uu, body), u))
        for (st, en), rep, u in sorted(edits, key=lambda e: e[0][0], reverse=True):
            if rep is None:                               # merged into the previous paragraph: drop with its gap
                while st > 0 and text[st - 1] in "\r\n":
                    st -= 1
                text = text[:st] + text[en:]
                continue
            text = text[:st] + rep + text[en:]
            applied_words_in += words(u["raw"])
            applied_words_out += words(rep)
            blocks_changed += 1
            ledger["blocks"].setdefault(frel, []).append(digest(rep))
            ledger.setdefault("texts", {}).setdefault(frel, []).append(norm(rep))
        path.write_text(text, encoding="utf-8")
    run = {"date": now(), "tool": TOOL, "mode": plan["mode"], "chunks": len(plan["chunks"]),
           "skipped": sum(1 for c in plan["chunks"] if c["status"] == "skipped"), "blocks": blocks_changed,
           "words_in": applied_words_in, "words_out": applied_words_out, "changed_only": plan.get("changed_only"),
           "partial": any(c.get("skip_reason", "").startswith("not sent yet") for c in plan["chunks"]),
           # how much of the applied text is Grubby's own: hand repairs per chunk (safeguard record)
           "hand_repair_max": max((c.get("repair_share", 0) for c in plan["chunks"] if c["status"] == "done"),
                                  default=0),
           "hand_repair_words": sum(round(c.get("repair_share", 0) * c.get("out_words", 0))
                                    for c in plan["chunks"] if c["status"] == "done"),
           "reviewed": sum(1 for c in plan["chunks"] if c.get("review_ok"))}
    ledger["runs"].append(run)
    save_json(t.ledger_file, ledger)
    archive = t.work / "runs" / datetime.now().strftime("%Y%m%d-%H%M%S")
    archive.mkdir(parents=True, exist_ok=True)
    shutil.move(str(t.plan_file), archive / "plan.json")
    if (t.work / "chunks").exists():
        shutil.move(str(t.work / "chunks"), archive / "chunks")
    record(t, run)
    print(f"{t.prefix}: APPLIED {blocks_changed} block(s), {applied_words_in} -> {applied_words_out} words "
          f"({run['skipped']} chunk(s) kept as written). Grubby wrote all but {run['hand_repair_words']} word(s) "
          f"(exact repairs, at most {run['hand_repair_max']:.0%} of a chunk); {run['reviewed']} chunk(s) reviewed. "
          f"Run record: {project().rel(archive)}")
    return 0


def record(t: Target, run: dict) -> None:
    """Log the run for the provenance record and the AI-use statement."""
    data = load_log()
    data["runs"].append({"target": t.name, **run})
    save_json(log_file(), data)
    if t.chapter is not None:
        import provenance
        p = provenance.load(t.chapter)
        p["events"].append({"type": "humanizer", **run})
        provenance.save(t.chapter, p)
        st = chapter_dir(t.chapter) / "state.json"
        if st.exists() and json.loads(st.read_text(encoding="utf-8")).get("current"):
            import subprocess
            subprocess.run([sys.executable, str(Path(__file__).with_name("state.py")), "done", str(t.chapter),
                            "humanize", f"{run['words_in']} words via {TOOL}", "--project", project().slug],
                           capture_output=True)


# ---------------------------------------------------------------- status / discard

def coverage(t: Target) -> tuple[int, int]:
    """(prose words, of which already humanized) for the target's eligible blocks."""
    idx = HumanizedIndex()
    total = hum = 0
    for f in t.files:
        frel = rel(f)
        for b in segment(f.read_text(encoding="utf-8")):
            if eligible(b):
                w = words(b.raw)
                total += w
                hum += w if idx.done(frel, b.raw) else 0
    return total, hum


def cmd_status(a, s):
    print(f"Humanizer: {TOOL}, mode {MODE_LABELS.get(s['mode'], s['mode'])}, chunks "
          f"{GRUBBY_MIN}-{s['chunk_max']} words (aim {s['chunk_target']}, {s['chunk_min']}+ preferred)")
    pol = s["policy"]
    limit = float(pol["max_ai_score"])
    print(f"AI policy: AI use allowed; {pol['detector']} AI score must stay below {limit:g}%")
    scores = latest_scores()
    runs = load_log()["runs"]
    print(f"{'target':<8} {'prose words':>11} {'humanized':>10}  {'growth':>7}  {'AI score':>9}  plan")
    grand = [0, 0]
    gin = gout = 0
    for t in targets(a.target):
        total, hum = coverage(t)
        grand[0] += total
        grand[1] += hum
        plan = ""
        if t.plan_file.exists():
            p = load_plan(t)
            cnt = Counter(c["status"] for c in p["chunks"])
            plan = ", ".join(f"{v} {k}" for k, v in sorted(cnt.items()))
        w_in = sum(r.get("words_in", 0) for r in runs if r.get("target") == t.name)
        w_out = sum(r.get("words_out", 0) for r in runs if r.get("target") == t.name)
        gin, gout = gin + w_in, gout + w_out
        growth = f"{(w_out - w_in) / w_in:+.0%}" if w_in else "-"
        pct = f"{int(100 * hum / total)}%" if total else "-"
        print(f"{t.prefix:<8} {total:>11} {pct:>10}  {growth:>7}  {score_label(scores.get(t.name), limit):>9}  "
              f"{plan or '-'}")
    if grand[0]:
        growth = f"{(gout - gin) / gin:+.0%}" if gin else "-"
        print(f"{'total':<8} {grand[0]:>11} {int(100 * grand[1] / grand[0]):>9}%  {growth:>7}  "
              f"{score_label(scores.get('all'), limit):>9}  ({grand[0] - grand[1]} words not yet humanized)")
    if gin and (gout - gin) / gin > 0.10:
        print(f"note: humanizing made the text {(gout - gin) / gin:.0%} longer ({gin} -> {gout} words); check the "
              "chapters against their word targets (status.py)")
    over = [k for k, v in scores.items() if v["score"] >= limit]
    if over:
        print(f"ABOVE THE LIMIT: {', '.join(over)}. Re-humanize the passages the detector highlights "
              f"(humanize.py plan <n> --section \"<heading>\"), then record the new score.")


def score_label(sc: dict | None, limit: float) -> str:
    if not sc:
        return "-"
    return f"{sc['score']:g}% " + ("ok" if sc["score"] < limit else "HIGH")


def cmd_score(a, s):
    """Record an AI-detection score the author got (e.g. from Turnitin) for a chapter or the whole document."""
    pol = s["policy"]
    limit = float(pol["max_ai_score"])
    name = "all" if a.target == "all" else resolve(a.target).name
    if not 0 <= a.score <= 100:
        die("the score is a percentage between 0 and 100")
    data = load_log()
    data["scores"].append({"target": name, "score": a.score, "detector": a.detector or pol["detector"],
                           "date": now(), "note": a.note, "sections": a.section or []})
    save_json(log_file(), data)
    where = "the whole dissertation" if name == "all" else f"target {name}"
    if a.score < limit:
        print(f"recorded: {where} scored {a.score:g}% AI ({a.detector or pol['detector']}): below the {limit:g}% "
              "limit. OK.")
        return
    print(f"recorded: {where} scored {a.score:g}% AI: ABOVE the {limit:g}% limit set by the university.")
    print("Fix: re-humanize the passages the detector highlighted: humanize.py plan <n> --section \"<heading>\" "
          "(or the whole chapter again), then check again and record the new score.")
    sys.exit(2)


def cmd_discard(a, s):
    for t in targets(a.target):
        if t.plan_file.exists():
            t.plan_file.unlink()
            shutil.rmtree(t.work / "chunks", ignore_errors=True)
            print(f"{t.prefix}: plan discarded (the chapter was not changed)")


def main():
    init_cli()
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("plan"); p.add_argument("target")
    p.add_argument("--changed", action="store_true", help="only prose not humanized yet (new or edited text)")
    p.add_argument("--section", help="only blocks under headings containing this text")
    p.add_argument("--force", action="store_true", help="replace an unfinished plan")
    p.add_argument("--budget", type=int, help="Grubby words available now; chunks beyond it wait (deferred)")
    p.add_argument("--request-max", type=int,
                   help="the account's max_words_per_request from check_quota; chunks never exceed it")
    p.add_argument("--request-min", type=int,
                   help="the account's min_words_per_request from check_quota; a re-sent paragraph shorter than "
                        "this is sent together with the next one")
    n = sub.add_parser("next"); n.add_argument("target", nargs="?", default="all",
                                               help="a target, 'all', or a chunk id such as c1-007")
    n.add_argument("--list", action="store_true")
    n.add_argument("--para", type=int, help="with a chunk id: print only paragraph N, to re-send it alone")
    u = sub.add_parser("put"); u.add_argument("chunk"); u.add_argument("--file")
    u.add_argument("--merge", action="store_true")
    u.add_argument("--para", type=int, help="the result is a re-sent paragraph N of the chunk")
    r = sub.add_parser("recheck"); r.add_argument("chunk"); r.add_argument("--merge", action="store_true")
    ac = sub.add_parser("accept", help="the reviewer read a NEEDS REVIEW result and the meaning is right")
    ac.add_argument("chunk"); ac.add_argument("note", nargs="?", default="")
    k = sub.add_parser("skip"); k.add_argument("chunk"); k.add_argument("reason", nargs="?", default="")
    st = sub.add_parser("status"); st.add_argument("target", nargs="?", default="all")
    ay = sub.add_parser("apply"); ay.add_argument("target")
    ay.add_argument("--allow-skipped", action="store_true", help="apply although some chunks were skipped")
    ay.add_argument("--partial", action="store_true",
                    help="apply the finished chunks now (e.g. out of Grubby words); the rest stays for later")
    d = sub.add_parser("discard"); d.add_argument("target")
    sc = sub.add_parser("score", help="record an AI-detection score (Turnitin etc.) for a target or 'all'")
    sc.add_argument("target"); sc.add_argument("score", type=float)
    sc.add_argument("--detector", default="", help="default: ai_policy.detector (Turnitin)")
    sc.add_argument("--section", action="append", help="a section the detector highlighted (repeatable)")
    sc.add_argument("--note", default="")
    a = ap.parse_args()
    project()
    s = settings()
    {"plan": cmd_plan, "next": cmd_next, "put": cmd_put, "recheck": cmd_recheck, "skip": cmd_skip,
     "status": cmd_status, "apply": cmd_apply, "discard": cmd_discard, "score": cmd_score,
     "accept": cmd_accept}[a.cmd](a, s)


if __name__ == "__main__":
    main()
