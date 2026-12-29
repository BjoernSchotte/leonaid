#let data = json("document.json")
#import "leonaid-blocks.typ": address-lines
#let navy = rgb("#0d2240")
#let ink = rgb("#172033")
#let muted = rgb("#667085")
#let line-color = rgb("#98a2b3")

// Layout of the club's paper form: the receiving body's logo on top, the
// issuer, the bordered amount table, the waiver checkboxes, the legal
// paragraphs, place, date and signature, a footer with the body's address
// and account. The wording follows the official sample for money donations
// to bodies of § 5 Abs. 1 Nr. 9 KStG.

#set document(
  title: data.documentTitle,
  author: data.body.legalName,
  keywords: ("LeonAid", "Zuwendungsbestätigung", data.renderVersion),
)
#set page(
  paper: "a4",
  margin: (top: 16mm, bottom: 30mm, x: 20mm),
  footer: context [
    #set text(font: "Libertinus Serif", size: 7.5pt, fill: muted)
    #set par(leading: 0.5em)
    #line(length: 100%, stroke: 0.4pt + line-color)
    #v(-1mm)
    #align(center)[
      #data.footer.address
      #linebreak()
      #data.footer.bank
      #linebreak()
      #data.footer.tax
    ]
    #v(-0.5mm)
    #grid(
      columns: (1fr, auto),
      align: (left, right),
      [#data.number · zur Spende #data.donationNumber],
      [Seite #counter(page).display("1 / 1", both: true)],
    )
  ],
)
#set text(font: "Libertinus Serif", size: 10pt, fill: ink, lang: "de")
#set par(leading: 0.65em, justify: false)

#let draw-logo(logo) = image(
  logo.file,
  width: logo.width * 1mm,
  height: logo.height * 1mm,
  fit: "contain",
)
#let label(body) = text(size: 8pt, fill: muted, body)
// A drawn box, the paper form's ☐ and ☒ (no font needs the glyphs).
#let checkbox(checked) = box(
  width: 3.4mm,
  height: 3.4mm,
  stroke: 0.6pt + ink,
  baseline: 0.6mm,
  if checked {
    place(line(start: (0.6mm, 0.6mm), end: (2.8mm, 2.8mm), stroke: 0.8pt + ink))
    place(line(start: (0.6mm, 2.8mm), end: (2.8mm, 0.6mm), stroke: 0.8pt + ink))
  },
)

// Header: the receiving body's logo in the centre, the club's smaller on
// the left. Without logos the issuer block below opens the page.
#if data.bodyLogo != none or data.issuerLogo != none [
  #grid(
    columns: (1fr, auto, 1fr),
    align: (left + horizon, center + horizon, right + horizon),
    if data.issuerLogo != none { draw-logo(data.issuerLogo) } else { [] },
    if data.bodyLogo != none { draw-logo(data.bodyLogo) } else { [] },
    [],
  )
  #v(6mm)
]

#label[Aussteller (Bezeichnung und Anschrift der steuerbegünstigten Einrichtung)]
#linebreak()
#text(size: 11pt, weight: "bold")[#data.body.legalName]
#linebreak()
#if data.body.at("legalNameAddition", default: none) != none [
  #text(size: 10pt)[#data.body.legalNameAddition]
  #linebreak()
]
#address-lines(data.body.streetLine1, data.body.postalCode, data.body.city)

#v(7mm)

#text(size: 14pt, weight: "bold", fill: navy)[#data.title]
#v(0.5mm)
#text(size: 9pt)[#data.subtitle]
#v(1mm)
#text(size: 8.5pt, fill: muted)[Nummer #data.number]

#v(6mm)

#label[Name und Anschrift des Zuwendenden]
#v(1mm)
#block(
  width: 100%,
  stroke: 0.6pt + line-color,
  inset: 3.5mm,
)[
  #text(weight: "bold")[#data.donor.name]
  #linebreak()
  #address-lines(
    data.donor.streetLine1,
    data.donor.postalCode,
    data.donor.city,
    country: if data.donor.countryCode != "DE" { data.donor.countryCode },
  )
]

#v(4mm)

#table(
  columns: (1.35fr, 1.9fr, 0.95fr),
  stroke: 0.6pt + line-color,
  inset: (x: 3mm, y: 2.6mm),
  align: (left + horizon, left + horizon, left + horizon),
  table.header(
    label[Betrag der Zuwendung – in Ziffern –],
    label[– in Buchstaben –],
    label[Tag der Zuwendung],
  ),
  text(size: 12pt, weight: "bold")[#data.amount],
  text(size: 10.5pt, weight: "bold")[#data.amountInWords],
  text(size: 12pt, weight: "bold")[#data.receivedOn],
)

#v(3mm)

#block(breakable: false)[
  #data.waiverQuestion
  #h(4mm)
  Ja #checkbox(false)
  #h(5mm)
  Nein #checkbox(true)
]

#v(5mm)

#block(breakable: false, width: 100%)[
  #set par(justify: true)
  #data.notice
]

#v(3mm)

#block(breakable: false, width: 100%)[
  #set par(justify: true)
  #data.purpose
]

#v(11mm)

#block(breakable: false, width: 100%)[
  #if data.signedByMachine [
    #data.placeAndDate
    #linebreak()
    #text(weight: "bold")[#data.signatory]
    #v(2mm)
    #text(size: 8.5pt)[#data.signatureNote]
  ] else [
    #data.placeAndDate
    #v(13mm)
    #line(length: 85mm, stroke: 0.6pt + ink)
    #v(-1mm)
    #text(weight: "bold")[#data.signatory]
    #linebreak()
    #text(size: 8pt, fill: muted)[#data.signatureNote]
  ]
]

#v(8mm)

#block(
  breakable: false,
  width: 100%,
  stroke: (top: 0.6pt + line-color),
  inset: (top: 3mm),
)[
  #set text(size: 8pt)
  #set par(leading: 0.55em, justify: true)
  #data.liability
]
