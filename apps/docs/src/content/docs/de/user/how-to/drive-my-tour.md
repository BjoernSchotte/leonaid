---
title: Meine Tour fahren
description: Die Lieferstopps in der App abarbeiten, Lieferungen abhaken, Stopps umsortieren und offline weiterarbeiten.
docId: DOC-P052
audience: [user]
diataxis: how-to
contentRevision: 3
reviewedRevision: 3
verifiedAgainst: a04dd7831f24fbdbe4d711dbe2addab1e490b78d
reviewer: Claude Code (Prüfung durch Björn Schotte offen)
---

**Rolle:** Ausfahrer. Der Tab **Tour** in der App (Menüeintrag **Meine Tour**) erscheint nur,
wenn das Feature-Flag `delivery.tours` an ist. Ohne Flag nutze
**Auslieferung** (siehe
[Auslieferung abhaken](/de/user/how-to/work-delivery-board/)).

## Tour abarbeiten

1. Öffne **Tour**. Du siehst nur deine eigenen Stopps des Liefertags, mit
   Adresse, Kontakt und Menge, ohne Beträge.
2. Der feste Block **Nächster Stopp** unten zeigt den nächsten offenen Stopp.
   Er hat **Zugestellt** und **Nicht da**.
3. **Karte** oben zeigt deine Stopps auf einer großen Karte. Der nächste Stopp
   mit Adresse und **Zugestellt** bleibt darunter stehen. Schließt du ihn, holt
   ihn der Knopf **Nächster Stopp** zurück. Eingeklappt zeigt er nur Name,
   Menge und **Zugestellt**. In der Liste öffnet ein Link am Kartenbild den Ort
   in OpenStreetMap.
4. Ein **Hinweis für den Fahrer** vom Kunden steht im Block „Nächster Stopp“
   und in der Stoppzeile.

Zugestellte Stopps bleiben an ihrem Platz, grau dargestellt. Klappe einen auf,
um ihn wieder zu sehen.

## Zu einem Stopp navigieren

Wähle im ausgeklappten Block **Nächster Stopp** **In Karten öffnen** und
tippe auf **Apple Karten**, **Google Maps** oder die dritte Wahl: auf
Android **Andere Karten-App** (das Gerät fragt nach der App, etwa OsmAnd oder
Waze), auf anderen Geräten **OpenStreetMap** im Browser. Du kannst auch einen anderen
offenen Stopp in der Liste oder über seinen Karten-Pin öffnen. Die Auswahl
erscheint nur bei nutzbarem Ziel und nicht in geschlossenen Lieferfenstern.

Erst beim Tippen auf einen Anbieter öffnet sich die Karten-App oder eine
Routenvorschau. LeonAid übergibt nur den Pin oder ersatzweise die postalische
Adresse dieses Stopps; den Startpunkt bestimmt der Kartenanbieter. Falls Apple
Karten auf deinem Gerät nicht verfügbar ist, nutze eine der anderen Wahlen.

## Umsortieren

Ziehe einen Stopp am Griff. LeonAid speichert beim Ablegen und zeigt
**Rückgängig**. Um zur Reihenfolge der Planung zurückzukehren, wähle **Geplante
Reihenfolge wiederherstellen** im ⋮-Menü.

## Offline

Offline (Feature-Flag `pwa.offline_queue` ebenfalls an): Die App hält deine
Tour zwischengespeichert und zeigt **Offline – Stand HH:MM**. Offline speichert
LeonAid Zustellungen und deine Reihenfolge auf dem Gerät und sendet sie, sobald
du online bist; hat die Planung inzwischen geändert, steht der Eintrag unter
„Du“ als „Vom Planer geändert“ oder „Fenster geschlossen“.

Die zwischengespeicherte Tour wird entfernt, wenn das Fenster geschlossen
wird, 12 Stunden nach Fensterende, beim Abmelden und wenn das Flag
ausgeschaltet wird. Kartenkacheln werden nicht für offline gespeichert. Die
Liste funktioniert ohne Karte.
Offline-Navigation hängt von der Karten-App und dem Gerät ab.
