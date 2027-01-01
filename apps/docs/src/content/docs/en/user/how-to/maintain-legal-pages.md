---
title: Maintain the Impressum and the privacy policy
description: Create, review and activate the § 5 DDG details and the texts of the /datenschutz page as a draft.
docId: DOC-P048
audience: [user]
diataxis: how-to
contentRevision: 10
reviewedRevision: 10
verifiedAgainst: b2447d8d22403cd7f74ea8d6e5256000cdc57244
reviewer: Björn Schotte
---

**Role:** system admin. You can create, review and activate a draft on your
own. LeonAid records who saved, approved and activated the draft.

The Impressum and the privacy policy apply to the whole installation: all
action pages, campaign pages, surveys and sign-in pages. The pages are always
`/impressum` and `/datenschutz`. Every public page, sign-in, the invitation and
the confirmation of a new login e-mail link both in the footer. In the admin
app and in the acquisition app, the links are below your name or in the
**Mehr** menu.

## Fill in the Impressum

1. In the admin app, open **Rechtliches** and choose **Neuen Entwurf
   beginnen** (or **Entwurf bearbeiten** if a draft is open already).
2. In **Träger & Anschrift**, check name, address and e-mail. These also
   appear in the Impressum. Choose the **Rechtsform** (legal form), for example
   "Eingetragener Verein (e. V.)" or "Nicht eingetragener Verein". It decides
   whether a register entry belongs in the Impressum; LeonAid does not read it
   from the name.
3. Switch to the **Impressum** part and enter:
   - **Vertretungsberechtigte**: who represents the club, with their function,
     for example the board under § 26 BGB. Required.
   - **Telefon**: the second fast contact channel next to the e-mail address.
     Required.
   - **E-Mail im Impressum**: only when the Impressum should name another
     address than the invoices, for example the chairperson's. Leave it empty
     and the Impressum shows the e-mail from **Träger & Anschrift**. Invoices,
     mails to buyers and the order form always use that one.
   - **Registergericht** and **Registernummer**: the register entry the chosen
     legal form requires, for example "Amtsgericht Augsburg" and "VR 1234" for a
     registered association, "HRB 5678" for a GmbH or gGmbH, "GnR 12" for a
     cooperative. Both fields belong together. The Impressum names the
     register from the number's prefix.
   - **Umsatzsteuer-ID**: if the club has one. If **Steuerkennung** holds a
     VAT ID, the field is required.
   - **Inhaltlich verantwortlich** and **Anschrift der verantwortlichen
     Person**: for editorial content such as campaign pages and news
     (§ 18 (2) MStV). Both fields belong together.
4. Choose **Als Entwurf speichern**. The whole draft with all parts is saved.

## Fill in the privacy policy

1. In the draft, switch to the **Datenschutzerklärung** part.
2. In the first draft, **Datenschutzerklärung** and **Datenschutzhinweis für
   Mitglieder** contain templates. They describe only what LeonAid itself does.
   The club must complete or delete everything in double square brackets
   `[[ … ]]`, for example legal bases, service providers and the competent
   supervisory authority.
3. The **Datenschutzhinweis für Mitglieder** contains the section "Speicherung
   auf deinem Gerät": which data the acquisition app keeps on the device for
   offline capture (a short form of the own sign-in with name, campaigns and
   roles, own sponsors with contact name, phone number and e-mail address,
   entries not sent yet, for orders with invoice and delivery address, and for
   drivers their own tour), that they stay on this device only and are
   encrypted, that unsent entries expire after 14 days and that signing out in either app or another person
   signing in deletes everything. For the tour it names, per stop, the buyer's
   name, delivery address, delivery contact, note for the driver, quantities
   and map position, plus check marks not sent yet and the driver's own order
   of stops. The app deletes the stops when the delivery window is closed, at
   the latest 12 hours after it ends; if the app is not open then, the next
   time it opens. When the session ends, it deletes the tour as well. The
   section describes the acquisition app's offline capture. Keep it only when
   offline capture is active; otherwise delete the
   whole section. The template marks this with a `[[ … ]]` note that LeonAid
   reports as an open placeholder until you remove it. The system administration switches on the
   feature flag **Offline-Erfassung in der Akquise-App** only once a notice
   with this section is active. Björn Schotte reviewed and approved the text
   legally; like every version it applies only after **Prüfen und
   aktivieren**.
   The notice also contains the section "Benachrichtigungen auf deinem
   Gerät": that LeonAid stores, per device, the address at the notification
   service of the browser or operating system (Google, Apple, Mozilla or
   Microsoft) and two keys, that the notifications
   are encrypted and contain no names, addresses or amounts, that consent is
   the legal basis, and that switching off, signing out or an invalid
   address deletes it. Keep it only when notifications are active; it too
   carries a `[[ … ]]` note. The system administration switches on the
   feature flag **Benachrichtigungen in der Akquise-App** only once a notice
   with this section is active. Björn Schotte reviewed and approved this
   text legally as well.
4. If the club uses tours (see
   [Plan delivery tours](/en/user/how-to/plan-delivery-tours/)), keep two more
   sections; otherwise delete them. Both carry a `[[ … ]]` note:
   - "Karte in der Auslieferung" in the **Datenschutzhinweis für Mitglieder**:
     the map loads map tiles from OpenStreetMap. The provider learns the IP
     address and the map section shown.
   - "Planung der Lieferung" in the **Datenschutzerklärung**: the delivery
     address goes, without name, contact details and order data, to
     OpenStreetMap's Nominatim service, which turns it into coordinates.

   The system administration switches on the feature flag **Touren für Fahrer**
   only once a version with both sections is active. If offline capture is on
   too, "Speicherung auf deinem Gerät" must name the tour. A notice from a
   template from before 2027 still says that no delivery data is kept on the
   device: except the driver's own tour there, and add its data and its
   deletion as described in step 3. Björn Schotte approved the texts about the
   tours.
5. If the notice right on the order form names who receives the data, add the
   map service there as soon as the club uses tours. You maintain this text in
   the **Datenschutz** part under **Datenschutzhinweis im Bestellformular**.
   Enter a new **Textversion** with every change. Anyone who opened the form
   before must reload the page before sending it.
6. Format: separate paragraphs with an empty line. `## ` at the start of a line
   starts a heading, `- ` a list item.
7. Choose **Als Entwurf speichern**.

The `/datenschutz` page also shows the controller and the privacy contact, the
order form's privacy notice with its legal basis (section "Bestellungen über
Aktionsseiten") and the members' notice (section "Für Mitglieder"). The short
notice on the order form stays and links to the full page.

## Receiving body for donations

The area **Spenden** describes the body that receives donations. It may be
another legal entity than the invoice issuer, often the Förderverein. The
donation pledge and the donation receipt show its data. The area is optional:
a club without donations leaves **Der Club nimmt Spenden entgegen** switched
off. Without this area no donation can be recorded in any action.

1. Switch on **Der Club nimmt Spenden entgegen**.
2. **Empfangende Körperschaft:** name, legal form and address. The
   **Zusatz zur Bezeichnung** (addition to the name) is optional, at most
   200 characters, for example "das Hilfswerk des Lions Clubs Musterstadt".
   The donation pledge and the donation receipt show it on a line of its own
   below the name. The name itself stays unchanged: it is the name the tax
   notice states. Empty means: no line.
3. **Finanzamt und Bescheid:** tax office, tax number, kind and date of the
   notice. **Freistellungsbescheid** and **Anlage zum
   Körperschaftsteuerbescheid** need the assessment period,
   **Feststellungsbescheid nach § 60a AO** does not.
4. **Begünstigte Zwecke:** word for word as in the notice.
5. **Spendenkonto:** account holder, IBAN and BIC. It may be another account
   than the one for invoices.
6. **Unterschrift:** name and function of the signatory and how receipts are
   signed. **maschinell** is valid only if the body has notified its tax
   office of the procedure; enter the date of that notice.
7. **Nummernkreise:** one prefix for donation pledges and one for donation
   receipts. Both must differ from each other and from the invoice prefix.
8. **Textbausteine:** the text of the donation pledge and the liability note
   of the donation receipt. **Vorschlag einsetzen** fills in a proposal. It
   has had no legal review: have your tax adviser read it and compare the
   liability note with the current official sample.

Donations already recorded keep the data of the version that was active when
they were recorded.

## Logos for invoices and donation documents

Two logos are possible, both optional:

- **Logo des Vereins** (the club's logo) in the area **Träger & Anschrift**:
  at the top of invoices, cancellation invoices, donation pledges and
  donation receipts. Without a logo, invoices show the LeonAid mark as
  before.
- **Logo des Zuwendungsempfängers** (the receiving body's logo) in the area
  **Spenden**: at the top right of donation pledges and at the top centre of
  donation receipts.

1. Choose **Neuen Entwurf beginnen** and open the area.
2. Choose a file for the logo. PNG and JPEG up to 2 MiB and 4000 × 4000
   pixels are allowed. On upload LeonAid removes metadata such as camera
   data, author or thumbnails and shows a preview.
3. A JPEG that is turned only by its camera data is refused: save it turned
   upright and upload it again. CMYK JPEGs are refused as well; save the logo
   as RGB or PNG.
4. **Logo entfernen** removes the logo from the draft.
5. Save the draft. Like every other change, a new logo applies only after
   **Prüfen und aktivieren** (review and activate).

On paper a logo is about 2 cm high and keeps its aspect ratio; a very wide
logo is limited by its width. Every document remembers the logo that applied
when it was issued. A logo changed later changes no invoice and no donation
document already issued.

## Review and activate

1. Open **Rechtliches** and review the draft's changes in each changed part.
   **Geänderte Bereiche** names them.
2. Choose **Prüfen und aktivieren** and confirm in the dialog with **Prüfen
   und aktivieren**. LeonAid approves the draft, records the evidence ID
   `EVID-LEG-<version>-<date>` and activates the version.
3. Within a minute, `/impressum` and `/datenschutz` show the new version.

## Open the order form

A new action's order form starts closed. The action page then says „Aktuell
ist für diese Aktion kein Bestellformular freigeschaltet.“

1. Open the action, choose **Bearbeiten** and go to the **Bestellformular**
   section.
2. Switch on **Öffentliche Bestellungen annehmen**. The switch applies at
   once.

The action and campaign pages show the form while the action is published,
has an offering and a version of **Rechtliches** is active. Switched off, the
page takes no new orders. Orders that members record stay possible.

## Check before going live

The club is responsible for complete and correct legal texts. LeonAid
therefore blocks nothing; the draft lists under **Vor dem Livegang prüfen**
what the usual obligations still miss. You can activate the version anyway,
for example with a provisional phone number, and complete it later. Check
before going live:

- **Im Impressum fehlen die vertretungsberechtigten Personen** or **fehlt die
  Telefonnummer** (§ 5 (1) no. 1 and 2 DDG): complete the **Impressum** part.
- **Die Rechtsform des Trägers ist nicht gewählt**: choose it in **Träger &
  Anschrift**. Versions from before the update have it only if the name
  contained "e. V.".
- **Im Impressum fehlt der Registereintrag** (§ 5 (1) no. 4 DDG): the chosen
  legal form has a register (e. V., GmbH, gGmbH, eG). Enter the register
  court and number. An unregistered association, a foundation and "Sonstige"
  need none.
- **Die Steuerkennung ist eine Umsatzsteuer-ID; sie gehört auch ins
  Impressum** (§ 5 (1) no. 6 DDG): enter it under **Umsatzsteuer-ID**.
- **Die Datenschutzerklärung fehlt** or **Der Datenschutzhinweis für
  Mitglieder fehlt** (Art. 13 GDPR): enter the text in the
  **Datenschutzerklärung** part.
- **Ein Text enthält noch offene Vorlagen-Platzhalter**: complete or delete
  every `[[ … ]]`.
- **Produktive Angaben enthalten noch Test- oder Platzhalterwerte**: replace
  values such as `example.org` or `.invalid`.
- **Die E-Rechnungs-Pflicht ist noch nicht entschieden**: record the decision
  in the **E-Rechnung** part.

Only one finding blocks the activation: **E-Rechnungen sind erforderlich**.
LeonAid cannot provide that.

## After an update

When new mandatory details are added, or a version was activated with
warnings, **Rechtliches** shows **Die aktive Version … ist unvollständig** at
the top with the missing points. To complete it, create a new draft, review
it and activate it. Fields that an older open admin page does not
know are taken over from the previous version when you save.
