# Research landscape generator

A local static site generator for living research landscapes. It keeps one page
per research question, discovers new papers, reviews them, records desk
rejections, and drafts narrative sections from the accepted papers.

The scripts never call a language model. The steps that need judgement
(abstract screening, full-text review, narrative drafting) are done by an interactive
coding agent (Claude Code, Codex, opencode, ...): a script lists the work, the
agent writes review files directly, and a script checks them and rebuilds
everything derived from them. See `AGENTS.md` for the session workflow (`CLAUDE.md` just
imports it).

## What it does

For each research question (topic):

1. `discover.py` searches OpenAlex and stores paper metadata under
   `topics/<topic>/papers/`. It downloads nothing.
2. `review.py worklist` lists pending papers: abstracts to screen, or full text,
   which it downloads into `topics/<topic>/cache/` only when a paper needs it.
   The agent writes `topics/<topic>/reviews/<paper_id>.md`;
   `review.py sync` checks the files and rebuilds any topic indexes.
3. The topic page lists every discovered paper in two compact sortable tables:
   accepted/waiting for review, and desk rejected.
4. `summarise.py worklist` lists the accepted papers when they have changed; the
   agent writes the history, known-results and current-questions drafts in
   `topics/<topic>/narrative/drafts/`; `summarise.py sync` checks them and
   records which papers they cover.
5. `build.py` renders `site/index.html` and `site/topics/<topic>.html`, and
   links every PDF into `site/pdfs/<topic>/`, shown as "PDF" next to the
   paper title in the topic tables.
6. `TODO.html` lists what needs you: papers to download and open questions.

The page order is fixed: history, known results, current questions,
accepted/waiting papers, desk rejections, specific guidance, then search terms
and preferred venues. Both paper tables default to publication date, newest
first, and can be sorted by any column. Topic-page sections start collapsed;
click a section heading to expand it.

## Setup

```bash
cd /home/klipper/repos/research/research_landscape
python3 -m pip install --user -r requirements.txt
```

Required: Python 3.11+, the `markdown`, `jinja2`, `pyyaml` and `requests`
packages, `pdftotext` (poppler-utils), and `flock` (util-linux) for
`make update`. The judging steps need an interactive coding agent.

## Commands

```bash
make update     # discover, then build; flock-guarded
make discover   # python3 scripts/discover.py [--topic T] [--dry-run]
make status     # pending papers and review counts per topic
make build      # python3 scripts/build.py
make todo       # what needs a human
make serve      # build, then serve site/ on 0.0.0.0:8000
make preview    # build, then serve site/ on 127.0.0.1:8000
make test
```

Screening, review, and narrative drafting happen in an agent session. Ask
the agent to work through the pending papers; it follows `AGENTS.md`, ten papers
per topic at a time by default (`review.max_papers_per_run`).

`make serve` uses Python's `http.server`: no authentication or TLS, so use it
only on a trusted network. Open `http://<this-machine-LAN-IP>:8000/` from
another device; allow port 8000 through the firewall if needed.

## Configuration

- `config/site.yaml`: site title, output path, contact email (sent to OpenAlex
  as `mailto`), discovery limits, review batch and abstract limits, narrative
  settings.
- `config/global.yaml`: fields collected for every paper and domain-neutral
  filters that apply to every topic.
- `topics/<topic>/topic.yaml`: search terms, year range, preferred venues,
  topic filters and fields, subquestions, indexes. Put domain-specific
  constraints here rather than in the global filters.
- `topics/<topic>/guidance.md`: the researcher's guidance in Markdown, shown on
  the topic page and read by the agent for every review batch.

Agent instructions live in `scripts/review.md` (review file format and rules)
and `scripts/summarise.md` (narrative drafts). Edit those to change how the
agent behaves.

Preferred venues list their OpenAlex source IDs directly; `short` is the name
shown on the site (the full name appears on hover):

```yaml
preferred_venues:
  - name: "International Conference on Functional Programming"
    short: "ICFP"
    openalex_ids: [S7407086784, S4306419468]
```

Discovery searches only those sources (a hard filter). A venue with no IDs
is not searched; look its IDs up on OpenAlex (`/sources?search=...`) and add
them. If no venue in a topic has IDs, discovery searches all of OpenAlex.

Per-topic review configuration in `topic.yaml`:

- `topic_filters`: added to the global filters in `config/global.yaml`.
- `topic_fields`: added to the global core fields (research question, claims,
  limitations, ...). Keep domain-specific fields here.
- `indexes` (optional): label-to-paper maps maintained across the topic, e.g.
  pattern kinds and compilation schemes for the pattern-matching topic:

  ```yaml
  indexes:
    - id: patterns
      file: patterns.yaml
      question: Which kinds of pattern does the paper say how to compile or implement?
      values: [covered, partial, mentioned]
  ```

  Each full-text review fills in every declared index. `sync` rewrites
  `topics/<topic>/<file>` from accepted reviews: key descriptions are kept,
  and each key's `papers` map is rebuilt. Topics without `indexes` get none.

### Adding a topic

Create `topics/<id>/topic.yaml` and, optionally, `topics/<id>/guidance.md`.
Run discovery and review. The site build picks it up automatically.

## Discovery

`discover.py` runs every search term against OpenAlex over the topic's whole
year range (`year_from` to `year_to`), most relevant first, up to
`discovery.max_results_per_term` results per term, restricted to the preferred
venues' source IDs. Every run repeats the full search; known papers only gain
missing fields (a longer abstract, `venue_id`, ...), so reruns are harmless.

OpenAlex has a daily budget that resets at midnight UTC. When it is used up,
discovery stops with "daily budget used up" and the next run carries on. Short
rate limits (HTTP 429) are retried with backoff.

A free API key (sign up at openalex.org, then Settings → API key) gives 10×
the keyless budget. Put it, alone on one line, in
`~/.config/research-landscape/openalex-key` (`chmod 600`), outside the
repository. An `OPENALEX_API_KEY` environment variable overrides the file.
The key is sent in a header, so it never appears in URLs or error messages.

## Full text

Full text is downloaded only when a review needs it: `review.py worklist`
fetches it for papers that passed abstract screening or have no abstract, into
`topics/<topic>/cache/<paper_id>.txt`. Papers rejected on their abstract are
never downloaded, and neither OpenAlex search nor an API key is needed for this
step. Sources, in order (`scripts/sources.py`):

1. **Library and inbox.** Save PDFs into `inbox/` under any name. They are
   matched to papers by a paper id in the file name, a DOI in the text, or the
   title, and moved to `library/<paper_id>.pdf` (one copy, whichever topics the
   paper is in). Run `python3 scripts/sources.py inbox` to file them straight
   away; discovery and the worklist also do it.
2. **Every OpenAlex location:** open repository copies (arXiv, institutional
   repositories, HAL, PubMed Central) before publisher copies.
3. The paper's `pdf_url` and landing page.
4. **An arXiv title search** (exact normalised title, at most one request every 3 s).

A PDF counts only if it extracts at least 2,000 characters; an HTML page only
if it is long enough to be a paper (15,000 characters), so publisher landing
pages are not mistaken for full text.

**What is kept in git.** Only `library/`: hand-downloaded PDFs are the one thing
a script cannot get again. Everything in `topics/<topic>/cache/` (fetched PDFs,
all extracted text) is git-ignored. After a fresh clone,
`python3 scripts/sources.py rebuild` re-extracts text from the library, and the
worklist re-downloads anything else when it is next needed. If the library
grows past a few hundred MB, move it to Git LFS (`git lfs track "library/*.pdf"`).
The library contains publisher PDFs, so keep any remote private.

The site hard-links PDFs (library first, then cache) into `site/pdfs/<topic>/`,
so the site takes no extra disk space.

When no source works, the worklist leaves `cache/<paper_id>.missing` and the
paper appears on `TODO.html` for you to download into the inbox (some
publishers, notably the ACM Digital Library, block scripts even for open-access
papers). The worklist does not retry it on later runs; `worklist --paper ID`
does, or delete the `.missing` file.

## Review

`python3 scripts/review.py worklist [--topic T] [--limit N]` prints the topic's
criteria, then up to N pending papers (default 10):

- a paper with an abstract of at least `review.min_abstract_chars` and no review
  yet is shown for **screening**, with the abstract inline;
- a paper that passed screening, or has no usable abstract, is shown for
  **full-text review** with the path to its cached text, which the worklist
  downloads at that point. Papers whose text cannot be retrieved are shown as
  needing a source and appear on `TODO.html`. The reviewer never falls back to
  the abstract.

The agent writes `topics/<topic>/reviews/<paper_id>.md`: YAML front matter
with `stage`, `model`, `confidence`, per-filter answers and rationales, fields
and indexes; then `# Summary`, `# Review` and `# Human Review` sections. The
format is in `scripts/review.md`.

`python3 scripts/review.py sync` checks every review file (all filters and
fields present, valid answers, known index keys) and reports problems file by
file, then rebuilds the index files. Decisions are derived from the filter
answers on every read, never stored:

- any `no`: desk rejected (at the abstract stage, the full text is never read);
- abstract stage with no `no`: screen passed, so the paper still needs full text;
- full text, no `no`: accepted for human review;
- a missing or malformed answer: invalid, so the paper stays pending.

Sync is idempotent: after editing any review by hand, just run it again.
`review.py status` prints counts. Re-review a paper with
`worklist --paper ID --full-text`, keeping its `# Human Review` section.

## Storage model

Each topic has two records, and everything else is derived from them:

- `papers/<paper_id>.json`: bibliographic metadata from discovery, plus where
  copies may be found (`source_urls`, `arxiv_id`). No workflow status.
- `reviews/<paper_id>.md`: the review, and so the decision.

A paper is **pending** until it has a review with a final decision (accepted or
desk rejected). It **needs a source** when it is pending, needs its full text
(passed screening, or has no abstract to screen), has neither cached text nor
a library PDF, and the worklist's download attempt failed (`cache/<id>.missing`).
There is no queue file.

## Human narrative and reviews

AI drafts live in `topics/<topic>/narrative/drafts/`. To replace a section with
your own text, write `topics/<topic>/narrative/history.md` (or
`known-results.md`, `current-questions.md`); a curated file always wins over the
draft and is labelled "Curated". The agent never edits curated files.

Paper-level human review is freeform under `# Human Review` in
`topics/<topic>/reviews/<paper_id>.md`. Leave the front matter and the agent's
sections alone. For accepted papers, your text takes precedence over the
agent's summary in narrative drafting; the decision itself still comes from the
filter answers.

After editing an accepted paper's review, ask the agent to refresh the narrative
(`summarise.py worklist` notices the change), then rebuild with `make build`.

## Human tasks

`site/TODO.html` (and `make todo`) lists only what needs a person. Both lists
are derived on every build; nothing is stored or resolved by hand.

1. **Papers to download.** Pending papers that need full text, where the
   automatic download failed.
   Open the link, save the PDF into `inbox/` (as the suggested `<paper_id>.pdf`
   or any name), and it is filed automatically. The paper then leaves the list.
2. **Questions.** When an agent needs your decision, it adds a `## question`
   section to `topics/<topic>/questions.md` (`python3 scripts/todo.py ask
   --topic T "question" --details "..."`). Answer with a line starting `A:`
   under the question; answered questions leave the list, and agents read the
   answers at the start of each session.

Script problems (OpenAlex failing, configuration gaps) are printed by the
script that hit them; scheduled runs keep that output in the systemd journal.

## Scheduling

Install the systemd user timer:

```bash
mkdir -p ~/.config/systemd/user
cp deploy/research-landscape.service deploy/research-landscape.timer ~/.config/systemd/user/
systemctl --user daemon-reload
systemctl --user enable --now research-landscape.timer
journalctl --user -u research-landscape   # output of past runs
```

Or use cron:

```cron
0 6 * * * cd /home/klipper/repos/research/research_landscape && make update
```

Scheduled runs only discover papers and rebuild the site. Pending papers wait for the next agent session.

## Development

```bash
make test
make compile
```

Tests cover key derivation, OpenAlex search and merging, review-file checking
and sync (decisions, derived status, indexes), full-text sources and the inbox,
the TODO lists, and curated-over-draft precedence.
