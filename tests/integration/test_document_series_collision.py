#!/usr/bin/env python3
"""Two document series that format the same number: real PostgreSQL.

Runs as a script and, with ``CORE_DATABASE_URL`` set, under pytest. Two series
of different kinds can format the same number ("FVQ"/width 4 and "FVQ0"/width
3 both give "FVQ0001"): the legal configuration no longer accepts such
prefixes, but series of a former configuration stay in use for cancellation
invoices. Each series row only serialises its own writers. Proves:

- a read-committed writer (donations, receipts, public orders) waits for the
  other series' writer of the same candidate and then skips its number,
  instead of failing on the ``document_number`` primary key;
- a serializable writer (invoices, cancellations) that cannot see the
  competitor's commit gets an error ``is_retryable`` accepts, so its command
  runs again instead of answering 500.

The registry entry the document triggers write is inserted directly.
"""

from __future__ import annotations

import asyncio
import os
from datetime import datetime, timezone

import asyncpg

from leonaid.adapters.postgres.document_series import allocate_document_number
from leonaid.adapters.postgres.retry import is_retryable
from leonaid.domain.document_series import DocumentSeriesKind

NOW = datetime(2026, 12, 19, 8, 0, tzinfo=timezone.utc)
INVOICE = (DocumentSeriesKind.INVOICE, "FVQ", 4, "invoice")
DONATION = (DocumentSeriesKind.DONATION, "FVQ0", 3, "donation")


async def _clean(url: str) -> None:
    connection = await asyncpg.connect(url)
    try:
        await connection.execute(
            "DELETE FROM document_series WHERE prefix IN ('FVQ', 'FVQ0')"
        )
        await connection.execute("DELETE FROM document_number WHERE number LIKE 'FVQ%'")
    finally:
        await connection.close()


async def _allocate(
    connection: asyncpg.Connection, series: tuple[DocumentSeriesKind, str, int, str]
) -> str:
    kind, prefix, width, _ = series
    return await allocate_document_number(
        connection, kind=kind, prefix=prefix, width=width, occurred_at=NOW
    )


async def _register(
    connection: asyncpg.Connection,
    series: tuple[DocumentSeriesKind, str, int, str],
    number: str,
) -> None:
    await connection.execute(
        "INSERT INTO document_number (number, kind) VALUES ($1, $2)",
        number,
        series[3],
    )


async def read_committed_writer_waits_and_skips(url: str) -> None:
    await _clean(url)
    invoices = await asyncpg.connect(url)
    donations = await asyncpg.connect(url)
    try:
        first = invoices.transaction(isolation="serializable")
        await first.start()
        taken = await _allocate(invoices, INVOICE)
        assert taken == "FVQ0001", taken

        second = donations.transaction()
        await second.start()
        waiting = asyncio.create_task(_allocate(donations, DONATION))
        await asyncio.sleep(0.3)
        assert not waiting.done(), "the second series did not wait for the first"

        await _register(invoices, INVOICE, taken)
        await first.commit()
        number = await asyncio.wait_for(waiting, 5)
        assert number == "FVQ0002", number
        await _register(donations, DONATION, number)
        await second.commit()
    finally:
        await invoices.close()
        await donations.close()
        await _clean(url)


async def serializable_writer_is_retried(url: str) -> None:
    await _clean(url)
    invoices = await asyncpg.connect(url)
    donations = await asyncpg.connect(url)
    try:
        first = donations.transaction()
        await first.start()
        taken = await _allocate(donations, DONATION)
        assert taken == "FVQ0001", taken

        second = invoices.transaction(isolation="serializable")
        await second.start()
        await invoices.fetchval("SELECT 1")  # the snapshot predates the commit
        waiting = asyncio.create_task(_allocate(invoices, INVOICE))
        await asyncio.sleep(0.3)
        assert not waiting.done(), "the second series did not wait for the first"

        await _register(donations, DONATION, taken)
        await first.commit()
        refused: BaseException | None = None
        try:
            number = await asyncio.wait_for(waiting, 5)
            await _register(invoices, INVOICE, number)
            await second.commit()
        except (asyncpg.PostgresError, asyncpg.InterfaceError) as error:
            refused = error
            await second.rollback()
        assert refused is not None and is_retryable(refused), repr(refused)

        # The retry: a new transaction sees the number and skips it.
        retry = invoices.transaction(isolation="serializable")
        await retry.start()
        number = await _allocate(invoices, INVOICE)
        assert number == "FVQ0002", number
        await _register(invoices, INVOICE, number)
        await retry.commit()
    finally:
        await invoices.close()
        await donations.close()
        await _clean(url)


async def main() -> None:
    url = os.environ["CORE_DATABASE_URL"]
    await read_committed_writer_waits_and_skips(url)
    await serializable_writer_is_retried(url)
    print(
        "document-series-collision: OK: series with the same candidate take "
        "turns; a stale serializable writer is retried"
    )


def test_document_series_collision() -> None:
    if "CORE_DATABASE_URL" not in os.environ:
        import pytest

        pytest.skip("needs a migrated PostgreSQL in CORE_DATABASE_URL")
    asyncio.run(main())


if __name__ == "__main__":
    asyncio.run(main())
