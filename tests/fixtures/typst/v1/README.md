# Typst layout references v1

These PNG files are approved renders of the pinned templates `invoice-v2`,
`invoice-cancellation-v1`, `donation-pledge-v1`, `donation-pledge-v2`,
`donation-receipt-v1` and `donation-receipt-v2` with Typst 0.13.1 and
PyMuPDF 1.26.3 at 144 dpi.

All templates import the shared blocks in `leonaid-blocks.typ`: every
postal address prints the street and "postal code city" on separate lines
(the compact sender and footer lines stay on one line), and pledge and
invoice share the GiroCode transfer box.

Logos in these renders are synthetic pictures drawn in
`tools/typst/synthetic_logos.py`: no club's real logo is part of the
repository.

Invoices (`invoice-v2`):

- `KT26-0001-page-1.png`, `KT26-0002-page-1.png` and `KT26-0003-page-1.png`
  prove the normal one-page invoice for the three golden invoices.
- `KT26-LAYOUT-0001-page-{1,2,3}.png` proves long recipient data, many line
  items, repeated table headers, page breaks and the closing totals section.
- `KT26-LOGO-0001-page-1.png` carries the club's logo instead of the LeonAid
  mark; the wide logo is limited by its width and keeps its aspect ratio.
- `KT26-GIRO-0001-page-1.png`: an invoice issued with its GiroCode
  (EPC069-12): gross total, the payment reference as remittance, the BIC;
  the tax note moves beside the totals so the invoice stays one page.
  `verify_pdfs.py` decodes the code with ZXing and compares every field.
- `KT26-GIRO-0002-page-1.png`: the same without logo and without BIC.
  Invoices issued before the GiroCode (the three above) render unchanged.

Cancellation invoices (`invoice-cancellation-v1`), from the snapshots in
`tests/fixtures/golden/v1/cancellations`:

- `KT26-0004-page-1.png` cancels the unpaid invoice KT26-0003: negative
  amounts, the reference to the invoice, "kein Betrag mehr zu zahlen".
- `KT26-0005-page-1.png` cancels the paid invoice KT26-0002: the amount
  received and "Die Erstattung erfolgt gesondert.".
- `KT26-LAYOUT-0002-page-{1,2,3}.png` is the multi-page case.
- `KT26-LOGO-0002-page-1.png` carries the logo of the original invoice.
  Cancellations never carry a GiroCode; there is nothing to transfer.

Donation pledges (`donation-pledge-v1`), from the snapshots in
`tests/fixtures/golden/v1/donations`:

- `SP26-0001-page-1.png` is the usual pledge: one page, the receiving body
  with its bank details, the number as payment reference, no tax line and no
  invoice wording.
- `SP26-LAYOUT-0001-page-{1,2}.png` carries the longest values (names, a
  million euro, a pledge text of nearly 2,000 characters) and breaks the page.

Donation pledges (`donation-pledge-v2`, schema 2), derived from `SP26-0001`:

- `SP26-0002-page-1.png`: the club's logo left, the receiving body's logo
  right, the GiroCode (EPC069-12, 40 mm) with the same transfer data in
  text, including the BIC. `verify_pdfs.py` decodes the code from the PDF
  with ZXing and compares it byte for byte with the snapshot.
- `SP26-0003-page-1.png`: no logos and no BIC; the LeonAid mark and an
  empty BIC element in the GiroCode.

Donation receipts (`donation-receipt-v1`), from the `ZB26-*.json` snapshots
in the same directory, following the official sample for money donations:

- `ZB26-0001-page-1.png`: machine procedure, Freistellungsbescheid; the
  amount in figures and words, the day of the donation, the notice
  paragraph, the purposes, the signatory with the machine sentence, the
  liability note.
- `ZB26-0002-page-1.png`: signed by hand (an empty signature line), notice
  after § 60a AO, an amount with cents.

Donation receipts (`donation-receipt-v2`, schema 2), the layout of the
paper form after the official sample:

- `ZB26-0003-page-1.png`: the receiving body's logo in the middle, the
  club's logo small on the left, the bordered amount table with the cents in
  words, the waiver checkboxes "Ja ☐ Nein ☒" and the footer with address,
  donation account and tax office.
- `ZB26-0004-page-1.png`: no logos, signed by hand, an amount whose words
  wrap in their cell. Issuer and donor addresses print street and
  "postal code city" on separate lines.

`./leonaid test-typst` always renders new candidates (invoices from real Core
PostgreSQL snapshots, cancellation invoices and donation pledges from the
versioned snapshots) and
compares the decoded RGB pixels of every page against these files. To inspect
a deliberate template change before updating the references, run the same
command with `LEONAID_TYPST_APPROVAL_CANDIDATE=1`; this never updates the
references. The candidates are written to `.artifacts/poc091`.
