"""The humanizer stage: chunking, validation of Grubby's results, and applying them without touching
anything that must stay exact (headings, figures, tables, citations, numbers, quotes, requirement markers)."""
from __future__ import annotations

import json
import re

from conftest import run_script, write_chapter

SENT = ("Edge devices run models close to the data, which cuts delay but widens the attack surface for every "
        "deployment that the team has to look after over time. ")

BODY = f"""## Background {{#sec:background}}

{SENT * 3}Smith reports that "local inference reduces exposure of raw data" in most settings [@smith2021edge, p. 4]. <!-- req: R1 -->

{SENT}Only 12 of the 40 sites patched within 30 days.

![Architecture of the edge deployment and its trust boundaries.](diagrams/arch.png){{#fig:arch width=80%}}

@fig:arch shows the three trust boundaries. {SENT * 2}

| Site | Patched |
|---|---|
| A | 12 |

: Patch status per site. {{#tbl:patch}}

### Threats

{SENT * 14}

- Model theft through repeated queries against the public endpoint of the service.
- Data poisoning by a compromised sensor that keeps sending slightly shifted readings.
- Firmware tampering during transport when devices are shipped to the remote sites.

## References

Smith, A. (2021) Edge intelligence security survey.
"""


def fake_humanize(text: str) -> str:
    """Stand-in for Grubby: rewords prose but keeps tokens, numbers and quotes."""
    return text.replace("Edge devices run models close to the data", "Models on edge devices sit near the data")


def plan(projects_dir, *args):
    return run_script("humanize.py", "plan", "2", *args, projects_dir=projects_dir)


def load_plan(proj):
    return json.loads((proj.chapters / "chapter_two" / "humanize" / "plan.json").read_text(encoding="utf-8"))


def test_plan_chunks_prose_only_within_limits(proj, projects_dir):
    write_chapter(proj, 2, BODY)
    r = plan(projects_dir)
    assert r.returncode == 0, r.stdout + r.stderr
    p = load_plan(proj)
    sent = "\n".join(c["text"] for c in p["chunks"])
    for c in p["chunks"]:
        assert 50 <= c["words"] <= 300
    assert "## " not in sent and "| Site" not in sent and "![" not in sent and "Patch status" not in sent
    assert "Smith, A. (2021)" not in sent                       # references are never sent
    assert "<!-- req" not in sent                               # markers are lifted out
    assert "Model theft" in sent                                # a real list is humanized
    long_unit = [u for u in p["units"] if u["words"] > 300]
    assert long_unit and any(c["pieces"][0]["parts"] > 1 for c in p["chunks"])


def complete_all(proj, projects_dir, transform=fake_humanize):
    for c in load_plan(proj)["chunks"]:
        f = proj.root / "out.txt"
        f.write_text(transform(c["text"]), encoding="utf-8")
        run_script("humanize.py", "put", c["id"], "--file", str(f), projects_dir=projects_dir)


def test_validation_catches_lost_citation_number_and_quote(proj, projects_dir):
    write_chapter(proj, 2, BODY)
    plan(projects_dir)
    c = next(c for c in load_plan(proj)["chunks"] if "smith2021edge" in c["text"])
    bad = (c["text"].replace("[@smith2021edge, p. 4]", "").replace("local inference reduces", "on-device AI cuts")
           .replace("12 of the 40", "twelve of the 40"))
    f = proj.root / "bad.txt"
    f.write_text(bad, encoding="utf-8")
    r = run_script("humanize.py", "put", c["id"], "--file", str(f), projects_dir=projects_dir)
    assert r.returncode == 2
    assert "smith2021edge is missing" in r.stdout and "direct quote changed" in r.stdout
    assert "number 12 is missing" in r.stdout
    assert run_script("humanize.py", "apply", "2", projects_dir=projects_dir).returncode == 2


def test_paragraph_merge_needs_flag(proj, projects_dir):
    write_chapter(proj, 2, BODY)
    plan(projects_dir)
    c = next(c for c in load_plan(proj)["chunks"] if len(c["pieces"]) > 1
             and all(load_plan(proj)["units"][p["unit"]]["kind"] == "paragraph" for p in c["pieces"]))
    f = proj.root / "m.txt"
    f.write_text(" ".join(c["text"].split()), encoding="utf-8")
    r = run_script("humanize.py", "put", c["id"], "--file", str(f), projects_dir=projects_dir)
    assert r.returncode == 2 and "paragraph count changed" in r.stdout
    r = run_script("humanize.py", "put", c["id"], "--merge", "--file", str(f), projects_dir=projects_dir)
    assert r.returncode == 0, r.stdout


def test_apply_changes_prose_and_keeps_everything_else(proj, projects_dir):
    f = write_chapter(proj, 2, BODY)
    before = f.read_text(encoding="utf-8")
    plan(projects_dir)
    complete_all(proj, projects_dir)
    r = run_script("humanize.py", "apply", "2", projects_dir=projects_dir)
    assert r.returncode == 0, r.stdout + r.stderr
    after = f.read_text(encoding="utf-8")
    assert "Models on edge devices sit near the data" in after
    assert "Edge devices run models close to the data" not in after
    for keep in ("## Background {#sec:background}", "{#fig:arch width=80%}", "| A | 12 |", ": Patch status per site.",
                 "### Threats", "## References", "Smith, A. (2021) Edge intelligence security survey.",
                 "<!-- req: R1 -->", "[@smith2021edge, p. 4]", '"local inference reduces exposure of raw data"',
                 "- Model theft", "chapter: 2"):
        assert keep in after, keep
    assert len(re.findall(r"^- ", after, re.M)) == len(re.findall(r"^- ", before, re.M))
    prov = json.loads((proj.chapters / "chapter_two" / "provenance.json").read_text(encoding="utf-8"))
    assert prov["events"][-1]["type"] == "humanizer" and prov["events"][-1]["mode"] == "academic"
    st = run_script("humanize.py", "status", "2", projects_dir=projects_dir, check=True).stdout
    assert "100%" in st
    # nothing left to do in --changed mode; a new paragraph is picked up on its own
    assert "nothing to humanize" in plan(projects_dir, "--changed").stdout
    f.write_text(after.replace("### Threats", "### Threats\n\n" + SENT * 2), encoding="utf-8")
    r = plan(projects_dir, "--changed")
    p = load_plan(proj)
    new = [u for u in p["units"] if not u["padding"]]
    assert r.returncode == 0 and len(new) == 1 and new[0]["words"] < 100     # the small edit itself ...
    assert all(c["words"] >= 50 for c in p["chunks"])                       # ... still goes out, with context
    assert "context" in r.stdout


def test_every_word_is_covered_whatever_the_paragraph_sizes(proj, projects_dir):
    """Tiny, huge and odd-sized paragraphs: every eligible word lands in exactly one chunk of 50-300 words."""
    tiny = "Short line here."
    huge = SENT * 25
    body = "\n\n".join(["## A", tiny, huge, tiny, "## B", tiny, "## C", SENT * 2, tiny, huge + tiny])
    write_chapter(proj, 2, body)
    assert plan(projects_dir).returncode == 0
    p = load_plan(proj)
    assert all(50 <= c["words"] <= 300 for c in p["chunks"]), [c["words"] for c in p["chunks"]]
    assert sum(c["words"] for c in p["chunks"]) == sum(u["words"] for u in p["units"])
    assert all(c["status"] == "pending" for c in p["chunks"])


def test_tiny_target_borrows_context(proj, projects_dir):
    write_chapter(proj, 1, SENT * 6)
    write_chapter(proj, 2, "## Only\n\nA very short chapter body.")
    run_script("humanize.py", "plan", "2", projects_dir=projects_dir, check=True)
    p = load_plan(proj)
    assert p["chunks"] and all(c["words"] >= 50 for c in p["chunks"])
    assert any(u["file"].endswith("chapter_one/chapter.md") and u.get("context") for u in p["units"])
    ch1 = proj.chapters / "chapter_one" / "chapter.md"
    before1 = ch1.read_text(encoding="utf-8")
    complete_all(proj, projects_dir)
    run_script("humanize.py", "apply", "2", projects_dir=projects_dir, check=True)
    assert ch1.read_text(encoding="utf-8") == before1          # borrowed context is never written back


def test_apply_refuses_when_chapter_changed(proj, projects_dir):
    f = write_chapter(proj, 2, BODY)
    plan(projects_dir)
    complete_all(proj, projects_dir)
    f.write_text(f.read_text(encoding="utf-8").replace("Only 12 of the 40", "Only 13 of the 40"), encoding="utf-8")
    r = run_script("humanize.py", "apply", "2", projects_dir=projects_dir)
    assert r.returncode == 2 and "changed since the plan" in r.stdout
    assert "Only 13 of the 40" in f.read_text(encoding="utf-8")


def test_skip_keeps_original(proj, projects_dir):
    f = write_chapter(proj, 2, BODY)
    plan(projects_dir)
    for c in load_plan(proj)["chunks"]:
        run_script("humanize.py", "skip", c["id"], "test", projects_dir=projects_dir, check=True)
    r = run_script("humanize.py", "apply", "2", projects_dir=projects_dir)
    assert r.returncode == 2 and "un-humanized" in r.stdout              # skipping is never silent
    run_script("humanize.py", "apply", "2", "--allow-skipped", projects_dir=projects_dir, check=True)
    assert "Edge devices run models close to the data" in f.read_text(encoding="utf-8")


def test_ai_policy_score_tracking_and_statement(proj, projects_dir):
    write_chapter(proj, 2, BODY)
    st = run_script("humanize.py", "status", "2", projects_dir=projects_dir, check=True).stdout
    assert "below 10%" in st                                    # default policy: AI allowed, score below 10%
    r = run_script("humanize.py", "score", "2", "23", "--section", "Background", projects_dir=projects_dir)
    assert r.returncode == 2 and "ABOVE" in r.stdout
    assert "HIGH" in run_script("humanize.py", "status", "2", projects_dir=projects_dir, check=True).stdout
    run_script("humanize.py", "score", "all", "7", projects_dir=projects_dir, check=True)
    run_script("provenance.py", "statement", projects_dir=projects_dir, check=True)
    text = (proj.dissertation / "front_matter" / "05-ai-use.md").read_text(encoding="utf-8")
    assert "below 10%" in text and "humanizer tools may be used" in text and "7%" in text
    assert "reviewed: false" in text
    run_script("provenance.py", "log", projects_dir=projects_dir, check=True)
    log = (proj.dissertation / "provenance.md").read_text(encoding="utf-8")
    assert "AI-detection scores" in log and "ABOVE limit" in log and "below limit" in log


def test_list_numbering_is_not_data(proj, projects_dir):
    import humanize
    assert humanize.numbers("1. **A** has 12 sites\n2. **B**") == humanize.numbers("- A has 12 sites\n- B")


def test_small_fix_after_humanizing_keeps_coverage(proj, projects_dir):
    f = write_chapter(proj, 2, BODY)
    plan(projects_dir)
    complete_all(proj, projects_dir)
    run_script("humanize.py", "apply", "2", projects_dir=projects_dir, check=True)
    text = f.read_text(encoding="utf-8").replace("Models on edge devices sit near", "Models on edge-devices sit near", 1)
    f.write_text(text, encoding="utf-8")                        # a one-word fix after humanizing
    assert "100%" in run_script("humanize.py", "status", "2", projects_dir=projects_dir, check=True).stdout
    assert "nothing to humanize" in plan(projects_dir, "--changed").stdout


def test_partial_run_is_recorded(proj, projects_dir):
    write_chapter(proj, 2, BODY)
    plan(projects_dir)
    first = load_plan(proj)["chunks"][0]
    f = proj.root / "o.txt"
    f.write_text(fake_humanize(first["text"]), encoding="utf-8")
    run_script("humanize.py", "put", first["id"], "--file", str(f), projects_dir=projects_dir, check=True)
    run_script("humanize.py", "apply", "2", "--partial", projects_dir=projects_dir, check=True)
    log = json.loads((proj.dissertation / "humanizer_log.json").read_text(encoding="utf-8"))
    assert log["runs"][-1]["partial"] is True


# ---------------------------------------------------------------- checks on real Grubby output (chapter 1 run)

# Real Grubby output from a dissertation run. It is private writing, so it stays local (.gitignore) and these
# tests skip where it is absent (e.g. on CI).
FIX = __import__("pathlib").Path(__file__).parent / "fixtures" / "grubby_c1"
STYLE = {"spelling": "british", "terminology": {"medium-risk": ["medium risk"], "low-risk": ["low risk"]}}


def real(i):
    import pytest
    if not (FIX / f"c1-{i}.raw.txt").exists():
        pytest.skip("local Grubby fixtures (private dissertation text) not present")
    return ((FIX / f"c1-{i}.in.txt").read_text(encoding="utf-8").strip(),
            (FIX / f"c1-{i}.raw.txt").read_text(encoding="utf-8").strip())


def test_real_output_autofixes():
    import humanize_checks as hc
    _, raw = real("003")
    out, notes = hc.autofix(raw, STYLE)
    assert "(@silic2025shadow)" not in out and "[@silic2025shadow]" in out
    _, raw = real("004")
    assert "utilise" in hc.autofix(raw, STYLE)[0]
    _, raw = real("007")
    out = hc.autofix(raw, STYLE)[0]
    assert "medium-risk" in out and "low-risk" in out


def test_real_output_definition_and_meaning_flags():
    import humanize_checks as hc
    src, raw = real("003")
    assert any("DLP" in e for e in hc.definition_errors(src, raw))
    src, raw = real("001")
    flags = " ".join(hc.meaning_flags([src], None, src, raw))
    assert "'paper'" in flags and "@sollner2025chatgpt is now stronger" in flags
    src, raw = real("004")
    flags = " ".join(hc.meaning_flags([src], None, src, raw))
    assert "@domnik2024data is now stronger" in flags and "each" in flags
    src, raw = real("007")
    assert "country" in " ".join(hc.meaning_flags([src], None, src, raw))


def test_list_format_restored():
    import humanize_checks as hc
    orig = "1. **Customers**, whose data leaves.\n2. **Staff**, who guess."
    out, changed = hc.restore_list_format(orig, "- Customers: their data departs\n- Staff: they guess")
    assert changed and out == "1. **Customers:** their data departs\n2. **Staff:** they guess"


# ---------------------------------------------------------------- workflow: safeguard, paragraph re-send, budget, review

def put_text(proj, projects_dir, cid, text, *extra):
    f = proj.root / "r.txt"
    f.write_text(text, encoding="utf-8")
    return run_script("humanize.py", "put", cid, "--file", str(f), *extra, projects_dir=projects_dir)


def test_hand_rewording_is_refused(proj, projects_dir):
    write_chapter(proj, 2, BODY)
    plan(projects_dir)
    c = load_plan(proj)["chunks"][0]
    assert put_text(proj, projects_dir, c["id"], fake_humanize(c["text"])).returncode == 0
    out = proj.chapters / "chapter_two" / "humanize" / "chunks" / f"{c['id']}.out.txt"
    w = out.read_text(encoding="utf-8").split()
    w[5:25] = ["reworded"] * 20                                  # a 20-word rewrite by hand
    out.write_text(" ".join(w), encoding="utf-8")
    r = run_script("humanize.py", "recheck", c["id"], projects_dir=projects_dir)
    assert r.returncode == 2 and "re-send the paragraph" in r.stdout


def test_resend_one_paragraph(proj, projects_dir):
    write_chapter(proj, 2, BODY)
    plan(projects_dir)
    c = next(c for c in load_plan(proj)["chunks"] if len(c["pieces"]) >= 2)
    put_text(proj, projects_dir, c["id"], fake_humanize(c["text"]))
    r = run_script("humanize.py", "next", c["id"], "--para", "1", projects_dir=projects_dir, check=True)
    para = r.stdout.split("-----BEGIN CHUNK-----")[1].split("-----END CHUNK-----")[0].strip()
    new = para.replace("Smith reports", "Smith states")
    r = put_text(proj, projects_dir, c["id"], new, "--para", "1")
    assert "paragraph 1" in r.stdout and "replaced" in r.stdout
    out = (proj.chapters / "chapter_two" / "humanize" / "chunks" / f"{c['id']}.out.txt").read_text(encoding="utf-8")
    assert out.count("\n\n") == len(c["pieces"]) - 1             # still lines up with the input paragraphs


def test_budget_defers_chunks(proj, projects_dir):
    write_chapter(proj, 2, BODY)
    r = plan(projects_dir, "--budget", "300")
    p = load_plan(proj)
    sent = [c for c in p["chunks"] if c["status"] == "pending"]
    assert sum(c["words"] for c in sent) <= 300 and any(c["status"] == "deferred" for c in p["chunks"])
    assert "deferred" in r.stdout
    for c in sent:
        put_text(proj, projects_dir, c["id"], fake_humanize(c["text"]))
    r = run_script("humanize.py", "apply", "2", projects_dir=projects_dir, check=True)
    assert "partial apply" in r.stdout


def test_review_then_accept(proj, projects_dir):
    write_chapter(proj, 2, BODY)
    plan(projects_dir)
    c = load_plan(proj)["chunks"][0]
    r = put_text(proj, projects_dir, c["id"], fake_humanize(c["text"]).replace("Edge devices", "This paper's devices", 1)
                 .replace("Models on edge devices", "This paper's models on edge devices", 1))
    assert r.returncode == 2 and "NEEDS REVIEW" in r.stdout and "'paper'" in r.stdout
    assert run_script("humanize.py", "apply", "2", projects_dir=projects_dir).returncode == 2
    run_script("humanize.py", "accept", c["id"], "read it, fine", projects_dir=projects_dir, check=True)
    assert next(x for x in load_plan(proj)["chunks"] if x["id"] == c["id"])["status"] == "done"


# ---------------------------------------------------------------- safeguards: Grubby writes, repairs stay exact

def test_safeguards_refuse_my_own_chapter1_rewrite():
    """In the Chapter 1 run I rewrote chunk 4's last sentence by hand. The safeguards must now refuse that."""
    import humanize_checks as hc
    src, raw = real("004")
    repaired = (FIX / "c1-004.repaired.txt").read_text(encoding="utf-8").strip()
    share, longest = hc.repair_size(hc.autofix(raw, STYLE)[0], repaired)
    assert share > 0.10                                          # 12% of Grubby's words: over the 10% limit


def test_small_exact_fixes_pass():
    import humanize_checks as hc
    src, raw = real("007")
    raw = hc.autofix(raw, STYLE)[0]
    fixed = raw.replace("their data departs", "their data leaves the country").replace("malicious", "dangerous")
    share, longest = hc.repair_size(raw, fixed)
    assert share <= 0.10 and longest <= 8 and not hc.pasted_original(src, raw, fixed)


def test_pasting_back_an_original_sentence_is_refused(proj, projects_dir):
    write_chapter(proj, 2, BODY)
    plan(projects_dir)
    c = load_plan(proj)["chunks"][0]
    original = c["text"].split("\n\n")[0]
    grubby = " ".join(f"w{i}" for i in range(len(c["text"].split())))  # stand-in: Grubby replaced every word
    # keep tokens the validator needs, so only the safeguard can object
    keep = " ".join(re.findall(r"\[@[^\]]+\]|@[\w:.\-]+|\d+|\"[^\"]+\"", c["text"]))
    paras = c["text"].count("\n\n") + 1
    result = "\n\n".join([grubby + " " + keep] + ["filler words here"] * (paras - 1))
    assert put_text(proj, projects_dir, c["id"], result).returncode == 2   # validation may fail; that is fine
    out = proj.chapters / "chapter_two" / "humanize" / "chunks" / f"{c['id']}.out.txt"
    sent = original.split(". ")[0]                                       # an original sentence, pasted back
    out.write_text(out.read_text(encoding="utf-8").replace("w1 w2", sent, 1), encoding="utf-8")
    r = run_script("humanize.py", "recheck", c["id"], projects_dir=projects_dir)
    assert r.returncode == 2 and ("original wording pasted back" in r.stdout or "re-send the paragraph" in r.stdout)


def test_pasted_original_detector():
    import humanize_checks as hc
    src = "The framework does not ban AI and it allows low risk use while blocking clearly dangerous disclosures."
    raw = "An approach is presented that permits low risk AI and only prohibits obviously malicious disclosures."
    out = raw + " The framework does not ban AI and it allows low risk use."
    assert hc.pasted_original(src, raw, out)
    quote_src = 'They call it "a governance drift zone in which policies exist on paper only" [@silic2025shadow].'
    assert not hc.pasted_original(quote_src, "Policies drift.", 'Policies drift, "a governance drift zone in which '
                                  'policies exist on paper only" [@silic2025shadow].')   # exact quotes are allowed
