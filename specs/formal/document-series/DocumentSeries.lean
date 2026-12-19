/-
Formal model of leonaid document numbering (ADR-0015).
Source: src/leonaid/domain/document_series.py, format_document_number (L37-38)
  number = prefix ++ zero-padded decimal serial
Model: a number is a List Char; the serial part is any list of ASCII digits.
Assumption: format_document_number's tail consists only of '0'..'9'
  (true for f"{serial:0{width}d}" with serial > 0, which DocumentSeries enforces).
-/

def IsDigit (c : Char) : Prop := '0' ≤ c ∧ c ≤ '9'
def AllDigits (l : List Char) : Prop := ∀ c ∈ l, IsDigit c

/-- `q` extends `p` by a (possibly empty) run of digits. -/
def DigitExt (p q : List Char) : Prop := ∃ r, q = p ++ r ∧ AllDigits r

theorem allDigits_append_left {a b : List Char} (h : AllDigits (a ++ b)) : AllDigits a :=
  fun c hc => h c (List.mem_append.mpr (Or.inl hc))

/-- Main lemma: two numbers of the shape prefix ++ digits can only coincide
    if one prefix is a digit-extension of the other. -/
theorem collision_needs_digit_extension
    (p q d e : List Char) (hd : AllDigits d) (he : AllDigits e)
    (h : p ++ d = q ++ e) : DigitExt p q ∨ DigitExt q p := by
  rcases List.append_eq_append_iff.mp h with ⟨a', hq, hd'⟩ | ⟨c', hp, he'⟩
  · left; exact ⟨a', hq, allDigits_append_left (hd' ▸ hd)⟩
  · right; exact ⟨c', hp, allDigits_append_left (he' ▸ he)⟩

/-- Proposed validation: configured prefixes are pairwise distinct AND
    no prefix is a digit-extension of another. Under it, series never collide. -/
theorem disjoint_series_of_digit_extension_free
    (p q d e : List Char) (hd : AllDigits d) (he : AllDigits e)
    (hpq : ¬ DigitExt p q) (hqp : ¬ DigitExt q p) : p ++ d ≠ q ++ e := by
  intro h
  rcases collision_needs_digit_extension p q d e hd he h with h1 | h1
  · exact hpq h1
  · exact hqp h1

/-! Concrete transliteration of the Python code, for the counterexample. -/

/-- f"{prefix}{serial:0{width}d}" -/
def formatNumber (pre : String) (serial width : Nat) : String :=
  let s := toString serial
  pre ++ String.ofList (List.replicate (width - s.length) '0') ++ s

/-- Current check in LegalConfiguration.__post_init__ (legal_configuration.py ~L188):
    the three prefixes are pairwise distinct; widths in 3..8. -/
def currentValidation (inv pledge receipt : String) (wInv wDon : Nat) : Bool :=
  inv != pledge && inv != receipt && pledge != receipt &&
  3 ≤ wInv && wInv ≤ 8 && 3 ≤ wDon && wDon ≤ 8

-- Counterexample: accepted configuration, first invoice and first pledge share a number.
example : currentValidation "R" "R0" "Q" 4 3 = true := by decide
example : formatNumber "R" 1 4 = "R0001" := by decide
example : formatNumber "R0" 1 3 = "R0001" := by decide
theorem current_validation_admits_collision :
    currentValidation "R" "R0" "Q" 4 3 = true ∧ formatNumber "R" 1 4 = formatNumber "R0" 1 3 := by
  decide

/-! Patched check (legal_configuration.py, branch fix/document-number-digit-extension):
    additionally no prefix is another one followed by a non-empty run of digits. -/
def digitExtBool (shorter longer : String) : Bool :=
  longer != shorter && shorter.toList.isPrefixOf longer.toList &&
    (longer.toList.drop shorter.length).all Char.isDigit

def patchedValidation (inv pledge receipt : String) (wInv wDon : Nat) : Bool :=
  let ps := [inv, pledge, receipt]
  currentValidation inv pledge receipt wInv wDon &&
    ps.all (fun a => ps.all (fun b => !digitExtBool a b))

theorem patched_validation_rejects_counterexample :
    patchedValidation "R" "R0" "Q" 4 3 = false := by decide
theorem patched_validation_keeps_repo_fixture :
    patchedValidation "KT26-" "SP26-" "ZB26-" 4 4 = true := by decide

#print axioms collision_needs_digit_extension
#print axioms disjoint_series_of_digit_extension_free
#print axioms current_validation_admits_collision
#print axioms patched_validation_rejects_counterexample
