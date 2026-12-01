---
name: dissertation
description: Dissertation pipeline. Writes a new chapter end to end (plan, research, verify sources, write, diagrams, quality check, humanize with Grubby.ai Academic/Turnitin mode, build Word document), edits an existing chapter from supervisor or user feedback given in chat, pasted, or as a file, humanizes existing chapters on request, combines chapters into one fully humanized Word document, and manages several dissertation projects. Use whenever the user asks to write, revise, fix, improve, extend, humanize or build any dissertation chapter, lower the AI-detection score, switch or create a dissertation project, or add department guidelines/templates, including plain-language requests like "my supervisor says...".
argument-hint: (optional) new <n> | edit <n> <feedback> | humanize <n|A|front|all> | combine | status | project <name>
---

# Dissertation pipeline

Arguments: `$ARGUMENTS`

Read `CLAUDE.md` (rules) first.

**University AI policy (in force for every mode):** using AI is allowed; the AI-detection score (Turnitin)
must stay **below 10%** for every chapter and the final document; humanizers and other techniques are
allowed to get there. This workflow uses the **Grubby.ai AI Humanizer, Academic (Turnitin) mode**: every
chapter is humanized as its last wording step, and the final dissertation is built only when all of its
prose is humanized. The limit is `ai_policy.max_ai_score` in the project's `project.yaml`.

`PY` means the project venv's Python: `.venv/Scripts/python.exe` on Windows, `.venv/bin/python`
elsewhere (Bash tool, from the workflow root). Every script works on the **active project**; add
`--project <name>` to target another one.

**Project discipline (several dissertations share this folder):**
- Once the project for this conversation is known, pass `--project <name>` on **every** command. The
  active project (`projects/.active`) is shared by all sessions on this computer, so another session
  switching it must never redirect your work.
- Every command prints `== Project: <name> - <title> [how it was chosen] ==` first. Check it matches
  the project you mean before acting on the output; stop if it does not.
- Start every reply about the work with the project name (e.g. "**[thesis-a]** Chapter 2 built ...").
- Never copy chapters, notes, sources, guidelines or style settings from one project into another
  unless the user asks (`project.py new --from` copies department material deliberately).

## Menu (when there are no arguments, or the request is vague)

The user should never need to remember commands. If `$ARGUMENTS` is empty, or the user says
something like "start", "menu", "hi" or "what can you do", silently run `PY scripts/project.py list`,
`PY scripts/status.py` and `PY scripts/doctor.py`, then ask with the **AskUserQuestion** tool. Don't
print the menu as plain text.

**Question 0, which project** (header: `Project`), asked first whenever at least one project exists:
| Option | Description |
|---|---|
| Continue <active project> | `<title>` - <chapters written>/<planned>, last change <date> (from project.py list) |
| Another project | Pick from the list (ask again with up to 4 project names; "Other" to type one) |
| Start a new project | A new dissertation, set up from your cover, guidelines and earlier work |
| Add documents to <active project> | A new cover, guidelines, earlier chapters or supervisor feedback |

If **no project exists** (or doctor reports the old single-project layout: offer
`project.py migrate <name>` first), go straight to **Setting up a project** below.

### Setting up a project (new project, or "Add documents")
Ask in one message, plainly, for what the user has. Every item is optional and file names don't
matter: they can paste paths, drag files into the terminal, or name a folder.
1. a short project name and the dissertation title (new project only);
2. the **cover page** (Word, PDF or image) - it becomes a template that fills itself in;
3. the **department guidelines / chapter templates** (files or a folder);
4. **earlier work**: proposal, finished chapters, a full draft (files or a folder);
5. **supervisor feedback**, if any.
Then run one command (quote paths with spaces):
`PY scripts/project.py new <name> --title "<title>" --cover "<file>" --guidelines "<file|folder>" ... --past-work "<file|folder>" ... --feedback "<file>"`
(for an existing project: `PY scripts/project.py add --project <name> --cover ... --guidelines ...`).
It copies everything into `docs/` (originals kept as given), turns the cover into
`config/cover_template.docx`, scans and maps the guidelines, imports finished chapters found in the
earlier work (never overwriting a chapter already in the workflow) and commits. Then:
- show the user the cover fields it found and the details it filled into `config/project.yaml`;
  ask them to confirm or correct anything missing (student ID, supervisor, programme...) and edit
  `config/project.yaml`. If it noted a value that differs from the cover, ask which is right;
- if guidelines were added, continue with "Guidelines (templates)" in *Before any mode* (decide
  REVIEW mappings, record and approve the requirements);
- if chapters were imported, read each `import_report.md` and offer to fix what it lists;
- ask for the writing style (step 3 of *Before any mode*) if the project has none;
- finish with `PY scripts/project.py info --project <name>` and go on to Question 1.

**Question 1: "What would you like to do in <project>?"** (header: `Task`)
| Option | Description |
|---|---|
| Write a new chapter | Research, write, add diagrams, check, humanize and build a chapter from scratch |
| Revise a chapter | Apply changes from your supervisor or from you |
| Humanize a chapter | Rewrite a chapter that is already there with Grubby.ai (Academic / Turnitin mode) to lower its AI score |
| Build or check status | Build the full dissertation, or see progress and setup |

**"Build or check status" asks once more** (header: `Next`): `Build full dissertation` (COMBINE) /
`Status and setup` (the status summary below).

**Question 2, straight after Question 1 (Write, Revise or Humanize): "Which chapter?"** (header: `Chapter`)
- Build the options from the project's `config/project.yaml` as `"<n>. <title>"`.
  - For *Write*, list chapters that don't have a `chapter.md` yet; for *Revise*, those that do.
  - For *Humanize*, run `humanize.py status` first. List the chapters that are least humanized, with the
    share in the description (e.g. "2. Literature Review: 0% humanized, 4,186 words"). Always offer
    `Whole dissertation` (all chapters, appendices and front matter) as the first option. Appendices (`A`)
    and the front matter (`front`) can be typed via "Other".
  - Show at most 4. The user can pick "Other" and type a number.

**Question 3, Humanize only: "What should be humanized?"** (header: `Scope`)
| Option | Description |
|---|---|
| Everything not humanized yet (Recommended) | New and edited text only; parts already humanized are left alone (`plan --changed`) |
| The whole chapter again | Every paragraph, including text humanized before |
| One section | Only the paragraphs under one heading (ask which; `plan --section "<heading text>"`) |
| Record a Turnitin result | Enter the AI score you got; if it is 10% or more, the highlighted sections are humanized again |

Then follow **HUMANIZE mode** below (or *Turnitin results* for the last option).

**Question 3, Revise only: "How will you give the changes?"** (header: `Feedback`)
| Option | Description |
|---|---|
| I'll type or paste it | Wait for the next message, then use it as the feedback |
| File in feedback/ | List the project's feedback/ files (newest first) and let the user pick |
| Comments in a Word file | A returned .docx with comments/tracked changes: `tools/pandoc <file> -t markdown --track-changes=all`; each comment is a concern |
| Fix the checker's warnings | Run `check.py <n>` and address every warning |

**Combine only: "Which output?"** (header: `Output`): `Word only` / `Word and PDF` / `PDF/A for submission`.

**Status, setup or switch project:** show `status.py` as a short table (add `--html` and give the
path if they want a page), every `--` line from `doctor.py` with its fix, `guidelines.py status`, and
`humanize.py status` (share of prose humanized per chapter and the latest Turnitin AI score against the
10% limit; add the Grubby balance from `check_quota` if the Grubby tools are connected).
For authorship, `provenance.py show <n>` gives each chapter's timeline of assistant runs and hand edits, and `ownership.py status <n>` shows which key paragraphs the author has rewritten.
Offer: switch project (`project.py use <name>`), create one, or `status.py --all-projects`.

If `$ARGUMENTS` was given, skip the menu:

| Input | Mode |
|---|---|
| `new <n>` | **NEW** |
| `edit <n> ...`, or any request to change, fix or add to a chapter | **EDIT** |
| `humanize <n|A|front|all>`, or "humanize chapter 3", "my AI score is too high" | **HUMANIZE** |
| `combine` | **COMBINE** |
| `status` | the status summary above |
| `project <name>` | switch to (or offer to create) that project |

If a tool the task needs is missing (doctor `--`), say so in one line and carry on if possible:
research works without an email; builds work without a cover, without Word (LibreOffice / none).

## Before any mode

1. `PY scripts/pipeline.py begin <n> <new|edit|humanize> "<request summarised>"`. It checks Zotero (for
   projects that use it; if it cannot start, stop and tell the user), snapshots the project's git
   history, and starts the run, or tells you a run is **IN PROGRESS**: then resume from the next
   unfinished stage (`state.py show <n>`). Don't restart.
2. **Guidelines (templates).** Run `PY scripts/guidelines.py status`.
   - New or changed files in `guidelines/` are scanned automatically. If any part is marked
     **REVIEW**, read it (`guidelines.py show <n>` / `list`) and decide the mapping yourself when the
     text makes it clear (`guidelines.py map <file> <part-id> <chapter|general|ignore>`); ask the
     user only when it is genuinely ambiguous. File names never matter.
   - If there is no `requirements/spec.yaml`, or it is stale, (re)build it: `guidelines.py spec-init`
     (once), then for each chapter read `guidelines.py show <n>` and record **only what the guideline
     says**: required sections (ids, titles, order, level), required figures/tables (`elements`, with
     a caption keyword in `match`), word range, minimum references, and other rules as
     `requirements`. Every item needs `source: {file, page, quote}` with a quote copied from the text.
     Run `guidelines.py validate` until VALID, show the user a short summary, and after they agree run
     `guidelines.py approve`.
3. **Writing style.** If the project has no `style.yaml`, ask the user (AskUserQuestion, header `Style`)
   which preset fits (`style.py presets`: formal-analytical, concise-technical, discursive,
   plain-academic) and British or American spelling, then `PY scripts/style.py init --preset <p>
   [--spelling ...]`. Settings the guidelines state (person, spelling) are applied automatically. Show
   the brief (`style.py show`) once; every chapter of this project then follows it, so the dissertation
   reads as one consistent voice. Never change another project's style.
   **The author's own voice.** Also ask whether they have earlier writing they did themselves, **without
   AI tools** (an essay, a report, coursework, a reflective log; 2,000+ words is best). If `docs/past_work/` has
   such files, name them. With the user's confirmation that it is their own work, run
   `PY scripts/style.py init --preset <p> --from-sample docs/past_work/<file> --own-work` (or
   `style.py voice <file> --own-work` for an existing profile). It measures their rhythm, connectives,
   openings, hedging and typical phrasing and tunes the profile to it, and the brief then tells the
   writer to match it. It only measures; nothing from the sample is copied. Never pass `--own-work`
   without asking, and never use AI-assisted text as a sample.
4. `PY scripts/context.py <n>`: the project details, the research problem/aim/objectives/questions,
   the chapter plan, the merged outline skeleton and the guideline text for this chapter, the other
   chapters' headings and labels, and the earlier work and feedback files. Read files in `docs/past_work/`
   it lists when relevant; use them for consistency, never copy from them.

Record each finished stage with `PY scripts/state.py done <n> <stage> "<short note>"`.

---

## NEW mode

### Stage 1a: the author's input (before planning)
`PY scripts/author_input.py init <n>`, then ask the user its questions (their view, what convinced
them, where they disagree, their context and examples). Short answers are fine; write them into
`author_input.md` exactly as given (fix only spelling). When an answer is very short (under about 8
words) or vague, ask **one** follow-up ("What made you distrust that study?", "Can you give an example
from your placement?") and record it with `author_input.py add <n> "<follow-up>" --answer "<reply>"`.
The user may instead paste notes or a transcript of a voice memo of themselves talking it through:
save it with `author_input.py add <n> "Notes in my own words" --file <file>` (or `--answer`). The chapter
is built on these answers: the argument, evaluations and examples come from the author, the sources
support them, and their own way of explaining things is kept where it fits the style. If the user
prefers to skip, note that in the file and continue (check.py will keep reminding).

### Stage 1: plan (the only stop for user approval)
Start from `PY scripts/guidelines.py outline <n>` (template + defaults + expansion). Write
`output/chapters/chapter_<word>/outline.md`:
- every `##` / `###` section with 1–2 lines on its purpose, tagged **template / default / expansion**,
  mapped to the guideline requirement and to the research objectives. Template sections keep their
  titles (unless `title_policy: adapt`) and order; a short template is expanded, never replaced;
- the planned figures (type and tool), tables and lists, including every required element;
- 4–8 search queries; the target length (from the outline skeleton).

Show the outline briefly and **ask for approval or changes**. After approval, run every other stage
without stopping.

### Stage 2: research
Follow `research-guide.md`. `PY scripts/research.py search "<query>" --chapter <n>` per query.
For each source you'll rely on, `research.py fulltext --chapter <n> --doi <doi>` and read the relevant
pages (or at least the abstract). Write `research/notes.md` (claims with pages, evidence,
limitations, section) as **short points in your own words, never sentences copied or lightly reworded
from the source** (check.py compares the notes with the sources). Exact wording you may want to quote
goes in quotation marks with its page. Roughly 1 source per 150–250 words for a literature chapter, fewer otherwise.

### Stage 3: verify
`PY scripts/refs.py add --doi <doi> ...` (`add-manual` only for standards/reports without a DOI).
Drop anything not `VERIFIED` (mismatch, failed, **retracted**); never edit metadata to make it fit.
Prefer sources from `min_year` on; justify older ones with `refs.py mark-foundational`. Then
`refs.py sync-zotero` (projects using Zotero; it refuses if the wrong collection is selected and
says what to do). Zotero items are pulled at build time; `refs.py verify --keys <key>` before citing.

### Stage 4: write
Write `chapter.md` following `writing-guide.md` and the style guide for the project's citation style
(`harvard-guide.md` covers the pandoc syntax for every style). Front matter:
```yaml
---
chapter: <n>
title: <Title from project.yaml>
type: <type>
status: draft
---
```
**Write from `research/notes.md` and `author_input.md`, never with a source open.** Follow the
project's style brief (`style.py show`). For each paragraph: make the author's point, support it with
evidence from one or more sources, evaluate (compare, judge methods and limits) and link it to this
study. Never list studies one per sentence or one per paragraph; group them by theme. Never keep a
source's sentence structure while swapping words: that is patchwriting and check.py blocks it.

Start directly with the first `##` section. Put `{#sec:<spec id>}` on every template heading and
`<!-- req: <ID> -->` where each free-text requirement is met. Mention each required element's
keyword in its caption. Write section by section and save as you go.

### Stage 5: diagrams
Create each planned figure following `diagram-standard.md`, then `PY scripts/diagrams.py <n>`.
**Look at every rendered PNG** (Read tool) and fix overlaps, clipping or unreadable labels.

### Stages 6–8: check, build, report
1. `PY scripts/check.py <n>`. Fix every ERROR (unverified/retracted/edited sources, missing template
   sections or elements, copied or closely paraphrased sentences, quotes not found in the source,
   broken labels). Fix the `depth:` warnings (descriptive paragraphs, lists of studies, low synthesis)
   and `style:` warnings. For a flagged paraphrase, rewrite the point from the notes in a new structure
   and add evaluation; never just swap more words. Run `PY scripts/similarity.py <n>` to see each
   flagged sentence next to its source. Fix
   warnings unless there's a clear reason not to. Then self-review: every claim supported by a source
   that says it; every requirement and objective covered; plain English; varied blocks.
2. **Naturalness revision pass.** Run `PY scripts/naturalness.py <n>`. It lists the `voice:` warnings
   and every sentence to revise. Revise section by section, following "Natural prose" in
   `writing-guide.md`:
   - cut throat-clearing first sentences and summing-up last sentences that only restate the point;
   - replace generic claims with the specific number, system, source or author example from the notes,
     data or `author_input.md`;
   - vary rhythm and sentence openings, and drop connectives the logic does not need;
   - rewrite the structural tells it lists (not only ... but also, trailing ", highlighting ...", lists
     of three, stacked hedges, inflated words);
   - bring in author answers flagged as not used.

   **Locked during this pass:** meaning, every claim's citation, quotations, numbers, `{#labels}`,
   `<!-- req -->` markers and template headings. Never swap synonyms by hand, and never add errors or odd
   word choices: this pass is about writing better. The rewording for AI detection is the humanizer's job
   (next step). Then run `check.py <n>` again; the integrity checks must still pass.
3. **Humanize (Grubby.ai, Academic / Turnitin).** Follow *Humanizer: the loop* below with
   `humanize.py plan <n>`, the whole chapter. It always comes **after** the naturalness pass and the last
   content change, so the text that is humanized is the final text. After it, never run the naturalness pass
   again on humanized text: that would undo the humanizer.
4. `PY scripts/pipeline.py finish <n> [--pdf]`: diagrams → check → verify → build → compliance →
   state → git snapshot. If it stops, fix what it reports and run it again. If Word holds the file
   open, ask the user to close it. `finish` stops if a humanizer plan is still open, or if a chapter
   humanized before has new text that is not (see *The humanizer gate*).
5. `finish` also writes `similarity_report.md` (estimated similarity against the known sources and
   your earlier work, a lower bound of what Turnitin may show) and `defence_brief.md` (key claims and
   evidence, figures to explain, weak spots, likely examiner questions). Add short model answers under
   the questions in the brief, based on the chapter and the author's input.
6. Tell the user briefly: project and output path; words/figures/tables/sources (check.py); humanized share
   and Grubby words used (`humanize.py status <n>`); guideline
   requirements met (`compliance.md`); estimated similarity; the defence brief; `TODO-DATA` items they
   must supply; anything unsure. Suggest they rehearse the defence brief in their own words.

### Stage 9: your turn (the author rewrites the key paragraphs)
Run `PY scripts/ownership.py pick <n>`. It chooses the 3–5 paragraphs that carry the argument (the gap,
the key evaluation, the position, the conclusions) and writes them to `your_turn.md` with space for the
author's version. Tell the user these are the paragraphs an examiner is most likely to ask about, and
that rewriting them in their own words makes the chapter genuinely theirs. It is optional but strongly
recommended. When they say they have done it, or paste their versions in chat (write those into
`your_turn.md` under "Your version" exactly as given, fixing only spelling):
1. `PY scripts/pipeline.py begin <n> edit "author's own rewrites of key paragraphs"`;
2. `PY scripts/ownership.py apply <n>` (it refuses versions that cite sources not in the library, and keeps
   the rest of the chapter untouched);
3. `check.py <n>`. Fix only real errors in their paragraphs (a missing citation, a broken label). **Never
   "polish" the author's rewritten paragraphs** with the naturalness pass: they are their voice;
4. humanize the new paragraphs like all other prose: `humanize.py plan <n> --changed` and *the loop*;
5. `pipeline.py finish <n>`.

Any hand edits the author makes to `chapter.md` between runs are recorded automatically as their edits at
the next `pipeline.py begin` (`provenance.py show <n>`). That only works if every assistant change goes
through begin/finish, so never edit a chapter outside a run.

---

## EDIT mode

The feedback may be typed, pasted, a file in the project's `feedback/`, or a path. Read files fully
(.docx via pandoc, .pdf with Read). For a document covering several chapters, take only this
chapter's comments and mention the others.

If `chapter.md` does not exist but the chapter is in `docs/past_work/`, import it first:
`PY scripts/import_docx.py "<file>" <n>`, then fix what `import_report.md` lists.

### Stage 1: plan
Break the feedback into numbered, specific concerns, each with the affected section(s) and fix.
Check each fix against the guideline requirements (`context.py <n> --brief`): never remove or rename
a template section to satisfy feedback without telling the user. Only ask if genuinely ambiguous.

### Stages 2–3: research and verify (only if a concern needs new evidence)

### Stage 4: write
Change only what the concerns require. Keep the rest word for word, and keep labels stable.

### Stages 5–8
Run `naturalness.py <n>` and apply the naturalness revision pass to the **changed sections only** (the rest stays word for word).
Then **humanize what changed**: `humanize.py plan <n> --changed` and *Humanizer: the loop*. Only new and edited
paragraphs are sent (padded with their neighbours when an edit is small), so the rest of the chapter keeps
its humanized text and no Grubby words are spent twice.

Add an entry to `revisions.md` (create it if missing):

```markdown
## Revision <k> - <date> (chapter_<word>_v<k>.docx)
Source: <supervisor feedback file / chat request>

| # | Concern raised | How it was addressed | Section(s) |
|---|---|---|---|
| 1 | ... | ... | 2.3, 2.4 |
```

Then `PY scripts/pipeline.py finish <n>`. In edit mode it also builds the "changes made" document
and a **tracked-changes** version against the previous build (`build.py redline <n>`).
Show the user the concern table and the output paths (new version, changes, tracked changes).

---

## COMBINE mode

1. `PY scripts/check.py all` (chapters and appendices). Report problems; fix them if the user agrees,
   or build a draft with `--force` if they want one.
2. If the project's `output/dissertation/front_matter/` is empty, offer to draft `01-declaration.md`,
   `02-abstract.md` (written last; follow the guideline's abstract rules if the spec has them,
   otherwise 250–350 words) and `03-acknowledgements.md` (and `04-abbreviations.md` if useful). Each
   has front matter `title: ABSTRACT` and so on.
3. **AI-use statement and process log.** Run `PY scripts/provenance.py log`, which writes
   `output/dissertation/provenance.md`: every drafting run, every hand edit, the author input, the
   key-paragraph rewrites, source verification and the git history. If
   `front_matter/05-ai-use.md` does not exist, run `PY scripts/provenance.py statement`. It drafts a
   declaration from those records and lists any AI rules found in the department's guidelines. Show the
   user the draft and tell them:
   - it opens with the university's AI policy (from `ai_policy` in `project.yaml`: AI allowed, score below
     10%, humanizers allowed) and declares the assistant's work, the Grubby humanizer use and the final AI
     score. Ask them to fill in `ai_policy.approved_on` (the date of the approval);
   - every sentence must be true, so they should never let it understate how the assistant was used;
   - the page stays out of the combined document until they set `reviewed: true` in its front matter.

   Never set `reviewed: true` yourself, and never soften the statement's description of the assistant's
   or the humanizer's role. The statement includes the Grubby.ai humanizer use (approved by the supervisor)
   automatically; the author adds who approved it and when. Suggest they keep `provenance.md` and the
   written approval in case their authorship is ever questioned.
4. **Fully humanized document.** Run `PY scripts/humanize.py status all`. The final dissertation goes out
   with **100%** of its prose humanized (chapters, appendices and front matter). The references are never
   humanized. If anything is below 100%, tell the user how many words are left. Check the Grubby balance
   (`check_quota`), then run `PY scripts/project.py commit "before: humanize all"`,
   `humanize.py plan all --changed`, *the loop*, and `humanize.py apply all`. Then run `check.py all` again.
   Build below 100% only if the user explicitly says so, and say plainly in the report which parts are not humanized.
5. `PY scripts/project.py commit "before: combine"`, then
   `PY scripts/build.py combine [--chapters 1 2 3] [--pdf | --pdfa]`.
6. `PY scripts/project.py commit "dissertation v<k>"` and report the path, the humanized share (100%) and the
   Grubby words used. Ask the user to run the built document through Turnitin and give you the AI score:
   record it with `humanize.py score all <percent>` and follow *Turnitin results* until it is below 10%. The
   dissertation is ready to submit only when the latest whole-document score is below the limit.

---

## HUMANIZE mode

Humanizes a chapter that already exists (menu "Humanize a chapter", or `humanize <n|A|front|all>`).

1. **Chapters** (`<n>`): `PY scripts/pipeline.py begin <n> humanize "humanize: <scope>"`. **Appendices or front
   matter**: `PY scripts/project.py commit "before: humanize <target>"`. **Whole dissertation** (`all`): one
   commit `"before: humanize all"`, then treat it as one batch.
2. Plan: `PY scripts/humanize.py plan <target> [--changed | --section "<heading>"]` (scope from Question 3).
   It prints the chunks and the **Grubby words needed**.
3. Then *Humanizer: the loop*.
4. Run `PY scripts/check.py <n>` (or `all`). Fix only **ERRORs** (a citation, label or quote problem), by
   restoring the exact original token. Ignore `voice:`/`style:` warnings on humanized text: rewriting it
   would undo the humanizer. If the humanizer switched spelling (e.g. American spellings in a British
   project), correct the spelling only.
5. Chapters: `PY scripts/pipeline.py finish <n>` (it builds the new version and records the run). Other
   targets: `PY scripts/project.py commit "humanized <target>"`.
6. Report: project, target, chunks and words sent, humanized share now (`humanize.py status`), the new
   build path, and the Grubby words left (`check_quota`). Ask the user to run the new version through
   Turnitin and give you the AI score (and the sections it highlights): then follow *Turnitin results*.

### Turnitin results (keeping the score below 10%)

The workflow cannot run Turnitin itself; the author does and reports the result.
1. Ask for the AI score (%), whether it is for one chapter or the whole document, and which sections or
   paragraphs Turnitin highlighted (they can paste the highlighted sentences or the report).
2. Record it: `PY scripts/humanize.py score <n|all> <percent> [--section "<heading>" ...] --note "<what>"`.
   Below 10%: done; tell the user the chapter (or document) meets the policy.
3. **10% or above:** re-humanize only what Turnitin highlighted. For each highlighted section, run
   `humanize.py plan <n> --section "<heading text>" --force` and *the loop*. If it highlights single
   paragraphs, plan the section that contains them. Then `pipeline.py finish <n>` for a new version, and ask
   the user to check it again. Each pass sends the same Academic mode again; Grubby's result differs each time.
4. If a passage is still highlighted after two passes, suggest the author rewrites it in their own words
   (`ownership.py`, *Stage 9*). It is the most reliable fix for a stubborn paragraph, and the result is
   humanized like any other text.
5. Never plant errors or odd wording to push a score down, and never edit a recorded score.

### Humanizer: the loop (used by NEW, EDIT, HUMANIZE and COMBINE)

The Grubby MCP server (`grubby`, tools `check_quota`, `humanize_text`, `get_humanize_result`) is the only
humanizer route. If its tools are missing or report that you are not signed in, stop and tell the user to
type `/mcp`, choose **grubby** and sign in (one time). Don't fall back to rewording the text yourself.
Use the settings in CLAUDE.md, "Grubby.ai settings": `humanize_text` takes only `text` and `mode`, and
`mode` is always `"academic"`, passed explicitly.

1. **Balance and limits.** Call `check_quota` every run; account limits differ per Grubby plan and are never
   assumed. Plan with what it reports: `humanize.py plan <target> --budget <words_remaining>
   --request-max <max_words_per_request> --request-min <min_words_per_request>`. If the plan
   needs more words than are left, say so first ("This needs N words and you have M"). Chunks that fit are
   sent now; the rest are **deferred** and picked up later with `plan --changed`. Never start without saying
   the cost when it is above the balance.
2. **Next chunk.** `PY scripts/humanize.py next <target>` prints one chunk between `-----BEGIN CHUNK-----` and
   `-----END CHUNK-----` (`next <chunk-id>` shows a specific one) and the exact call to make:
   `humanize_text(text=<chunk>, mode="academic")`. Send the text **exactly as printed** (Markdown citation
   keys like `[@key, p. 4]`, `@key`, `@fig:x` included). Never edit the input, never leave `mode` out, never
   switch to `gptzero`/`zerogpt` unless the user asks. One call per chunk. If the tool returns a `job_id`,
   call `get_humanize_result` until it is done. On a quota, daily or hourly limit error, stop and report it
   (`check_quota` says when capacity returns); never retry in a loop.
3. **Store it.** Write Grubby's text unchanged to the chunk's result file
   (`<work>/chunks/<id>.out.txt`, next to the `.in.txt` that `next` names), then
   `PY scripts/humanize.py put <id> --file <that file>`. `put` keeps Grubby's text as `<id>.raw.txt` and then:
   - **fixes automatically**, without touching Grubby's wording: `(@key)` to `[@key]`, American to the project's
     spelling, the project's terms (`style.yaml` terminology, e.g. medium risk to medium-risk), and the original
     list markers and **bold labels**;
   - **checks** every citation, cross-reference, number, direct quote and abbreviation definition
     (`data loss prevention (DLP)`), and that the paragraphs line up: failures give `NEEDS REPAIR`;
   - **flags meaning drift** for you to read: a dropped "not", dropped hedges (may, might), a claim attributed
     to a source made stronger (suggest to show), the text calling itself a "paper", dropped names or
     qualifiers (only, all, each, free, country), or a paragraph that kept under 45% of its key terms. That
     gives `NEEDS REVIEW` and prints the flagged paragraphs, input next to result.
4. **Review** (`NEEDS REVIEW`). Read each flagged paragraph against its input. In the Chapter 1 run 5 of 6
   chunks had a real error, so this is not optional. If the meaning is right:
   `humanize.py accept <id> "<what you checked>"`. If not, repair it as in step 5.
5. **Repair** (`NEEDS REPAIR`, or a wrong meaning found in review). Two ways only:
   - **exact small fixes** in the `.out.txt`: put back a citation after the claim it supports, a number, a
     quote word for word, a definition "(DLP)", a dropped "not" or qualifier, the right subject ("the
     authors", not "the models"); then `humanize.py recheck <id>`;
   - **re-send the paragraph** when more than a few words are wrong: `humanize.py next <id> --para N` prints
     just that paragraph (with the next one if it is under the account's `min_words_per_request`), send it
     to `humanize_text`, then
     `humanize.py put <id> --para N --file <result>`. It costs that paragraph's words, not the whole chunk's.
   **The safeguards (Grubby writes the text):** `put` keeps Grubby's raw result (`<id>.raw.txt`) next to the
   repaired one and measures every repair against it. `recheck` refuses a repair that changes more than
   **10%** of Grubby's words in the chunk, or more than **8 words in one place**, and one that **pastes back
   original wording** (8+ words of the pre-humanizer text that Grubby had replaced). The rule: **restore
   exact words, or re-send to Grubby. Never reword.** Words you write yourself are AI-written text again and
   raise the AI score. `apply` reports how many words were repaired by hand, and the run log keeps it.
   Use `skip <id>` only if the user asks; `apply` refuses to leave skipped text behind unless
   `--allow-skipped`.
6. Repeat 2-5 until `next` says no chunks are waiting, then `PY scripts/humanize.py apply <target>`. It
   writes only the planned paragraphs back, keeps every heading, table, figure, caption, quote block,
   reference and requirement marker exactly as it was, and logs the run (provenance log and AI-use
   statement). Deferred chunks are left for later automatically.
7. **Out of words midway:** `PY scripts/humanize.py apply <target> --partial` writes back what is done. The
   rest is picked up later with `humanize.py plan <target> --changed`; nothing is lost or sent twice.
   `pipeline.py finish` builds a partly humanized chapter with a note instead of stopping.
8. **After apply**, `check.py` may show humanizer side effects: a quote now next to its citation asking for a
   page number (`put` warns about it first; add the page if you have it), and voice/style warnings. Fix only
   errors, terms and spelling; never run the naturalness pass on humanized text. Small fixes like these
   do not make a paragraph count as un-humanized (a paragraph that keeps 90% of its humanized words still
   counts).
9. Work through the chunks without stopping to ask between them. Report progress every ~10 chunks in one
   line (e.g. "c2: 12/19 chunks done, 3 reviewed, 1 paragraph re-sent"). `humanize.py status` shows the
   share humanized, how much longer the text became (**growth**: check word targets when it passes 10%) and
   the AI scores.

**How chunks are made (so nothing is left out):** `plan` cuts all eligible prose into chunks of **50-300
words** (Grubby's limits), aiming at **~220**. It ends chunks at section breaks, then paragraph breaks, and
splits a paragraph at a sentence boundary only when nothing else fits; the parts are joined again on apply. A
small selection (a 20-word edit, a short appendix) is sent together with its neighbouring paragraphs, so
every chunk has context and meets Grubby's minimum. Every eligible word is covered exactly once.

**What is humanized:** every paragraph and prose list in chapters, appendices and front matter (abstract,
acknowledgements, declaration). **Never sent:** references/bibliography, headings, tables and captions,
figures and captions, code, equations, block quotes and direct quotes inside paragraphs (protected),
questionnaire/form items, short label lists (e.g. abbreviations), YAML front matter and the AI-use statement
(`05-ai-use.md`).

**The humanizer gate:** `pipeline.py finish` stops when a humanizer plan is still open, or when a chapter
that was humanized has new or edited text that is not, so un-humanized text never slips into a build.
A chapter that was never humanized only gets a reminder (the author decides when to spend Grubby words).
