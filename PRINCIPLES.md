# Principles

These rules protect the project. A change that breaks one of them is refused, however useful it is.

1. **Evidence is never overwritten.** What the laboratory reported is stored as text with its unit, file, line and column. A corrected certificate is a new batch that names the one it supersedes. Both stay.
2. **Facts and decisions live apart.** A lab result is a fact. Pass, fail, preferred and excluded are decisions about it, kept in separate tables.
3. **Every decision names its policy.** The policy's ID, version and rules travel with the result. The same evidence and the same policy give the same answer.
4. **A limit is not a number.** `<5` and `>10000` keep their sign everywhere in the core. Replacing them with a value is a later choice, made in the open.
5. **Different quantities never merge.** Total and acid-soluble copper are two analytes. Partial and total digestions are two methods.
6. **Nothing disappears.** Every lab cell ends in one named state, including blanks, lab codes such as `NSS`, and text that cannot be read.
7. **Nothing is guessed.** Ambiguous text is kept and not used.
8. **Ownership travels with the data.** Every record states a licence and confidentiality. The default is private.
9. **The tests are the standard.** Anyone can check a record, or their own reader, without trusting this code.
10. **Small core, replaceable rules.** If two good geologists could disagree about it, it belongs in a policy, not in the core.

## Where things belong

| Layer | Holds | Examples |
|---|---|---|
| `core` | What the lab reported, and the checks that prove it | Lab file reader, units, record format, validator |
| `policies` | Judgements, each replaceable | Standard, blank and duplicate limits, method ranking, exclusions |
| `apps` | Uses of the data | Downhole geometry, log-ratio transforms, the baseline ore model |

Core may not import policies or apps. A test enforces this.
