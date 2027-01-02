# Open Geochem ML

[![Geochemistry checks](https://github.com/ckatanga/open-geochem-ml/actions/workflows/ci.yml/badge.svg)](https://github.com/ckatanga/open-geochem-ml/actions/workflows/ci.yml)

**Laboratory assays that any AI can read, and anyone can check.**

Every decision from first drillhole to processing plant rests on lab results. They arrive in different layouts, units and methods, and the details that matter are often lost on the way into a model: a `<` sign, a failed standard, the difference between total and acid-soluble copper.

This project turns lab files into one open record. It keeps what the laboratory reported, apart from what somebody decided about it. Think of it as the road, not the car: models, maps and mine plans can all run on it.

[Principles](PRINCIPLES.md) · [Specification](SPEC.md) · [User guide](docs/USAGE.md) · [Zambian data](docs/zambia-results.md) · [Draft Zambia profile](docs/zambia-profile.md) · [Roadmap](ROADMAP.md)

> **Status: early.** The format is a 0.2 draft with one implementation and no outside adopters. Have a geologist review the QA/QC limits before relying on any output.

[See the ALS import and sample identity test](docs/als.md). Three Zambian lab jobs used label 14 for copper readings of 749, 1 and 1 ppm. The reader keeps each submission separate until a reviewer links it to a registered sample.

## What one result carries

A copper assay above the measuring range, as stored:

| Field | Value |
|---|---|
| Reported text | `>10000` ppm |
| Meaning | At least 1% copper. A limit, not a measurement |
| Source | File, SHA-256, line and column |
| Batch and method | Job number, lab method code, digestion |
| State | `not_preferred`: an ore-grade assay measured 1.532% |
| Decided by | Policy `default@1.1`, with every rule written out |

## Three layers

| Layer | Question it answers | Can you change it? |
|---|---|---|
| **Core** | What did the lab report? | No. Evidence is never overwritten |
| **Policies** | Can we trust it, and which value do we use? | Yes. Supply your own rules file |
| **Apps** | What can we do with it? | Yes. Build your own |

## Try it

Python 3.10 or later, in a clean virtual environment:

```bash
python -m pip install -e ".[dev]"
python examples/run_demo.py
geochem-ml trace SYN_0012 --element Cu --db output/demo.duckdb
geochem-ml validate output/record --sources examples/synthetic
```

The demo loads four invented lab files with one planted failure, a contaminated blank. The last command proves the record in five steps, from "every cell matches the lab's file" to "the same rules give the same decisions again".

With your own data:

```bash
geochem-ml ingest --db my.duckdb --samples samples.csv --methods methods.csv --crms crms.csv --blank-limits blank_limits.csv
geochem-ml ingest --db my.duckdb --assays lab.csv --batch-id JOB_001 --method ME-MS61
geochem-ml record my-record --db my.duckdb
geochem-ml export features.parquet --db my.duckdb
```

`record` writes the full evidence. `export` writes one row per sample with the method, batch and source result IDs for each selected value. Records are marked private unless you say otherwise, and nothing leaves your computer.

## Why the details matter

- **A missing assay needs a traceable explanation.** At 40 cm in the [Mufulira sediment core](docs/zambia-results.md), the laboratory copper cell is blank. Raw XRF reads 18,817 ppm and the authors’ calibration gives 12,444 ppm. The certificate is needed to explain the blank. The export keeps the methods separate and preserves the missing lab result.
- **Failed batches can make ground look richer.** In the demo, keeping only the ore-grade re-assays of a failed batch raised the mean from 0.33% to 2.42% copper. They are withheld by default.
- **A limit stored as a number loses metal.** On 23,685 real copper intervals from the Babbitt deposit in Minnesota, recording 1% as the maximum loses 5.8% of the contained copper.
- **Random test splits flatter a model.** On the same holes, a baseline ore model appears to score 0.749. On holes it has never seen it scores 0.491, against 0.452 for simple inverse distance.

## Tested on

| Data | What it tests | What it cannot show |
|---|---|---|
| [Kafue River and smelter slags, Zambia](docs/zambia-results.md) | 12,264 lab cells from Excel, limits, codes, leach steps | No standards, blanks or duplicates |
| [Luswishi Dome, Zambia](docs/real-data-test.md) | Published field tables, limits, traceability | Six rocks. No over-range copper or lab controls |
| [Babbitt, USA](docs/real-data-results.md) | 71,070 lab cells, 390 holes, the model | No lab controls |
| [Kola, northern Europe](docs/real-data-results.md) | Real duplicates and a standard | No certified values |
| [Synthetic copper](docs/benchmark.md) | Over-range selection against known grades | Nothing about a real laboratory |

No public dataset was found with over-range copper, follow-up assays and lab controls together. Choosing between methods is therefore proven only on synthetic data and unit tests.

## Help build the road

The most useful contribution is a lab layout that breaks the reader, with invented numbers. See [the test certificates](conformance/README.md). Never send confidential results.

Built with AI coding assistance (Claude), as the commit history shows. Kafue and slag data from [Ettler, Bábek and others](examples/zambia/README.md) and Luswishi data from [Sakuwaha, Takeshita and Ahmed (2021)](https://doi.org/10.17632/bdtfd4ksrr.1), both [CC BY 4.0](https://creativecommons.org/licenses/by/4.0/).

**Chiyangi Katanga** · Zambia · [MIT licence for code](LICENSE)
