---
title: Rollen und Zugriffsbereiche
description: Referenz der implementierten globalen und aktionsbezogenen LeonAid-Rollen.
docId: DOC-P016
audience: [user]
diataxis: reference
contentRevision: 8
reviewedRevision: 8
verifiedAgainst: f9a96438a29c73b108ce0ea7915ec7b292f80493
reviewer: Claude Code (Prüfung durch Björn Schotte offen)
---

| Rolle                                          | Bereich                    | Darf im aktuellen Stand                                                                                                                                                                                                                                                                                                                                                                                   |
| ---------------------------------------------- | -------------------------- | --------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| `system_admin`                                 | global                     | Benutzer, globale Rollen, Integrationen, Datenschutz- und Betriebsfunktionen verwalten; dazu jede Aktion wie ein Charity-Admin: **Bestellungen**, **Akquise**, **Auslieferung**, **Rechnungen**, **Spenden**                                                                                                                                                                                              |
| `finance_reader`                               | global oder Aktion         | Rechnungen, PDFs, Versand, Zahlungen und offene Posten lesen                                                                                                                                                                                                                                                                                                                                              |
| `finance_manager` (UI: **Finanzen verwalten**) | global                     | in jeder Aktion alle Finanzaktionen wie ein Charity-Admin: Rechnungen freigeben, versenden und stornieren, Zahlungen und Erstattungen buchen, Spenden erfassen und Zuwendungsbestätigungen ausstellen und versenden, Bestellungen stornieren. **Bestellungen** nur zum Lesen, Exportieren, Freigeben und Stornieren; Bestellungen bearbeiten, Mitglieder und die Aktion selbst bleiben beim Charity-Admin |
| `privacy_officer` (UI: **Datenschutz**)        | global                     | auf der Seite **Datenschutz** Nachweise suchen, die Datenauskunft exportieren, Einwilligungen widerrufen und operative Daten anonymisieren; sonst keine Verwaltungsrechte                                                                                                                                                                                                                                 |
| `charity_admin`                                | eine Aktion                | Aktion, Mitglieder, Bestellungen, Rechnungen und Finanzaktionen dieser Aktion verwalten. Mit Flag `delivery.tours`: **Touren planen**                                                                                                                                                                                                                                                                     |
| `acquirer`                                     | eine Aktion                | zugeordnete Sponsoren, Aktivitäten und Bestellungen bearbeiten                                                                                                                                                                                                                                                                                                                                            |
| `driver` (UI: **Ausfahrer**)                   | Aktion mit Lieferfähigkeit | in der App **Auslieferung** nur die eigenen zugewiesenen Lieferungen mit Adresse und Kontakt, ohne Beträge, sehen und abhaken, solange das Fenster offen ist. Mit Flag `delivery.tours`: **Meine Tour** (Tab **Tour**)                                                                                                                                                                                    |

Eine Person kann mehrere Rollen besitzen. Aktionsrollen gelten nur für die
angegebene Charity-Aktion. Ein Charity-Admin erhält dadurch keine Rechte auf
andere Aktionen und keine globale Rolle. Ein Akquisiteur sieht keine
Rechnungen. Die Oberfläche blendet unzulässige Aktionen aus; der Server prüft
dieselben Grenzen bei jedem Request.

Ein Konto kann globale und Aktionsrollen zugleich halten, zum Beispiel
`finance_manager` und `privacy_officer` clubweit sowie `charity_admin` und
`acquirer` in einer Aktion. Jede Rolle wird einzeln vergeben und entzogen.

Globale Rollen vergibt nur ein System-Admin. Ein Charity-Admin darf
Aktionsrollen nur in selbst verwalteten Aktionen ändern. Änderungen wirken ab
dem nächsten Request und benötigen für kritische Verwaltungsaktionen eine
frisch bestätigte Anmeldung.

## Änderungsverlauf und Sperren

In der Verwaltung unter **Mitglieder** sieht ein System-Admin bei jedem Konto
den **Änderungsverlauf**: wer wann den Status, eine Rolle oder die
Anmeldeadresse geändert hat. Andere Rollen sehen ihn nicht.

Beim Sperren und Archivieren wählt der System-Admin einen **Grund**: **Eigener
Wunsch**, **Nicht mehr im Club**, **Gerät verloren**, **Verdacht auf
Missbrauch** oder **Anderer Grund**. Grund und Zeitpunkt stehen danach beim
Status.

## Startbereich nach der Anmeldung

Nach der Anmeldung öffnet LeonAid den Bereich, der zu deinen Rollen passt.
Mit eigenem Verwaltungshost (`app.<domain>`) gilt das auch, wenn du nur die
Adresse eingibst:

| Rollen                                    | Startbereich                                                        |
| ----------------------------------------- | ------------------------------------------------------------------- |
| eine Akquise-Rolle (auch neben anderen)   | Akquise-App                                                         |
| `system_admin`                            | Verwaltung, Seite **System**                                        |
| `charity_admin`                           | Verwaltung, Übersicht. Mit Flag `delivery.tours`: **Touren planen** |
| Finanzrollen                              | Verwaltung, **Rechnungen**                                          |
| `privacy_officer`                         | Verwaltung, **Datenschutz**                                         |
| nur Ausfahrer oder keine Verwaltungsrolle | Akquise-App                                                         |

Hast du Rollen für beide Bereiche, wechselst du mit **Akquise-App** in der
Leiste der Verwaltung oder mit **Zur Verwaltung** unter **Mehr** in der App.
In der Befehlspalette der Verwaltung wählst du **Verwaltung als Startbereich
verwenden**, in der App unter **Mehr** **Akquise-App als Startbereich
verwenden**. LeonAid merkt sich die Wahl, solange du eine Rolle für diesen
Bereich hast. Nach einer Wahl bieten dir beide Stellen auch
**Standard-Startbereich verwenden** an: Die Wahl entfällt, und die Tabelle
oben gilt wieder. Öffnest du einen Link auf eine bestimmte Seite, landest du nach der
Anmeldung genau dort.
