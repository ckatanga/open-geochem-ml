# Public data to test with

Babbitt and Kola have been run: see [the results](real-data-results.md). The sources below have not. Check each licence and file before use. The Luswishi Dome test is planned in [real-data-test.md](real-data-test.md).

| Source | What it offers | Good for | Watch for |
|---|---|---|---|
| [Luswishi Dome, Mendeley Data](https://data.mendeley.com/datasets/bdtfd4ksrr/1) | Copperbelt drill logs, hole coordinates and whole-rock XRF. CC BY 4.0 | Drill intervals, oxides, lithology | Selected samples only. QA/QC is not mentioned |
| [Kafue River sediments, Zenodo](https://zenodo.org/records/17079389) | Copperbelt sediment ICP-MS and XRF. CC BY 4.0 | Two methods on related samples, detection limits | It tracks mining contamination, so it is not an exploration test |
| [Geological Survey Department](https://www.mmmd.gov.zm/?page_id=2044) | National geochemistry held by the survey. A JICA study counted about 30,000 records, mostly stream sediments | The real test: do known deposits stand out? | Sold for a fee. Ask about format, methods and reuse rights |
| Key and others (2004), Applied Earth Science 113 | 3,024 stream sediments over 13,500 km² of north-western Zambia | A published benchmark for the same region | A paper. Open sample-level data was not found |

## A fair test

1. Load the data and publish the audit file, warnings included.
2. Pick known deposits before looking at the results.
3. Build a simple baseline, such as copper alone above the 95th percentile.
4. Train with `cv_group` splits and hold out whole areas.
5. Report how many held-out deposits each approach finds in the same search area. If the baseline wins, say so.
