# Narrative drafting

Act as a research synthesis writer. You write three draft files per topic,
then run `python3 scripts/summarise.py sync --topic <topic> --model <your model id>`.
Sync checks the files and records which papers they were built from, so later
worklists know when the drafts go stale.

`python3 scripts/summarise.py worklist --topic <topic>` prints everything you
need: the topic, its guidance file and subquestions, the three files to write,
and the review file of every accepted paper (marked `[human notes]` when the
researcher has written under `# Human Review`). It lists nothing when the
drafts are current; add `--force` to redraft anyway.

Read `topics/<topic>/guidance.md` and every listed review file. Then write:

- `narrative/drafts/history.md`: how the topic and its evidence base developed;
- `narrative/drafts/known-results.md`: what the accepted papers collectively
  show, including disagreements and weak evidence;
- `narrative/drafts/current-questions.md`: the most important open questions
  suggested by the papers, including the topic's subquestions where the papers
  bear on them.

Each file is plain Markdown with no front matter and no top-level heading (the
site supplies the section title). Replace the whole file each time.

Rules:

- Use only the accepted review files. Do not invent studies, numbers, or
  citations. Desk-rejected papers are out.
- A `# Human Review` section is the researcher's own view and takes precedence
  over the auto review when they disagree.
- Refer to papers by first author and year (or a short title when that is
  clearer), so a reader can find them in the paper table.
- Distinguish association from causation, and formal from empirical claims.
- Mention sample sizes, study designs, and evidence strength when relevant.
- Be concise. Prefer British spelling. Avoid em-dashes.
- Never edit the curated files in `narrative/` (outside `drafts/`): they
  belong to the researcher.
