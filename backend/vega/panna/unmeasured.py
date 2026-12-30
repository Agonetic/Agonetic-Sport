"""The matches whose advanced figures the source never measured (docs/audits/2026-12-30/FAILURE_MODES_UNMEASURED_FIGURES.md).

The source joins the minutes of the line-ups to what it counts in the events of a match, then writes 0 wherever the
second is missing. A match it has no events for, a third of the European ones of a season, so holds its players, their
minutes and a 0 for each of their figures; one it only has the goals of, a xG made of these goals alone. Nothing in
such a row tells it from the row of a player who did nothing, but the match does: nobody plays football without a
pass. A match whose players tried fewer passes than they are was not measured, and its figures are missing, not 0.

On the source's file of 28 December 2026 (89,148 matches), the 3,380 matches found this way have 0.23 pass a player at
the most; since 2021, the others have 12.3 at the least. A team or a player really at 0 xG in a measured match keeps it.
"""

from collections import Counter

import pyarrow as pa
import pyarrow.compute as pc
import pyarrow.parquet as pq

EVIDENCE = ["match_id", "minutes", "passes_attempted"]


def _number(column):
    """A column of figures as real numbers, missing where it holds none."""
    values = pc.cast(column, pa.float64())
    return pc.if_else(pc.is_finite(values), values, pa.scalar(None, pa.float64()))


def unmeasured_matches(path) -> frozenset[str]:
    """The keys of the matches of the file at `path` that were never measured. Read on the whole file, before any of its
    rows is used: they are sorted by minutes, and the players of one match can be in two batches. Passes that are missing
    themselves say nothing. A file without one of the three columns is refused: its zeros, once stored, would stay, since a
    figure that is missing later never takes the place of one the base has."""
    source = pq.ParquetFile(path)
    if absent := sorted(set(EVIDENCE) - set(source.schema_arrow.names)):
        raise ValueError(f"MISSING_REQUIRED_COLUMNS: opta_xmetrics_bymatch missing {absent}")
    missing = Counter()  # by match: its players less their passes
    for group in range(source.num_row_groups):
        rows = source.read_row_group(group, columns=EVIDENCE)
        played = pc.cast(pc.fill_null(pc.greater(_number(rows["minutes"]), 0), False), pa.float64())
        counted = pa.table({"match": pc.cast(rows["match_id"], pa.string()), "missing": pc.subtract(played, _number(rows["passes_attempted"]))})
        for match, total in zip(*counted.group_by("match").aggregate([("missing", "sum")]).to_pydict().values()):
            missing[match] += total or 0
    return frozenset(match for match, total in missing.items() if match and total > 0)


def without_unmeasured(batch, unmeasured, figures):
    """`batch` with its `figures` missing in the rows of the `unmeasured` matches, the minutes they are divided by
    included. The rows stay: a match of an earlier season is read again each night until it has one."""
    asked = pc.is_in(pc.cast(batch.column("match_id"), pa.string()), value_set=pa.array(sorted(unmeasured), pa.string()))
    return pa.RecordBatch.from_arrays(
        [
            pc.if_else(asked, pa.scalar(None, field.type), column) if field.name in figures else column
            for field, column in zip(batch.schema, batch.columns)
        ],
        schema=batch.schema,
    )
