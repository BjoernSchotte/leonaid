---
title: Spende erfassen
description: Eine Spende erfassen, die Spendenzusage senden, den Zahlungseingang buchen oder zurücknehmen und eine Spende stornieren.
docId: DOC-P059
audience: [user]
diataxis: how-to
contentRevision: 6
reviewedRevision: 6
verifiedAgainst: 72903f3588ebd53cefcd8949f19891c8ab4baa4d
reviewer: Claude Code (Prüfung durch Björn Schotte offen)
---

**Rolle:** Charity-Admin der betroffenen Aktion oder globaler
`finance_manager`. Senden kann nur der Charity-Admin der Aktion.
`finance_reader` sieht Spenden, Zahlungen und Spendenzusagen, kann aber nichts
ändern.

Eine Spende hat keine Gegenleistung. Sie bekommt deshalb keine Rechnung,
sondern eine **Spendenzusage**: ein PDF mit Betrag, Spendenkonto und der
Nummer der Spende als Verwendungszweck. Nach dem Zahlungseingang stellst du
die Zuwendungsbestätigung für die Steuererklärung aus (siehe
[Zuwendungsbestätigung ausstellen](/de/user/how-to/issue-donation-receipt/)).

## Voraussetzungen

- Die Aktion hat die Fähigkeit **Spenden**. Sie wird beim Anlegen der Aktion
  gewählt und lässt sich ändern, solange die Aktion im Entwurf oder in der
  Planung ist.
- Unter **Rechtliches** ist der Teil **Spenden** ausgefüllt und aktiv
  (siehe
  [Impressum und Datenschutzerklärung pflegen](/de/user/how-to/maintain-legal-pages/#empfangende-körperschaft-für-spenden)).
  Er nennt die Körperschaft, die Spenden empfängt. Fehlt er, zeigt die Seite
  **Spenden** einen Hinweis, und es lässt sich keine Spende erfassen.

Der Eintrag **Spenden** erscheint in der Navigation unter **Arbeit**, sobald
du die Finanzen mindestens einer Aktion mit dieser Fähigkeit lesen oder
verwalten darfst.

## Spende erfassen

1. Öffne im Backoffice **Spenden** und wähle oben die Aktion.
2. Wähle **Spende erfassen**.
3. Hat die Aktion Sponsoren aus der Akquise und leitest du sie, kannst du
   unter **Spender im CRM suchen** einen Sponsor dieser Aktion nach Name oder
   Ort suchen und mit **Übernehmen** wählen. Name, Postleitzahl, Ort und
   E-Mail sind dann ausgefüllt, und die Spende ist mit dem CRM-Kontakt
   verknüpft. Die Straße trägst du selbst ein.
4. Trage **Name des Spenders**, **Straße und Hausnummer**, **Postleitzahl**
   und **Ort** ein oder prüfe sie. Schreibe den Namen so, wie er später auf der
   Zuwendungsbestätigung stehen soll.
5. Trage die **E-Mail** ein, wenn du die Spendenzusage per E-Mail senden
   willst. Das Feld ist freiwillig.
6. Trage den **Betrag in €** ein, von 1,00 € bis 1.000.000,00 €. Das ist der
   zugesagte Betrag.
7. Bestätige mit **Spende erfassen**. Weil dabei ein Beleg entsteht,
   bestätigst du deine Anmeldung gegebenenfalls erneut.

Die Spende erhält sofort eine Nummer aus dem Nummernkreis der Spendenzusagen,
zum Beispiel **SP26-0007**. Der Nummernkreis gilt für die ganze Installation.
Name, Adresse und Betrag lassen sich danach nicht mehr ändern. Bei einem
Fehler stornierst du die Spende und erfasst sie neu.

## Spende mit einer Bestellung

Eine Aktion kann im Bestellformular eine freiwillige Zusatzspende anbieten.

- **Einschalten:** Öffne die Aktion und schalte im Bereich **Zusatzspende im
  Bestellformular** die Option **Zusatzspende im Bestellformular anbieten**
  ein. Das geht auch bei einer laufenden Aktion. Die Aktion braucht dafür die
  Fähigkeit **Spenden**, und unter **Rechtliches** muss der Teil **Spenden**
  aktiv sein; sonst zeigt kein Formular das Feld. Aktionen aus der Vorlage
  **Krapfentaxi** ab Version 3 haben beides bereits.
- **Öffentliches Formular:** Besteller tragen unter **Zusätzlich spenden**
  einen Betrag von 1,00 € bis 10.000,00 € ein. Die Spende entsteht sofort mit
  eigener Nummer, und die Spendenzusage geht von selbst per E-Mail an den
  Besteller.
- **Erfassung durch Mitglieder:** Im Backoffice und in der Akquise-App steht
  das Feld **Zusatzspende in €**. Bei einem Entwurf merkt sich LeonAid nur
  den Betrag; die Spende entsteht, wenn die Bestellung verbindlich wird. Die
  Spendenzusage sendest du dann selbst.
- **Spender** ist immer der Rechnungsempfänger der Bestellung. Eine
  Bestellung mit Spende braucht deshalb einen vollständigen
  Rechnungsempfänger.
- Die Spende gehört nicht zum Bestellwert und steht nicht auf der Rechnung.
  Die Bestellung zeigt sie mit Nummer und Status und verlinkt sie.
- Wird die Bestellung storniert, wird eine unbezahlte Spende mit storniert,
  wenn du das Häkchen im Dialog lässt (siehe
  [Bestellung stornieren](/de/user/how-to/cancel-order/)).

## Spendenzusage ansehen und senden

Öffne die Spende in der Liste. Der Abschnitt **Spendenzusage** zeigt Nummer
und Datum. Das PDF wird kurz nach dem Erfassen erzeugt und lässt sich dann
ansehen und herunterladen. Es steht außerdem unter **Rechnungen** in der
Ansicht **Dokumente**.

Die Spendenzusage zeigt Name, Anschrift, Finanzamt, Steuernummer und Konto
der empfangenden Körperschaft, nicht die des Rechnungsausstellers. Ein
hinterlegter **Zusatz zur Bezeichnung** steht im Block **Empfänger der
Spende** unter dem Namen. Sie ist keine Rechnung und enthält keine
Steuerzeilen.

Sind unter **Rechtliches** Logos hinterlegt, steht das **Logo des Vereins**
oben links und das **Logo des Zuwendungsempfängers** oben rechts.

Im Abschnitt **Überweisung** steht ein **GiroCode**: ein QR-Code nach dem
europäischen Standard für Überweisungen (EPC). Der Spender scannt ihn mit
seiner Banking-App, und die Überweisung ist ausgefüllt: Empfänger, IBAN,
BIC, Betrag und der Verwendungszweck **Spende** mit der Nummer, zum Beispiel
**Spende SP26-0007**. Daneben stehen dieselben Angaben zum Abtippen. Der Code
wird beim Erfassen festgelegt und ändert sich nicht, auch wenn später ein
anderes Spendenkonto eingetragen wird. Spendenzusagen von vor dieser Version
haben keinen GiroCode und bleiben unverändert.

Wähle im Bereich **Versand der Spendenzusage** die Schaltfläche
**Spendenzusage senden**, sobald das PDF bereitsteht. Die E-Mail geht mit dem
PDF im Anhang an die E-Mail-Adresse des Spenders. Der Bereich zeigt danach,
ob die E-Mail zugestellt wurde. Ein fehlgeschlagener Versand lässt sich dort
erneut starten. Mit **Erneut senden** schickst du dieselbe Spendenzusage
bewusst noch einmal.

Ist keine E-Mail-Adresse gespeichert, kann LeonAid die Spendenzusage nicht
senden: Lade das PDF herunter und gib es auf anderem Weg weiter.

## Zahlung erfassen

1. Öffne die Spende und wähle **Zahlung erfassen**.
2. Prüfe den **eingegangenen Betrag**. Vorbelegt ist der zugesagte Betrag.
   Ist mehr oder weniger angekommen, trage ein, was angekommen ist.
3. Trage das **Eingangsdatum** ein: den Tag, an dem das Geld eingegangen ist.
   Er steht später auf der Zuwendungsbestätigung. Er darf vor dem Tag der
   Zusage liegen, wenn das Geld schon vorher da war, aber nicht in der
   Zukunft.
4. Bestätige mit **Zahlung erfassen**.

Die Spende ist danach **Bezahlt**. Es zählt der eingegangene Betrag, nicht
die Zusage. Der Detailbereich nennt den Unterschied.

Eine Spende hat genau eine Zahlung. Zahlt ein Spender in zwei Teilen, erfasst
du den zweiten Teil als eigene Spende.

## Zahlung zurücknehmen

Hast du eine Zahlung der falschen Spende zugeordnet, wähle im Abschnitt
**Zahlung** die Schaltfläche **Zahlung zurücknehmen** und trage den **Grund
der Rücknahme** ein, mindestens acht Zeichen. Die Spende ist danach wieder
**Offen**. Unter **Zurückgenommene Zahlungen** bleibt sichtbar, was erfasst
war, wer es erfasst und wer es zurückgenommen hat.

Gibt es zu der Zahlung eine gültige Zuwendungsbestätigung, erklärst du zuerst
diese für ungültig.

## Spende stornieren

Nur eine Spende ohne erfasste Zahlung lässt sich stornieren. Wähle **Spende
stornieren** und trage den **Grund der Stornierung** ein. Die Spende bleibt
mit Nummer, Daten und Spendenzusage erhalten, zählt aber nicht mehr zu den
offenen Zusagen. Ein Storno lässt sich nicht zurücknehmen.

Bei einer bezahlten Spende nimmst du zuerst die Zahlung zurück.

## Summen

Die Seite **Spenden** zeigt oben **Eingegangen** und **Zugesagt, noch offen**
für die gewählte Aktion. Die Übersicht der Aktion nennt beide Summen unter
**Weitere Kennzahlen**.

## Datenschutz

Spenden und ihre Dokumente sind steuerliche Nachweise. Eine
Datenschutz-Löschung nennt die Spenden der Person, lässt sie aber wie
ausgestellte Rechnungen für die freigegebene Aufbewahrungsfrist unverändert.
