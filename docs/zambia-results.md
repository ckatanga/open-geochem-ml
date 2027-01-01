# What two Zambian datasets showed

```bash
python -m pip install -e ".[dev]"
python examples/run_zambia.py
```

The run reads 12,264 lab cells: river sediment from nine cores along the Kafue, and slag from five Zambian smelter sites. All five [conformance levels](../SPEC.md#conformance) pass. [Sources and assumptions](../examples/zambia/README.md).

These are published research tables. The notes below ask questions of the tables. They are not findings against the authors or the laboratory, and none has been put to them.

## The richest sample has no copper result

In the laboratory table, copper for Mufulira at 40 cm is blank. Every other sample has a value.

| Mufulira core | Laboratory Cu (ppm) | Raw XRF Cu (ppm) |
|---|---:|---:|
| 35 cm | 9,995.8 | 12,348 |
| **40 cm** | **blank** | **18,817** |
| 45 cm | 9,517.2 | 12,079 |

The blank sample has the highest XRF reading of all 49 samples measured both ways. No laboratory copper value in this table exceeds 10,000 ppm, a common upper limit. The simplest explanation is that a result such as `>10000` was lost on the way to the table. Scaled against 21 other copper-rich samples, the XRF suggests about 1.5% copper (1.4% to 1.6%).

A model trained on this table would learn that the richest interval has no data. The `possible_lost_over_range` screen now finds this. It raised one flag in the whole dataset.

## Cobalt may include the grinding bowl

All 50 laboratory samples carry 103 to 1,365 ppm tungsten, with a median of 507. Ordinary sediment holds a few ppm. Bowls of tungsten carbide are bound with cobalt and shed both metals.

Three samples also have cobalt from a four-step leach, which should recover most of it:

| Mufulira core | Laboratory Co (ppm) | Sum of leach steps (ppm) | W (ppm) |
|---|---:|---:|---:|
| 35 cm | 440 | 394 | 212 |
| 65 cm | 175 | 91 | 835 |
| 125 cm | 149 | 3 | 986 |

The gap is largest where tungsten is highest. In the cleanest sample, almost all the reported cobalt may have come from the bowl. This is a strong pattern in three samples, not proof: some cobalt may sit in minerals the leach does not reach. The paper does not name the bowl. The laboratory or the authors could settle it.

Cobalt matters on the Copperbelt, so this is worth asking of every certificate.

## Small things that mislead a model

- **`nd` has two meanings.** In the slag table it means not determined. In the Australian reporting guideline it means not detected. Reading one as the other invents data.
- **A minus sign has two meanings.** Many labs write `-0.5` for "below 0.5". Here 22 negative values are leach results slightly below zero. They are kept and not used.
- **Half limits look like measurements.** Two slag samples report 0.15 ppm silver where others report `<0.3`.
- **Calibrated columns are not measurements.** The XRF `cal` values are a straight line through the raw ones.

## What it changed in this project

A handheld XRF reading 3 to 5 ppm arsenic was overruling the laboratory's `<0.5`, and ten good results were thrown out as contradictions. A portable XRF can no longer overrule a laboratory result.

## What it does not show

Neither table includes standards, blanks or duplicates, so no QA/QC rule was tested. The `>10000` result above is an inference from a blank. The project still needs a real Zambian laboratory certificate with its controls.
