# Luswishi Dome source data

The five files in `examples/luswishi/source/` are unmodified copies of the tabular files from
Kabang'u Grace Sakuwaha, Toru Takeshita and Ahmed Hussein Ahmed (2021),
[Geology and metamorphic conditions of the Luswishi Dome, Copperbelt, Zambia](https://doi.org/10.17632/bdtfd4ksrr.1),
Mendeley Data, version 1, licensed under [CC BY 4.0](https://creativecommons.org/licenses/by/4.0/).
The [full archive](https://data.mendeley.com/public-api/zip/bdtfd4ksrr/download/1) also contains
phase-equilibrium modelling files. Those files are outside this import.

`examples/luswishi/SHA256SUMS` pins the five inputs. The runner checks the exact bytes before reading them.
The sample locations in `sample-locations.csv` are a separate transcription of the sample identifiers,
hole names and point depths for the six whole-rock samples from Table 1, p. 6, of
[Sakuwaha et al. (2021), Journal of African Earth Sciences 184, 104349](https://doi.org/10.1016/j.jafrearsci.2021.104349).
The methods in `methods.csv` describe the source codes in report A19-15556. The fusion flux is unspecified.
Method ranks have no effect because each retained analyte has one method.

The project code is MIT licensed. The data retain their source attribution and licence.
The [case study](../../docs/real-data-test.md) describes the conversions, selected fields, exclusions,
location assumptions and reporting limits. Please retain this notice when reusing the derived data.
