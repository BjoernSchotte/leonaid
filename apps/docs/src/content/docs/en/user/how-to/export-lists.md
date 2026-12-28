---
title: Export lists
description: Download orders, invoices and donations as a CSV or Excel file, filtered and sorted exactly as in the list.
docId: DOC-P064
audience: [user]
diataxis: how-to
contentRevision: 1
reviewedRevision: 1
verifiedAgainst: 0c9e003061a39fbf6edd78daa8351c9a4e461b69
reviewer: Claude Code (Prüfung durch Björn Schotte offen)
---

The export holds exactly the rows the list shows right now. View, filters,
search and order apply to the file too.

## Export a list

1. Open **Bestellungen** (orders), **Rechnungen** (invoices) or **Spenden**
   (donations) and choose the charity campaign.
2. Set up the list: choose a view, filter, search, sort.
3. Click **Exportieren** (export) at the top right.
4. Choose **CSV** or **Excel (XLSX)**. The browser downloads the file.

The file name names the list, the campaign and the day, for example
`rechnungen-krapfentaxi-2026-2026-11-02.xlsx`.

## Which format?

- **Excel (XLSX)**: amounts are numbers in euro format, dates are real date
  values. The header row stays in place when you scroll and has filters.
- **CSV**: for other programs. The separator is the semicolon, the file is
  UTF-8. Amounts look like `1.234,50`, dates like `26.10.2026`. A German
  Excel opens the file correctly with a double click.

## Columns

The column headers are German, as in the application.

- **Orders**: Bestellnummer (order number), Status, Herkunft (source),
  Eingang (received), Besteller (buyer), E-Mail, Rechnungsempfänger (invoice
  recipient), Lieferempfänger (delivery recipient), Straße, PLZ, Ort (street,
  postcode, town), Lieferfenster (delivery window), Positionen (lines), Boxen
  (boxes), Stück (pieces), Betrag (amount), Spende (donation),
  Rechnungsnummer, Rechnungsstatus (invoice number and status), Bezahlt
  (paid), Erfasst von (captured by), Storniert am (cancelled on). Street,
  postcode and town are the delivery address, or the billing address when
  there is no delivery address.
- **Invoices**: Rechnungsnummer, Status, Rechnungsdatum (invoice date),
  Leistungsdatum (service date), Fällig am (due), Empfänger (recipient),
  E-Mail, Netto, USt, Brutto (net, VAT, gross), Bezahlt (paid), Offen (open),
  Zahlungsreferenz (payment reference), Versendet (sent), Storniert am,
  Bestellnummer.
- **Donations**: Spendennummer (donation number), Status, Herkunft, Zugesagt
  am (pledged on), Spender (donor), E-Mail, Anschrift (address), Zugesagt
  (pledged), Eingegangen (received), Eingang am (received on),
  Zuwendungsbestätigung (donation receipt number), Storniert am,
  Bestellnummer, Erfasst von.

The status reads as in the list, for example „Überfällig“ (overdue) or
„Teilweise bezahlt“ (partly paid). Times are German time.

## Good to know

- Whoever sees a list may export it. Only campaign managers export orders.
  Invoices and donations can also be exported by people who may read the
  campaign's finances.
- When the list shows no row, **Exportieren** is greyed out.
- One export holds at most 5,000 rows.
- If the list has changed in the meantime, LeonAid says so. Reload the page
  and export again.
- The file contains personal data. Store it only where it belongs and delete
  it when you no longer need it.
- LeonAid logs every export: who, when, which list, which format and how many
  rows. The content of the file is not in the log.
- Text that a spreadsheet would read as a formula (for example a name that
  starts with `=`) stays text in the export.
