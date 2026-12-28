---
title: Listen exportieren
description: Bestellungen, Rechnungen und Spenden als CSV- oder Excel-Datei herunterladen, genau so gefiltert und sortiert wie in der Liste.
docId: DOC-P064
audience: [user]
diataxis: how-to
contentRevision: 1
reviewedRevision: 1
verifiedAgainst: 0c9e003061a39fbf6edd78daa8351c9a4e461b69
reviewer: Claude Code (Prüfung durch Björn Schotte offen)
---

Der Export enthält genau die Zeilen, die die Liste gerade zeigt. Ansicht,
Filter, Suche und Reihenfolge gelten auch für die Datei.

## Liste exportieren

1. Öffne **Bestellungen**, **Rechnungen** oder **Spenden** und wähle die
   Charity-Aktion.
2. Stelle die Liste ein: Ansicht wählen, filtern, suchen, sortieren.
3. Klicke oben rechts auf **Exportieren**.
4. Wähle **CSV** oder **Excel (XLSX)**. Der Browser lädt die Datei herunter.

Der Dateiname nennt Liste, Aktion und Tag, zum Beispiel
`rechnungen-krapfentaxi-2026-2026-11-02.xlsx`.

## Welches Format?

- **Excel (XLSX)**: Beträge sind Zahlen mit Euro-Format, Daten sind echte
  Datumswerte. Die Kopfzeile bleibt beim Scrollen stehen und hat Filter.
- **CSV**: für andere Programme. Trennzeichen ist das Semikolon, die Datei ist
  UTF-8. Beträge stehen wie `1.234,50`, Daten wie `26.10.2026`. Ein
  deutsches Excel öffnet die Datei mit Doppelklick richtig.

## Spalten

- **Bestellungen**: Bestellnummer, Status, Herkunft, Eingang, Besteller,
  E-Mail, Rechnungsempfänger, Lieferempfänger, Straße, PLZ, Ort,
  Lieferfenster, Positionen, Boxen, Stück, Betrag, Spende, Rechnungsnummer,
  Rechnungsstatus, Bezahlt, Erfasst von, Storniert am. Straße, PLZ und Ort
  sind die Lieferadresse, ohne Lieferadresse die Rechnungsadresse.
- **Rechnungen**: Rechnungsnummer, Status, Rechnungsdatum, Leistungsdatum,
  Fällig am, Empfänger, E-Mail, Netto, USt, Brutto, Bezahlt, Offen,
  Zahlungsreferenz, Versendet, Storniert am, Bestellnummer.
- **Spenden**: Spendennummer, Status, Herkunft, Zugesagt am, Spender, E-Mail,
  Anschrift, Zugesagt, Eingegangen, Eingang am, Zuwendungsbestätigung,
  Storniert am, Bestellnummer, Erfasst von.

Der Status steht so wie in der Liste, zum Beispiel „Überfällig“ oder
„Teilweise bezahlt“. Uhrzeiten sind deutsche Zeit.

## Gut zu wissen

- Exportieren darf, wer die Liste sieht. Bestellungen exportiert nur, wer die
  Aktion verwaltet. Rechnungen und Spenden exportiert auch, wer die Finanzen
  der Aktion lesen darf.
- Zeigt die Liste keine Zeile, ist **Exportieren** ausgegraut.
- Ein Export umfasst höchstens 5.000 Zeilen.
- Hat sich die Liste inzwischen geändert, meldet LeonAid das. Lade die Seite
  neu und exportiere erneut.
- Die Datei enthält personenbezogene Daten. Speichere sie nur dort, wo sie
  hingehört, und lösche sie, wenn du sie nicht mehr brauchst.
- LeonAid protokolliert jeden Export: wer, wann, welche Liste, welches Format
  und wie viele Zeilen. Inhalte der Datei stehen nicht im Protokoll.
- Text, der in einer Tabelle als Formel gelten würde (zum Beispiel ein Name,
  der mit `=` beginnt), bleibt im Export Text.
