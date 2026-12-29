#let data = json("document.json")
#import "leonaid-blocks.typ": address-lines, girocode-transfer
#let blue = rgb("#00338d")
#let navy = rgb("#0d2240")
#let gold = rgb("#f2c94c")
#let ink = rgb("#172033")
#let muted = rgb("#667085")
#let surface = rgb("#f5f7fb")

#set document(
  title: data.title,
  author: data.body.legalName,
  keywords: ("LeonAid", "Spendenzusage", data.renderVersion),
)
#set page(
  paper: "a4",
  margin: (top: 18mm, bottom: 20mm, x: 20mm),
  footer: context [
    #set text(font: "Libertinus Serif", size: 7.5pt, fill: muted)
    #grid(
      columns: (1fr, auto),
      align: (left, right),
      [LeonAid · #data.number],
      [Seite #counter(page).display("1 / 1", both: true)],
    )
  ],
)
#set text(font: "Libertinus Serif", size: 10pt, fill: ink, lang: "de")
#set par(leading: 0.7em)

#let issuer-logo = data.issuerLogo
#let body-logo = data.bodyLogo
#let draw-logo(logo) = image(
  logo.file,
  width: logo.width * 1mm,
  height: logo.height * 1mm,
  fit: "contain",
)
#let title-block = [
  #text(size: 24pt, weight: "bold", fill: navy)[Spendenzusage]
  #linebreak()
  #text(size: 9pt, fill: blue, weight: "bold")[#data.number]
]

#if issuer-logo == none and body-logo == none [
  // No logo configured: the LeonAid mark, as on version 1 pledges.
  #grid(
    columns: (1fr, auto),
    align: (left, right),
    [
      #grid(
        columns: (12mm, 1fr),
        gutter: 4mm,
        align: horizon,
        box(
          width: 12mm,
          height: 12mm,
          fill: navy,
          radius: 3mm,
          align(center + horizon, text(fill: white, size: 15pt, weight: "bold")[L]),
        ),
        [
          #text(size: 14pt, weight: "bold", fill: navy)[LeonAid]
          #linebreak()
          #text(size: 8pt, fill: muted)[Gemeinsam Wirkung organisieren]
        ],
      )
    ],
    title-block,
  )
] else [
  // The club's logo on the left, the receiving body's on the right; each
  // keeps its aspect ratio inside its half. The heading below names the
  // document and its number.
  #grid(
    columns: (1fr, 1fr),
    column-gutter: 10mm,
    align: (left + horizon, right + horizon),
    if issuer-logo != none { draw-logo(issuer-logo) } else { [] },
    if body-logo != none { draw-logo(body-logo) } else { [] },
  )
]

#v(9mm)

#text(size: 7.5pt, fill: muted)[
  #data.body.legalName · #data.body.streetLine1 ·
  #data.body.postalCode #data.body.city
]
#v(2.5mm)
#block(width: 92mm, inset: (x: 0pt, y: 1.5mm))[
  #text(size: 11pt, weight: "bold")[#data.donor.name]
  #linebreak()
  #address-lines(
    data.donor.streetLine1,
    data.donor.postalCode,
    data.donor.city,
    country: data.donor.countryCode,
  )
]

#v(9mm)

#grid(
  columns: (1fr, 58mm),
  gutter: 12mm,
  [
    #text(size: 16pt, weight: "bold", fill: navy)[#data.title]
  ],
  block(
    fill: surface,
    radius: 2mm,
    inset: 4mm,
  )[
    #grid(
      columns: (1fr, auto),
      column-gutter: 4mm,
      row-gutter: 2.2mm,
      [Datum], [#data.issuedOn],
      [Spende], [#text(weight: "bold")[#data.amount]],
    )
  ],
)

#v(6mm)

#data.thanks

#v(1mm)
#data.purpose

#v(7mm)

#girocode-transfer(data.giroCode, [Überweisung], data.request)

#v(7mm)

#block(
  breakable: false,
  stroke: (left: 2pt + gold),
  inset: (left: 4mm, y: 2.5mm),
)[
  #data.notice
]

#v(9mm)

#grid(
  columns: (1fr, 1fr),
  gutter: 12mm,
  [
    #text(size: 8pt, weight: "bold", fill: navy)[Empfänger der Spende]
    #linebreak()
    #data.body.legalName
    #linebreak()
    #if data.body.at("legalNameAddition", default: none) != none [
      #data.body.legalNameAddition
      #linebreak()
    ]
    #address-lines(
      data.body.streetLine1,
      data.body.postalCode,
      data.body.city,
      country: data.body.countryCode,
    )
  ],
  [
    #text(size: 8pt, weight: "bold", fill: navy)[Steuerdaten]
    #linebreak()
    #data.body.taxOffice
    #linebreak()
    Steuernummer: #data.body.taxNumber
  ],
)
