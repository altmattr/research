# Questions for the researcher

Agents add a `## question` section when they need a human decision. Answer by
adding a line starting `A:` under the question (more lines may follow).
Questions without an answer appear on TODO.html.

## Does the preferred venue 'Frontiers in Education' mean the IEEE FIE conference, the Frontiers Media journal, or both?

config/venues.yaml treats them as one venue (alias FIE). All 47 papers discovered under that name are the open-access journal (DOIs 10.3389/feduc.*), none from the IEEE conference, and the site currently labels them 'FIE'. If you meant the conference, I'll split the two in venues.yaml (journal short name 'Front. Educ.'), which means discovery will stop treating the journal as preferred. If you want both, I'll split them and list both as preferred venues.

A: Neither. Remove Frontiers in Education from the preferred venues (removed from topic.yaml, 2026-12-07).

## Raise the discovery cap and rerun discovery from 2020 to recover older papers?

After the fresh start on 2026-12-07, discovery returned 50 papers, the max_results_per_topic cap in config/site.yaml. The topic previously had 58, so older papers are probably missing, and later runs only search forward from the last run. Answer with a new cap (e.g. 200) or 'no'.

A: no
