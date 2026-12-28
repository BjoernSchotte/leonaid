// Building blocks shared by the versioned document templates. The
// renderer copies this file next to every template; changing a block
// changes every document that uses it, so the golden pages prove it.

#let navy = rgb("#0d2240")
#let muted = rgb("#667085")
#let surface = rgb("#f5f7fb")

// A postal address: the street on one line, postal code and city on the
// next, then the country code when one is given. Every address block of
// every document uses it; only the compact sender and footer lines do not.
#let address-lines(street, postal-code, city, country: none) = {
  street
  linebreak()
  [#postal-code #city]
  if country != none {
    linebreak()
    country
  }
}

// The transfer box: the GiroCode (EPC069-12) with its caption and, next
// to it, the same data to type in. `giro` comes from
// `girocode_presentation` in document_assets.py.
#let girocode-transfer(giro, title, request) = block(
  breakable: false,
  fill: surface,
  radius: 2mm,
  inset: 4mm,
  width: 100%,
)[
  #text(weight: "bold", fill: navy)[#title]
  #linebreak()
  #request
  #v(3mm)
  #grid(
    columns: (giro.size * 1mm, 1fr),
    column-gutter: 6mm,
    align: (center + top, left + top),
    [
      #image(giro.file, width: giro.size * 1mm, height: giro.size * 1mm)
      #v(-1mm)
      #text(size: 8pt, weight: "bold", fill: navy)[GiroCode]
    ],
    [
      #text(size: 8pt, fill: muted)[Ohne Banking-App überweisen Sie mit diesen Angaben:]
      #v(1.5mm)
      #grid(
        columns: (30mm, 1fr),
        column-gutter: 3mm,
        row-gutter: 2.2mm,
        [Empfänger], [#giro.beneficiary],
        [IBAN], [#text(weight: "bold")[#giro.iban]],
        ..if giro.bic != none {
          ([BIC], [#giro.bic])
        } else {
          ()
        },
        ..if giro.amount != none {
          ([Betrag], [#text(weight: "bold")[#giro.amount]])
        } else {
          ()
        },
        [Verwendungszweck], [#text(weight: "bold")[#giro.reference]],
      )
    ],
  )
]
