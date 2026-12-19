# Document series: formal checks (ADR-0015)

Checks for `src/leonaid/domain/document_series.py`,
`src/leonaid/adapters/postgres/document_series.py` and the prefix check in
`src/leonaid/domain/legal_configuration.py`. Not run in CI.

| File | Tool | Claim |
|---|---|---|
| `DocumentSeries.lean` | Lean 4 (`lean DocumentSeries.lean`) | For all prefixes and digit tails: two numbers `prefix ++ digits` can only be equal if one prefix is the other followed by digits; without such a pair the series are disjoint. The old check accepts `R`/w4 + `R0`/w3 (both `R0001`); the new one rejects it. |
| `DocSeries.tla` + `MC_*.cfg` | TLC (`-deadlock`) | Model of the allocation before this change, two series that format the same numbers: uniqueness holds (primary key), but a writer fails with a unique violation (`MC_overlap_failure`). |
| `DocSeriesFixed.tla` + `fixed_*.cfg` | TLC (deadlock check on) | With the candidate lock, a read-committed writer and a retried serializable writer: uniqueness and "no unhandled unique violation" hold, no deadlock, even for overlapping series. Prefix-free series are also gapless. |

Bounds and assumptions: 2 series, 3 documents each, at most 4 retries
(`SERIALIZABLE_ATTEMPTS = 5`). The models abstract the trigger that registers
a number as one insert at the end of the command, the serializable snapshot as
the registry at transaction start, and hash collisions of advisory locks
(which only add waiting) are not modelled.
