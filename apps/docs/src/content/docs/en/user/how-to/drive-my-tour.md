---
title: Drive my tour
description: Work through your delivery stops in the app, mark deliveries, reorder stops and keep going offline.
docId: DOC-P052
audience: [user]
diataxis: how-to
contentRevision: 3
reviewedRevision: 3
verifiedAgainst: a04dd7831f24fbdbe4d711dbe2addab1e490b78d
reviewer: Claude Code (Prüfung durch Björn Schotte offen)
---

**Role:** driver (**Ausfahrer**). The tab **Tour** in the app (menu entry **Meine
Tour**, my tour) only when the feature flag `delivery.tours` is on. Without
the flag, use **Auslieferung** (see
[Work the delivery board](/en/user/how-to/work-delivery-board/)).

## Work the tour

1. Open **Tour**. You see only your own stops of the delivery day, with
   address, contact and quantity, without amounts.
2. The fixed block **Nächster Stopp** (next stop) at the bottom shows the next
   open stop. It has **Zugestellt** (delivered) and **Nicht da** (not at home).
3. **Karte** (map) at the top shows your stops on a large map. The next stop
   with its address and **Zugestellt** stays below it. If you close it, the
   button **Nächster Stopp** brings it back. Folded, it shows only the name,
   the quantity and **Zugestellt**. In the list, a link at the small map opens
   the place in OpenStreetMap.
4. A **Hinweis für den Fahrer** from the customer shows on the next-stop block
   and on the stop row.

Delivered stops stay in place, greyed out. Expand one to see it again.

## Navigate to a stop

In the expanded **Nächster Stopp** (next stop) panel, select **In Karten
öffnen** (open in maps), then choose **Apple Karten** (Apple Maps), **Google
Maps** or the third choice: **Andere Karten-App** (other maps app) on Android,
where the device asks which app to use, such as OsmAnd or Waze, and
**OpenStreetMap** in the browser on other devices. You can also open another pending stop from the list or its map pin.
The choice appears only when the stop has a usable destination and its
delivery window has not been closed.

Only after you choose a provider does the maps app or a route preview open.
LeonAid passes only the stop's pin or, if needed, its street address. The
provider determines the starting point. If Apple Maps is unavailable on your
device, use one of the other choices.

## Reorder

Drag a stop by its handle. LeonAid saves when you drop it and shows
**Rückgängig** (undo). To return to the planner's order, use **Geplante
Reihenfolge wiederherstellen** (restore the planned order) in the ⋮ menu.

## Offline

Offline (feature flag `pwa.offline_queue` also on): the app keeps your tour
cached and shows **Offline – Stand HH:MM** (as of that time). Offline,
LeonAid saves deliveries and your order on the device and sends them as soon
as you are online. If the planner changed the plan meanwhile, the entry
appears under **Du** as **Vom Planer geändert** or **Fenster geschlossen**.

The cached tour is removed when the window is closed, 12 hours after the
window ends, when you sign out and when the flag is switched off. The map
tiles are not stored for offline use. The list works without the map.
Offline navigation depends on the maps app and the device.
