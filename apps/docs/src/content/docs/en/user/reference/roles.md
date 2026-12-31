---
title: Roles and access scopes
description: Reference for the implemented global and campaign-scoped LeonAid roles.
docId: DOC-P016
audience: [user]
diataxis: reference
contentRevision: 8
reviewedRevision: 8
verifiedAgainst: f9a96438a29c73b108ce0ea7915ec7b292f80493
reviewer: Claude Code (Prüfung durch Björn Schotte offen)
---

| Role                                           | Scope                             | Current permissions                                                                                                                                                                                                                                                                                                                         |
| ---------------------------------------------- | --------------------------------- | ------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| `system_admin`                                 | global                            | manage users, global roles, integrations, privacy, and operations functions; and every campaign like a charity admin: **Bestellungen**, **Akquise**, **Auslieferung**, **Rechnungen**, **Spenden**                                                                                                                                          |
| `finance_reader`                               | global or campaign                | read invoices, PDFs, delivery, payments, and open amounts                                                                                                                                                                                                                                                                                   |
| `finance_manager` (UI: **Finanzen verwalten**) | global                            | every finance action in every campaign, like a charity admin: release, send and cancel invoices, record payments and refunds, record donations and issue and send donation receipts, cancel orders. **Bestellungen** only to read, export, release and cancel; editing orders, members and the campaign itself stays with the charity admin |
| `privacy_officer` (UI: **Datenschutz**)        | global                            | on the **Datenschutz** page, look up evidence, export the data report, revoke consents, and anonymize operational data; no other administration rights                                                                                                                                                                                      |
| `charity_admin`                                | one campaign                      | manage that campaign, members, orders, invoices, and finance actions. With flag `delivery.tours`: **Touren planen** (plan tours)                                                                                                                                                                                                            |
| `acquirer`                                     | one campaign                      | work with assigned sponsors, activities, and orders                                                                                                                                                                                                                                                                                         |
| `driver` (UI: **Ausfahrer**)                   | campaign with delivery capability | in the app's **Auslieferung**, see only their own assigned deliveries with address and contact, without amounts, and tick them off while the window is open. With flag `delivery.tours`: **Meine Tour** (tab **Tour**)                                                                                                                      |

One person can hold several roles. Campaign roles apply only to the named
charity campaign. A charity administrator gains neither access to other
campaigns nor a global role. An acquirer cannot see invoices. The interface
hides unavailable actions and the server enforces the same boundaries on every
request.

One account can hold global and campaign roles at the same time, for
example `finance_manager` and `privacy_officer` club-wide plus
`charity_admin` and `acquirer` in one campaign. Each role is granted and
revoked on its own.

Only a system administrator grants global roles. A charity administrator may
change campaign roles only in campaigns they manage. Changes apply from the
next request; sensitive administration actions require a freshly confirmed
login.

## Change history and suspending

In the administration under **Mitglieder** (members), a system admin sees the
**Änderungsverlauf** (change history) of every account: who changed the
status, a role or the sign-in address, and when. Other roles do not see it.

To suspend or archive an account, the system admin chooses a **Grund**
(reason): **Eigener Wunsch** (own wish), **Nicht mehr im Club** (left the
club), **Gerät verloren** (device lost), **Verdacht auf Missbrauch** (suspected
misuse) or **Anderer Grund** (other reason). The reason and the time then
appear next to the status.

## Start area after sign-in

After sign-in, LeonAid opens the area that fits your roles. With its own admin
host (`app.<domain>`) this also applies when you only type the address:

| Roles                                     | Start area                                                                           |
| ----------------------------------------- | ------------------------------------------------------------------------------------ |
| an acquisition role (also next to others) | acquisition app                                                                      |
| `system_admin`                            | administration, page **System**                                                      |
| `charity_admin`                           | administration, overview. With flag `delivery.tours`: **Touren planen** (plan tours) |
| finance roles                             | administration, **Rechnungen**                                                       |
| `privacy_officer`                         | administration, **Datenschutz**                                                      |
| driver only, or no administration role    | acquisition app                                                                      |

With roles for both areas, switch with **Akquise-App** in the administration
rail or with **Zur Verwaltung** under **Mehr** in the app. In the
administration's command palette choose **Verwaltung als Startbereich
verwenden**; in the app, under **Mehr**, **Akquise-App als Startbereich
verwenden**. LeonAid keeps the choice while you hold a role for that area.
After a choice, both places also offer **Standard-Startbereich verwenden**:
it drops the choice, and the table above applies again. A link to a specific
page brings you exactly there after sign-in.
