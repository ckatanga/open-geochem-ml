# Zambia assay profile 0.1

**Status: a proposal by one person, for discussion.** No Zambian authority, laboratory or mine has reviewed it. It has no legal force. No official Zambian layout for laboratory results was found in January 2027. If one exists, this should follow it.

It says what a laboratory delivery should contain so that the result can be used from exploration to the plant. It adds to the general [record format](../SPEC.md) and does not change it.

## Ask the laboratory for

| Item | Why | Seen in the two [Zambian datasets](zambia-results.md)? |
|---|---|---|
| The original file, untouched | Every later step can be checked against it | No |
| Method code and digestion for every column | Total and partial results look alike | Partly |
| Lower **and upper** limit for every column | A missing upper limit hides lost high grades | Lower only |
| `<` and `>` beside the number | Preserve the direction of a limit | One unexplained Cu blank, no confirmed over-range result |
| The meaning of every code, in the file | `nd` has opposite meanings in use | Slag table, yes |
| Standards, blanks and duplicates, with certified values | Nothing else shows the numbers are right | No |
| Crushing and grinding equipment, including bowl material | Check possible preparation effects on tungsten and cobalt | No |
| Batch or job number | Links a result to its controls | No |

## Names

| Quantity | Write | Never |
|---|---|---|
| Total copper, total cobalt | `TCu`, `TCo`, stored as `Cu`, `Co` | |
| Acid-soluble copper, cobalt | `ASCu`, `ASCo`, stored as `CuAS`, `CoAS` | In the total column |
| A step of a sequential leach | `Cu_F1`, `Cu_F2` and so on | As a stand-in for the total |

Cyanide-soluble copper is used at some Zambian operations and has no name here yet.

## Where

State the datum and zone with every coordinate. Older Zambian maps and mine grids often use Arc 1950, while GPS uses WGS84. The two differ by hundreds of metres on the ground. Most of the country lies in UTM zones 34S, 35S and 36S, and the Copperbelt is in 35S. This project stores WGS84 latitude and longitude. Keep the original values too.

## Questions for reviewers

1. Does the Geological Survey Department already prescribe a file layout?
2. Which codes do the laboratories serving the Copperbelt use, and what do they mean?
3. Should a delivery without controls be accepted and marked, or refused?
4. Who should own this profile? It should not be one person.
