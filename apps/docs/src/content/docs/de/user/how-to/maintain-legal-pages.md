---
title: Impressum und Datenschutzerklärung pflegen
description: Pflichtangaben nach § 5 DDG und die Texte der Seite /datenschutz als Entwurf anlegen, prüfen und aktivieren.
docId: DOC-P048
audience: [user]
diataxis: how-to
contentRevision: 10
reviewedRevision: 10
verifiedAgainst: b2447d8d22403cd7f74ea8d6e5256000cdc57244
reviewer: Björn Schotte
---

**Rolle:** System-Admin. Du kannst einen Entwurf allein anlegen, prüfen und
aktivieren. LeonAid protokolliert, wer den Entwurf gespeichert, freigegeben und
aktiviert hat.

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
   Ansprechperson, Telefonnummer und E-Mail-Adresse, noch nicht gesendete
   Einträge, bei Bestellungen mit Rechnungs- und Lieferadresse, sowie bei
   Fahrern die eigene Tour), dass sie nur auf diesem Gerät und verschlüsselt
   liegen, dass nicht gesendete Einträge nach 14 Tagen ablaufen und dass Abmelden in einer der beiden Apps oder die
   Anmeldung einer anderen Person alles löscht. Zur Tour nennt er je Stopp
   Name des Bestellers, Lieferadresse, Kontakt für die Lieferung, Hinweis für
   den Fahrer, Mengen und Kartenposition, dazu noch nicht gesendete Haken und
   die eigene Reihenfolge. Die App löscht die Stopps, wenn das Lieferfenster
   geschlossen ist, spätestens 12 Stunden nach seinem Ende; ist sie dann nicht
   geöffnet, beim nächsten Öffnen. Endet die Sitzung, löscht sie die Tour
   ebenfalls. Der Abschnitt beschreibt die Offline-Erfassung der Akquise-App.
   Behalte ihn nur, wenn die Offline-Erfassung aktiv ist, sonst lösche den ganzen Abschnitt. Die
   Vorlage markiert das mit einem `[[ … ]]`-Hinweis, den LeonAid bis zum
   Entfernen als offenen Platzhalter meldet. Die System-Administration schaltet das
   Feature-Flag **Offline-Erfassung in der Akquise-App** erst ein, wenn ein
   Hinweis mit diesem Abschnitt aktiv ist. Den Text hat Björn Schotte
   rechtlich geprüft und freigegeben; wie jede Fassung gilt er erst nach
   **Prüfen und aktivieren**.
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
   ist. Auch diesen Text hat Björn Schotte rechtlich geprüft und
   freigegeben.
4. Nutzt der Club Touren (siehe
   [Lieferrouten planen](/de/user/how-to/plan-delivery-tours/)), behalte zwei weitere
   Abschnitte, sonst lösche sie. Beide tragen einen `[[ … ]]`-Hinweis:
   - „Karte in der Auslieferung“ im **Datenschutzhinweis für Mitglieder**: Die
     Karte lädt Kartenkacheln von OpenStreetMap. Der Anbieter erfährt dabei die
     IP-Adresse und den angezeigten Kartenausschnitt.
   - „Planung der Lieferung“ in der **Datenschutzerklärung**: Die Lieferadresse
     geht ohne Namen, Kontaktdaten und Bestelldaten an den Dienst Nominatim von
     OpenStreetMap, der sie in Koordinaten umwandelt.

   Die System-Administration schaltet das Feature-Flag **Touren für Fahrer**
   erst ein, wenn eine Version mit beiden Abschnitten aktiv ist. Ist auch die
   Offline-Erfassung an, muss „Speicherung auf deinem Gerät“ die Tour nennen.
   Ein Hinweis aus einer Vorlage von vor 2027 sagt noch, dass keine Daten der
   Auslieferung auf dem Gerät liegen: Nimm dort die eigene Tour aus und ergänze
   ihre Daten und ihre Löschung wie in Schritt 3 beschrieben. Björn Schotte hat
   die Texte zu den Touren freigegeben.
5. Nennt der Hinweis direkt am Bestellformular die Empfänger der Daten, ergänze
   dort den Kartendienst, sobald der Club Touren nutzt. Den Text pflegst du im
   Bereich **Datenschutz** unter **Datenschutzhinweis im Bestellformular**. Trage
   bei jeder Änderung auch eine neue **Textversion** ein. Wer das Formular
   vorher geöffnet hat, muss die Seite vor dem Absenden neu laden.
6. Format: Trenne Absätze durch eine Leerzeile. `## ` am Zeilenanfang beginnt
   eine Überschrift, `- ` einen Listenpunkt.
7. Wähle **Als Entwurf speichern**.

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
2. **Empfangende Körperschaft:** Name, Rechtsform und Anschrift. Der
   **Zusatz zur Bezeichnung** ist freiwillig, höchstens 200 Zeichen, zum
   Beispiel „das Hilfswerk des Lions Clubs Musterstadt“. Er steht auf
   Spendenzusage und Zuwendungsbestätigung in einer eigenen Zeile unter dem
   Namen. Der Name selbst bleibt unverändert: Er ist der steuerlich
   maßgebliche Name laut Bescheid. Leer bedeutet: keine Zeile.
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
   nach **Prüfen und aktivieren**.

Auf dem Papier ist ein Logo etwa 2 cm hoch und behält sein Seitenverhältnis;
ein sehr breites Logo wird durch die Breite begrenzt. Jedes Dokument merkt sich beim
Ausstellen, welches Logo galt. Ein später geändertes Logo ändert keine
bereits ausgestellte Rechnung und keinen bereits ausgestellten Spendenbeleg.

## Prüfen und aktivieren

1. Öffne **Rechtliches** und prüfe in jedem geänderten Bereich die
   Änderungen des Entwurfs. **Geänderte Bereiche** nennt sie.
2. Wähle **Prüfen und aktivieren** und bestätige im Dialog mit **Prüfen und
   aktivieren**. LeonAid gibt den Entwurf frei, vergibt die Nachweis-ID
   `EVID-LEG-<Version>-<Datum>` und aktiviert die Version.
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
Entwurf an, prüfst ihn und aktivierst ihn. Felder, die eine ältere geöffnete
Verwaltungsseite nicht kennt, übernimmt LeonAid beim Speichern aus der
vorigen Version.
