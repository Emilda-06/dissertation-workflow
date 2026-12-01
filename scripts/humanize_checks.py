"""Checks and safe automatic fixes for humanizer results (used by humanize.py).

Automatic fixes change only formatting or single tokens, never Grubby's wording, so they cannot raise the AI
score:
  * citation form     (@key) / (@a; @b)  ->  [@key] / [@a; @b]   (pandoc renders "(Author (2025))" otherwise)
  * spelling          American forms -> the project's British forms (or the reverse), from style.py
  * terminology       variants listed in style.yaml 'terminology' -> the project's term (medium risk -> medium-risk)
  * list formatting   the original list markers (1. / -) and **bold labels** are put back

Checks:
  * definitions       every "full form (ABBR)" definition in the input must keep "(ABBR)"           -> error
  * meaning drift     reversed negation, changed claim strength next to a citation, dropped hedges,
                      changed self-reference (chapter -> paper), dropped names / qualifiers, low overlap of
                      key terms                                                                  -> review
  * side effects      a quote that now sits next to a citation without a page number             -> warning
  * repair size       a manual repair may change at most ~10% of Grubby's words and 12 in one place;
                      larger problems are re-sent to Grubby, never reworded by hand              -> error
"""
from __future__ import annotations

import difflib
import re
from collections import Counter

LIST_ITEM_RE = re.compile(r"^\s*([-*+]|\d+[.)])\s+")
BOLD_LABEL_RE = re.compile(r"^\*\*(.+?)\*\*")
PAREN_CITE_RE = re.compile(r"\((\s*-?@[A-Za-z0-9_][\w:.#$%&\-+?<>~/]*(?:\s*[;,]\s*-?@[A-Za-z0-9_][\w:.#$%&\-+?<>~/]*)*"
                           r"(?:,\s*p{1,2}\.\s*[\w\-–]+)?\s*)\)")
NEGATION_RE = re.compile(r"\b(?:not|no|never|none|nor|neither|cannot|nothing|nobody|unable)\b|n't\b", re.I)
HEDGE_RE = re.compile(r"\b(?:may|might|could|possibly|perhaps|likely|unlikely|appears?|seems?)\b", re.I)
SELF_RE = re.compile(r"\b(chapter|study|dissertation|thesis|paper|report|project|research)\b", re.I)
QUALIFIERS = ["only", "all", "every", "each", "none", "never", "always", "first", "free", "country", "most",
              "mainly", "unrelated"]
STRENGTH = {
    "strong": r"show|shows|shown|showed|demonstrat\w*|prov(?:e|es|ed|en)|establish\w*|confirm\w*|reveal\w*|"
              r"f(?:ind|inds|ound)|determin\w*",
    "medium": r"argu\w*|report\w*|recommend\w*|propos\w*|not(?:e|es|ed)|observ\w*|describ\w*|claim\w*|stat(?:e|es|ed)|"
              r"stress\w*|identif\w*|model\w*|term\w*|treat\w*|locat\w*|summari[sz]\w*|focus\w*|apply|appl(?:y|ies|ied)",
    "weak": r"suggest\w*|indicat\w*|hint\w*|speculat\w*|may|might|could",
}
STOP = set("""about above after again against among because before being below between both could during
each further having itself might other should their there these those through under until while which
within without would also into than that this with from have been were what when where will more most
some such only very just over same then them they your yours using used uses""".split())


# ---------------------------------------------------------------- automatic fixes

def spelling_pairs(spelling: str) -> list[tuple[str, str]]:
    """(wrong, right) word pairs for the project's spelling, with simple inflections."""
    try:
        from style import BRIT_AM
    except Exception:                                   # noqa: BLE001 - style.py is optional here
        return []
    skip = {"program", "license", "licence", "programme"}   # 'program' (software) and 'license' (verb) are valid
    out = []
    for b, a in BRIT_AM:
        if b in skip or a in skip:
            continue
        wrong, right = (a, b) if spelling == "british" else (b, a)
        out.append((wrong, right))
        if not wrong.endswith("s"):
            out.append((wrong + "s", right + "s"))
        if wrong.endswith(("ize", "ise")):
            out += [(wrong + "d", right + "d"), (wrong[:-1] + "ing", right[:-1] + "ing")]
    return out


def keep_case(src: str, rep: str) -> str:
    return rep[0].upper() + rep[1:] if src[:1].isupper() else rep


def autofix(text: str, style: dict | None) -> tuple[str, list[str]]:
    """Citation form, spelling and terminology. Returns (text, notes)."""
    notes = []
    new = PAREN_CITE_RE.sub(lambda m: f"[{m.group(1).strip()}]", text)
    if new != text:
        notes.append(f"citation form: {len(PAREN_CITE_RE.findall(text))} '(@key)' citation(s) written as '[@key]'")
        text = new
    if style:
        fixed = Counter()
        for wrong, right in spelling_pairs(style.get("spelling", "british")):
            rx = re.compile(rf"\b{re.escape(wrong)}\b", re.I)
            text, k = rx.subn(lambda m, r=right: keep_case(m.group(0), r), text)
            if k:
                fixed[f"{wrong}->{right}"] += k
        for term, variants in (style.get("terminology") or {}).items():
            for v in variants or []:
                rx = re.compile(rf"\b{re.escape(v)}\b", re.I)
                text, k = rx.subn(lambda m, r=term: keep_case(m.group(0), r), text)
                if k:
                    fixed[f"{v}->{term}"] += k
        if fixed:
            notes.append("spelling/terms: " + ", ".join(f"{k} ({v}x)" for k, v in fixed.items()))
    return text, notes


def restore_list_format(original: str, result: str) -> tuple[str, bool]:
    """Put the original list markers and **bold labels** back on a humanized list (same number of items)."""
    orig = [ln for ln in original.splitlines() if LIST_ITEM_RE.match(ln)]
    out_items = [ln for ln in result.splitlines() if LIST_ITEM_RE.match(ln)]
    if not orig or len(orig) != len(out_items):
        return result, False
    lines, changed = [], False
    for o, r in zip(orig, out_items):
        marker = LIST_ITEM_RE.match(o).group(0)
        body = LIST_ITEM_RE.sub("", r, count=1).strip()
        o_body = LIST_ITEM_RE.sub("", o, count=1)
        if BOLD_LABEL_RE.match(o_body) and not body.startswith("**"):
            m = re.match(r"^([^:.;]{1,60}?):\s+(.*)$", body)
            if m and len(m.group(1).split()) <= 8:
                body = f"**{m.group(1)}:** {m.group(2)}"
        line = marker + body
        changed |= line != r
        lines.append(line)
    return "\n".join(lines), changed


# ---------------------------------------------------------------- checks

def abbreviation_definitions(text: str) -> list[str]:
    """ABBRs defined as 'full form (ABBR)' in the text."""
    return sorted(set(re.findall(r"[A-Za-z][\w\-]*(?:\s+[\w\-]+){0,6}\s+\(([A-Z][A-Za-z]*[A-Z]s?)\)", text)))


def definition_errors(src: str, out: str) -> list[str]:
    errs = []
    for ab in abbreviation_definitions(src):
        if not re.search(rf"\({re.escape(ab)}\)|\({re.escape(ab.rstrip('s'))}s?\)", out):
            errs.append(f"definition of {ab} dropped: keep the full form followed by '({ab})' where it is "
                        "introduced")
    return errs


def stem(w: str) -> str:
    return w.lower()[:5]


def key_terms(text: str) -> set[str]:
    t = re.sub(r"\[[^\]]*\]|@[\w:.\-]+", " ", text)
    return {stem(w) for w in re.findall(r"[A-Za-z][A-Za-z\-]{5,}", t) if w.lower() not in STOP}


def names(text: str) -> set[str]:
    """Proper names and acronyms (not at the start of a sentence)."""
    t = re.sub(r"\[[^\]]*\]|@[\w:.\-]+", " ", text)
    found = set(re.findall(r"\b[A-Z]{2,}s?\b", t))
    found |= {m.group(1) for m in re.finditer(r"(?<=[a-z,;:] )([A-Z][a-z]+(?: [A-Z][a-z]+)+)", t)}
    return {f.rstrip("s") if f.isupper() or f[:-1].isupper() else f for f in found}


def strength_near_citations(text: str) -> dict[str, str]:
    out = {}
    for m in re.finditer(r"(?<![\w\[])@([A-Za-z0-9_][\w:.\-]*)", text):
        if m.group(1).startswith(("fig:", "tbl:", "sec:", "app:", "eq:")):
            continue
        tail = " ".join(text[m.end():m.end() + 80].split()[:6]).lower()
        for cls, rx in STRENGTH.items():
            if re.search(rf"\b(?:{rx})\b", tail):
                out[m.group(1)] = cls
                break
    return out


def meaning_flags(src_paras: list[str], out_paras: list[str] | None, src: str, out: str) -> list[str]:
    """Things a reviewer must read: possible reversed facts, stronger or weaker claims, lost names."""
    flags = []
    pairs = list(zip(src_paras, out_paras)) if out_paras and len(out_paras) == len(src_paras) else [(src, out)]
    for k, (a, b) in enumerate(pairs, 1):
        where = f"paragraph {k}" if len(pairs) > 1 else "chunk"
        ka, kb = key_terms(a), key_terms(b)
        kept = len(ka & kb) / len(ka) if len(ka) >= 8 else 1.0
        na, nb = len(NEGATION_RE.findall(a)), len(NEGATION_RE.findall(b))
        if nb < na or (nb > na and kept < 0.6):     # a lost 'not', or a new one in a heavily changed paragraph
            flags.append(f"{where}: negation count changed ({na} -> {nb}); check no statement was reversed")
        ha, hb = len(HEDGE_RE.findall(a)), len(HEDGE_RE.findall(b))
        if hb < ha:
            flags.append(f"{where}: {ha - hb} hedge word(s) (may, might, could, likely) dropped; check the claim "
                         "is not now stated more strongly than the source allows")
        if kept < 0.45:
            flags.append(f"{where}: only {int(kept * 100)}% of its key terms survive; read it against the "
                         "input for lost or changed meaning")
    sa, sb = strength_near_citations(src), strength_near_citations(out)
    order = ["weak", "medium", "strong"]
    for key, cls in sa.items():                     # overstating a source is the risk; a weaker verb is safe
        if key in sb and order.index(sb[key]) > order.index(cls):
            flags.append(f"claim attributed to @{key} is now stronger ({cls} -> {sb[key]} reporting verb); keep "
                         "what the source actually says")
    selfa = Counter(w.lower() for w in SELF_RE.findall(src))
    selfb = Counter(w.lower() for w in SELF_RE.findall(out))
    for w in selfb:
        if w not in selfa and w in ("paper", "report", "thesis"):
            flags.append(f"the text now calls itself '{w}' (input: {', '.join(selfa) or 'none'}); check it still "
                         "refers to this chapter or study")
    lost_names = sorted(names(src) - names(out))
    if lost_names:
        flags.append(f"name(s) or acronym(s) dropped: {', '.join(lost_names[:6])}")
    la, lb = src.lower(), out.lower()
    lost_q = [q for q in QUALIFIERS if re.search(rf"\b{q}\b", la) and not re.search(rf"\b{q}\b", lb)]
    if lost_q:
        flags.append(f"qualifier(s) dropped: {', '.join(lost_q)}; check the scope of the claims did not change")
    return flags


def side_effect_warnings(src: str, out: str) -> list[str]:
    w = []
    rx = re.compile(r"[\"“][^\"”]{3,}[\"”]\s*\[@[\w:.\-]+\]")
    new = set(rx.findall(out)) - set(rx.findall(src))
    if new:
        w.append("side effect: a direct quote now sits next to a citation without a page number, so check.py will "
                 "ask for one ([@key, p. N]); add the page if you have it")
    return w


def _tokens(text: str) -> list[str]:
    return [w for w in re.sub(r"[^\w@'\-]+", " ", text.lower()).split() if w]


def pasted_original(src: str, raw: str, out: str, n: int = 8) -> list[str]:
    """Runs of n+ words of the ORIGINAL text that Grubby had replaced but a repair put back.

    Direct quotes and citation keys are exact by design and are not counted.
    """
    def strip(t: str) -> str:
        t = re.sub(r"[\"“][^\"”]*[\"”]", " ", t)          # direct quotes
        return re.sub(r"\[[^\]]*@[^\]]*\]", " ", t)                       # [@key, p. 4]

    def grams(w: list[str]) -> dict[tuple, int]:
        return {tuple(w[i:i + n]): i for i in range(len(w) - n + 1)}

    w_raw, w_out = _tokens(strip(raw)), _tokens(strip(out))
    inserted = set()                                   # positions in the result written by the repair
    for op, i1, i2, j1, j2 in difflib.SequenceMatcher(None, w_raw, w_out, autojunk=False).get_opcodes():
        if op in ("replace", "insert"):
            inserted.update(range(j1, j2))
    g_src, g_raw, g_out = grams(_tokens(strip(src))), grams(w_raw), grams(w_out)
    # an original run that is new in the result AND mostly typed in by the repair (a restored word or two next
    # to Grubby's own words is an exact fix, not a pasted sentence)
    back = [g for g, i in g_out.items() if g in g_src and g not in g_raw
            and sum(1 for k in range(i, i + n) if k in inserted) > n // 2]
    found, seen = [], set()
    for g in sorted(back, key=lambda g: g_out[g]):
        if any(w in seen for w in range(g_out[g], g_out[g] + n)):
            continue                                                     # part of a run already reported
        seen.update(range(g_out[g], g_out[g] + n))
        found.append(" ".join(g))
    return found


def repair_size(raw: str, out: str) -> tuple[float, int]:
    """(share of Grubby's words changed by hand, longest single changed run in words)."""
    a, b = raw.split(), out.split()
    if not a:
        return 0.0, 0
    changed = longest = 0
    for op, i1, i2, j1, j2 in difflib.SequenceMatcher(None, a, b, autojunk=False).get_opcodes():
        if op != "equal":
            n = max(i2 - i1, j2 - j1)
            changed += n
            longest = max(longest, n)
    return changed / len(a), longest
