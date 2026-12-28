---
title: Impressum und Datenschutzerklärung pflegen
description: Pflichtangaben nach § 5 DDG und die Texte der Seite /datenschutz als Entwurf anlegen, freigeben und aktivieren.
docId: DOC-P048
audience: [user]
diataxis: how-to
contentRevision: 6
reviewedRevision: 6
verifiedAgainst: 8fe6057e8a6c717cdcd73671a2706289d748fb7c
reviewer: Claude Code (Prüfung durch Björn Schotte offen)
---

**Rolle:** System-Admin. Du brauchst eine zweite Person mit Systemverwaltung:
Wer den Entwurf anlegt, darf ihn nicht selbst freigeben (Vier-Augen-Prinzip).

Impressum und Datenschutzerklärung gelten für die ganze Installation, also für
alle Aktionsseiten, Kampagnenseiten, Umfragen und Anmeldeseiten. Die Seiten
heißen immer `/impressum` und `/datenschutz`. Jede öffentliche Seite, die
Anmeldung, die Einladung und die Bestätigung einer neuen Login-E-Mail verlinken
beide im Fuß. In der Verwaltung und in der Akquise-App stehen die Links unter
deinem Namen beziehungsweise im Menü **Mehr**.

## Impressum ausfüllen

1. Öffne in der Verwaltung **Rechtliches** und wähle **Neuen Entwurf beginnen**
   (oder **Entwurf bearbeiten**, wenn schon ein Entwurf offen ist).
2. Prüfe im Bereich **Träger & Anschrift** Name, Anschrift und E-Mail. Diese
   Angaben erscheinen auch im Impressum. Wähle die **Rechtsform**, zum Beispiel
   „Eingetragener Verein (e. V.)“ oder „Nicht eingetragener Verein“. Sie
   bestimmt, ob ein Registereintrag ins Impressum gehört; LeonAid liest sie
   nicht aus dem Namen.
3. Wechsle in den Bereich **Impressum** und trage ein:
   - **Vertretungsberechtigte**: wer den Verein vertritt, mit Funktion, zum
     Beispiel der Vorstand nach § 26 BGB. Pflichtfeld.
   - **Telefon**: der zweite schnelle Kontaktweg neben der E-Mail-Adresse.
     Pflichtfeld.
   - **E-Mail im Impressum**: nur ausfüllen, wenn das Impressum eine andere
     Adresse nennen soll als die Rechnungen, zum Beispiel die der Vorsitzenden.
     Bleibt das Feld leer, zeigt das Impressum die E-Mail aus **Träger &
     Anschrift**. Rechnungen, Mails an Besteller und das Bestellformular nennen
     immer diese.
   - **Registergericht** und **Registernummer**: der Registereintrag, den die
     gewählte Rechtsform verlangt, zum Beispiel „Amtsgericht Augsburg“ und „VR 1234“
     beim eingetragenen Verein, „HRB 5678“ bei einer GmbH oder gGmbH, „GnR 12“
     bei einer Genossenschaft. Beide Felder gehören zusammen. Das Impressum
     nennt das Register nach dem Kürzel der Nummer.
   - **Umsatzsteuer-ID**: wenn der Verein eine hat. Steht unter
     **Steuerkennung** eine Umsatzsteuer-ID, ist das Feld Pflicht.
   - **Inhaltlich verantwortlich** und **Anschrift der verantwortlichen
     Person**: für redaktionelle Inhalte wie Kampagnenseiten und Neuigkeiten
     (§ 18 Abs. 2 MStV). Beide Felder gehören zusammen.
4. Wähle **Als Entwurf speichern**. Gespeichert wird immer der ganze Entwurf
   mit allen Bereichen.

## Datenschutzerklärung ausfüllen

1. Wechsle im Entwurf in den Bereich **Datenschutzerklärung**.
2. Beim ersten Entwurf stehen in **Datenschutzerklärung** und
   **Datenschutzhinweis für Mitglieder** Vorlagen. Sie beschreiben nur, was
   LeonAid selbst tut. Alles in doppelten eckigen Klammern `[[ … ]]` muss der
   Verein ergänzen oder löschen, zum Beispiel Rechtsgrundlagen, Dienstleister
   und die zuständige Aufsichtsbehörde.
3. Der **Datenschutzhinweis für Mitglieder** enthält den Abschnitt
   „Speicherung auf deinem Gerät“: welche Daten die Akquise-App für die
   Erfassung ohne Netz auf dem Gerät speichert (eine Kurzform der eigenen
   Anmeldung mit Name, Aktionen und Rollen, eigene Sponsoren mit
   Ansprechperson, Telefonnummer und E-Mail-Adresse sowie noch nicht gesendete
   Einträge, bei Bestellungen mit Rechnungs- und Lieferadresse), dass sie nur
   auf diesem Gerät und verschlüsselt liegen, dass nicht gesendete Einträge
   nach 14 Tagen ablaufen und dass Abmelden in einer der beiden Apps oder die
   Anmeldung einer anderen Person alles löscht. Er beschreibt die
   Offline-Erfassung der Akquise-App. Behalte ihn nur, wenn die
   Offline-Erfassung aktiv ist, sonst lösche den ganzen Abschnitt. Die
   Vorlage markiert das mit einem `[[ … ]]`-Hinweis, den LeonAid bis zum
   Entfernen als offenen Platzhalter meldet. Die System-Administration schaltet das
   Feature-Flag **Offline-Erfassung in der Akquise-App** erst ein, wenn ein
   Hinweis mit diesem Abschnitt aktiv ist. Den Text hat Claude Code
   vorgeschlagen; er braucht wie jede Fassung die Freigabe im
   Vier-Augen-Ablauf (Prüfung durch Björn Schotte offen).
   Der Hinweis enthält außerdem den Abschnitt „Benachrichtigungen auf deinem
   Gerät“: dass LeonAid je Gerät die Adresse beim Benachrichtigungsdienst
   des Browsers oder Betriebssystems (Google, Apple, Mozilla oder Microsoft)
   und zwei Schlüssel speichert, dass die Hinweise
   verschlüsselt sind und keine Namen, Adressen oder Beträge enthalten, dass
   die Einwilligung die Rechtsgrundlage ist und dass Ausschalten, Abmelden
   oder eine ungültige Adresse sie löscht. Behalte ihn nur, wenn
   Benachrichtigungen aktiv sind; auch er trägt einen `[[ … ]]`-Hinweis. Die
   System-Administration schaltet das Feature-Flag **Benachrichtigungen in
   der Akquise-App** erst ein, wenn ein Hinweis mit diesem Abschnitt aktiv
   ist. Auch diesen Text hat Claude Code vorgeschlagen (rechtliche Prüfung
   offen).
4. Format: Trenne Absätze durch eine Leerzeile. `## ` am Zeilenanfang beginnt
   eine Überschrift, `- ` einen Listenpunkt.
5. Wähle **Als Entwurf speichern**.

Die Seite `/datenschutz` zeigt außerdem den Verantwortlichen und den
Datenschutz-Kontakt, den Datenschutzhinweis des Bestellformulars mit seiner
Rechtsgrundlage (Abschnitt „Bestellungen über Aktionsseiten“) und den
Mitgliederhinweis (Abschnitt „Für Mitglieder“). Der kurze Hinweis direkt am
Bestellformular bleibt und verlinkt auf die vollständige Seite.

## Empfangende Körperschaft für Spenden

Der Bereich **Spenden** beschreibt die Körperschaft, die Spenden empfängt.
Sie darf eine andere juristische Person sein als der Rechnungssteller, oft
der Förderverein. Spendenzusage und Zuwendungsbestätigung zeigen ihre
Angaben. Der Bereich ist freiwillig: Ein Club ohne Spenden lässt
**Der Club nimmt Spenden entgegen** ausgeschaltet. Ohne diesen Bereich kann
in keiner Aktion eine Spende erfasst werden.

1. Schalte **Der Club nimmt Spenden entgegen** ein.
2. **Empfangende Körperschaft:** Name, Rechtsform und Anschrift.
3. **Finanzamt und Bescheid:** Finanzamt, Steuernummer, Art und Datum des
   Bescheids. Bei **Freistellungsbescheid** und **Anlage zum
   Körperschaftsteuerbescheid** gehört der Veranlagungszeitraum dazu, bei
   **Feststellungsbescheid nach § 60a AO** nicht.
4. **Begünstigte Zwecke:** wörtlich wie im Bescheid.
5. **Spendenkonto:** Kontoinhaber, IBAN und BIC. Es darf ein anderes Konto
   sein als das der Rechnungen.
6. **Unterschrift:** Name und Funktion der unterzeichnenden Person und die
   Art der Unterschrift. **maschinell** gilt nur, wenn die Körperschaft das
   Verfahren ihrem Finanzamt angezeigt hat; trage dann das Datum der Anzeige
   ein.
7. **Nummernkreise:** je ein Präfix für Spendenzusagen und für
   Zuwendungsbestätigungen. Beide müssen sich voneinander und vom
   Rechnungspräfix unterscheiden.
8. **Textbausteine:** der Text der Spendenzusage und der Haftungshinweis der
   Zuwendungsbestätigung. **Vorschlag einsetzen** füllt einen Vorschlag ein.
   Er ist rechtlich noch nicht geprüft: Lass ihn von eurer Steuerberatung
   lesen und vergleiche den Haftungshinweis mit dem aktuellen amtlichen
   Muster.

Bereits erfasste Spenden behalten die Angaben der Version, die beim Erfassen
galt.

## Logos für Rechnungen und Spendenbelege

Zwei Logos sind möglich, beide freiwillig:

- **Logo des Vereins** im Bereich **Träger & Anschrift**: oben auf
  Rechnungen, Stornorechnungen, Spendenzusagen und Zuwendungsbestätigungen.
  Ohne Logo zeigen Rechnungen wie bisher die LeonAid-Marke.
- **Logo des Zuwendungsempfängers** im Bereich **Spenden**: auf
  Spendenzusagen oben rechts und auf Zuwendungsbestätigungen oben in der
  Mitte.

1. Wähle **Neuen Entwurf beginnen** und öffne den Bereich.
2. Wähle beim Logo eine Datei. Erlaubt sind PNG und JPEG bis 2 MiB und
   4000 × 4000 Pixel. LeonAid entfernt beim Hochladen Metadaten wie
   Kameradaten, Autor oder Vorschaubilder und zeigt eine Vorschau.
3. Ein JPEG, das nur per Kameradaten gedreht ist, wird abgelehnt: Speichere
   es gerade gedreht und lade es erneut hoch. CMYK-JPEGs werden ebenfalls
   abgelehnt; speichere das Logo als RGB oder PNG.
4. **Logo entfernen** nimmt das Logo aus dem Entwurf.
5. Speichere den Entwurf. Ein neues Logo gilt wie jede andere Änderung erst
   nach Freigabe durch eine zweite Person und Aktivierung.

Auf dem Papier ist ein Logo etwa 2 cm hoch und behält sein Seitenverhältnis;
ein sehr breites Logo wird durch die Breite begrenzt. Jedes Dokument merkt sich beim
Ausstellen, welches Logo galt. Ein später geändertes Logo ändert keine
bereits ausgestellte Rechnung und keinen bereits ausgestellten Spendenbeleg.

## Freigeben und aktivieren

1. Eine zweite Person mit Systemverwaltung öffnet **Rechtliches**, prüft die
   Änderungen, trägt eine **Nachweis-ID der Freigabe** ein und wählt
   **Entwurf freigeben**.
2. Danach wählt eine der beiden Personen **Version … aktivieren** und
   bestätigt mit **Jetzt aktivieren**.
3. Nach spätestens einer Minute zeigen `/impressum` und `/datenschutz` die neue
   Version.

## Bestellformular freischalten

Das Bestellformular einer neuen Aktion ist zunächst geschlossen. Die
Aktionsseite zeigt dann „Aktuell ist für diese Aktion kein Bestellformular
freigeschaltet.“

1. Öffne die Aktion, wähle **Bearbeiten** und gehe zum Bereich
   **Bestellformular**.
2. Schalte **Öffentliche Bestellungen annehmen** ein. Der Schalter gilt sofort.

Die Aktions- und Kampagnenseite zeigen das Formular, solange die Aktion
veröffentlicht ist, ein Angebot hat und eine Version von **Rechtliches** aktiv
ist. Ausgeschaltet nimmt die Seite keine neuen Bestellungen an. Bestellungen,
die Mitglieder erfassen, bleiben möglich.

## Vor dem Livegang prüfen

Für vollständige und richtige Rechtstexte ist der Verein verantwortlich.
LeonAid sperrt deshalb nichts, sondern nennt im Entwurf unter **Vor dem
Livegang prüfen**, was nach den üblichen Pflichten fehlt. Du kannst die
Version trotzdem aktivieren, etwa mit einer vorläufigen Telefonnummer, und
sie später ergänzen. Prüfe vor dem Livegang:

- **Im Impressum fehlen die vertretungsberechtigten Personen** oder **fehlt
  die Telefonnummer** (§ 5 Abs. 1 Nr. 1 und 2 DDG): Bereich **Impressum**
  ergänzen.
- **Die Rechtsform des Trägers ist nicht gewählt**: Wähle sie im Bereich
  **Träger & Anschrift**. Versionen von vor dem Update haben sie nur, wenn der
  Name „e. V.“ enthielt.
- **Im Impressum fehlt der Registereintrag** (§ 5 Abs. 1 Nr. 4 DDG): Die
  gewählte Rechtsform hat ein Register (e. V., GmbH, gGmbH, eG). Trage
  Registergericht und Registernummer ein. Ein nicht eingetragener Verein, eine
  Stiftung und „Sonstige“ brauchen keinen Eintrag.
- **Die Steuerkennung ist eine Umsatzsteuer-ID; sie gehört auch ins
  Impressum** (§ 5 Abs. 1 Nr. 6 DDG): Trage sie unter **Umsatzsteuer-ID** ein.
- **Die Datenschutzerklärung fehlt** oder **Der Datenschutzhinweis für
  Mitglieder fehlt** (Art. 13 DSGVO): Text im Bereich **Datenschutzerklärung**
  eintragen.
- **Ein Text enthält noch offene Vorlagen-Platzhalter**: Alle Stellen mit
  `[[ … ]]` ergänzen oder löschen.
- **Produktive Angaben enthalten noch Test- oder Platzhalterwerte**: Angaben
  wie `example.org` oder `.invalid` ersetzen.
- **Die E-Rechnungs-Pflicht ist noch nicht entschieden**: Entscheidung im
  Bereich **E-Rechnung** eintragen.

Nur eine Angabe sperrt die Aktivierung: **E-Rechnungen sind erforderlich**.
Das kann LeonAid nicht leisten.

## Nach einem Update

Kommen neue Pflichtangaben hinzu, oder wurde eine Version mit Hinweisen
aktiviert, zeigt **Rechtliches** oben **Die aktive Version … ist
unvollständig** mit den fehlenden Punkten. Zum Ergänzen legst du einen neuen
Entwurf an, lässt ihn freigeben und aktivierst ihn. Felder, die eine ältere geöffnete
Verwaltungsseite nicht kennt, übernimmt LeonAid beim Speichern aus der
vorigen Version.
