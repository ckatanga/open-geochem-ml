# Public data to test with

Three public datasets have been run: [Luswishi Dome](real-data-test.md), which works offline from published tables, and [Babbitt and Kola](real-data-results.md). The other sources are candidates. Check licences and coverage before use.

| Source | What it offers | Good for | Watch for |
|---|---|---|---|
| [Luswishi Dome, Mendeley Data](https://data.mendeley.com/datasets/bdtfd4ksrr/1) | Copperbelt drill logs, hole coordinates and whole-rock XRF. CC BY 4.0 | Drill intervals, oxides, lithology | Six selected samples. Laboratory control results are unavailable |
| [Kafue River sediments, Zenodo](https://zenodo.org/records/17079389) | Copperbelt sediment ICP-MS and XRF. CC BY 4.0 | Two methods on related samples, detection limits | It tracks mining contamination, so it is not an exploration test |
| [Geological Survey Department](https://www.mmmd.gov.zm/?page_id=2044) | National geochemistry held by the survey. A JICA study counted about 30,000 records, mostly stream sediments | The real test: do known deposits stand out? | Sold for a fee. Ask about format, methods and reuse rights |
| Key and others (2004), Applied Earth Science 113 | 3,024 stream sediments over 13,500 km² of north-western Zambia | A published benchmark for the same region | A paper. Open sample-level data was not found |

## A fair test

1. Load the data and publish the audit file, warnings included.
2. Pick known deposits before looking at the results.
3. Build a simple baseline, such as copper alone above the 95th percentile.
4. Train with `cv_group` splits and hold out whole areas.
5. Report how many held-out deposits each approach finds in the same search area. If the baseline wins, say so.
