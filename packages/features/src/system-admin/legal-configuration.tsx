import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import {
  CheckCircle2,
  CircleAlert,
  Clock,
  FilePen,
  History,
  Info,
  ImageUp,
  Lock,
  Save,
  ShieldCheck,
  Trash2,
} from "lucide-react";
import {
  Fragment,
  useCallback,
  useEffect,
  useId,
  useMemo,
  useRef,
  useState,
  type ChangeEvent,
  type FormEvent,
} from "react";

import {
  ApiError,
  type CurrentIdentityResponse,
  type DocumentLogoReference,
  type LegalConfigurationStateResponse,
  type LegalConfigurationValuesResponse,
  type LeonAidApiClient,
  type ReceivingBodyRequest,
  type ReceivingBodyResponse,
  type SaveLegalConfigurationDraftRequest,
} from "@leonaid/api-client";
import {
  Badge,
  Button,
  ConfirmDialog,
  DetailProps,
  EmptyState,
  ErrorState,
  Field,
  Icon,
  Input,
  NextStep,
  Select,
  SkeletonRows,
  StatusIcon,
  StatusMessage,
  Textarea,
  useDiscardDialog,
  useHotkeys,
  useLeaveGuard,
  useOptionalToast,
} from "@leonaid/ui";

import {
  actionErrorMessage,
  type ActionErrorMessage,
} from "../action-admin/errors";
import { useActionErrorMessage } from "../action-admin/use-action-error";
import { useContextCommands } from "../command-palette/store";
import { navigateInPage, useLocationHref } from "../shared/location";
import { formatDate, formatDateTime } from "../shared/dates";
import { ADMIN_BASE, adminHref } from "@leonaid/ui/base-paths";
import {
  DONATION_PLEDGE_TEXT_TEMPLATE,
  DONATION_RECEIPT_LIABILITY_TEMPLATE,
  MEMBER_PRIVACY_NOTICE_TEMPLATE,
  PRIVACY_POLICY_TEMPLATE,
} from "./legal-templates";

interface LegalBaseForm {
  legalName: string;
  legalForm: string;
  streetLine1: string;
  postalCode: string;
  city: string;
  countryCode: string;
  taxIdentifier: string;
  issuerEmail: string;
  /** The club's logo as JSON of its reference; "" without a logo. */
  issuerLogo: string;
  bankAccountHolder: string;
  iban: string;
  bic: string;
  taxTreatment: SaveLegalConfigurationDraftRequest["taxTreatment"];
  taxRatePercent: string;
  taxNote: string;
  numberPrefix: string;
  numberWidth: string;
  paymentTermsDays: string;
  publicOrderLegalBasis: string;
  publicOrderNoticeText: string;
  consentTextVersion: string;
  privacyContactEmail: string;
  invoiceRetentionDays: string;
  commitmentRetentionDays: string;
  contactRetentionDays: string;
  consentEvidenceRetentionDays: string;
  auditRetentionDays: string;
  eInvoiceDecision: SaveLegalConfigurationDraftRequest["eInvoiceDecision"];
  taxEvidenceId: string;
  privacyEvidenceId: string;
  eInvoiceEvidenceId: string;
  imprintRepresentatives: string;
  imprintPhone: string;
  imprintEmail: string;
  imprintRegisterCourt: string;
  imprintRegisterNumber: string;
  imprintVatId: string;
  imprintContentResponsibleName: string;
  imprintContentResponsibleAddress: string;
  privacyPolicyText: string;
  memberPrivacyNoticeText: string;
}

/**
 * The part "Spenden": the receiving body of donations. `donationsEnabled`
 * is "true" or "false"; "false" sends `donations: null` and keeps the other
 * fields out of the request.
 */
interface DonationsForm {
  donationsEnabled: string;
  donationLegalName: string;
  donationStreetLine1: string;
  donationPostalCode: string;
  donationCity: string;
  donationCountryCode: string;
  donationLegalForm: string;
  donationTaxOffice: string;
  donationTaxNumber: string;
  donationNoticeKind: string;
  donationNoticeDate: string;
  donationAssessmentFrom: string;
  donationAssessmentTo: string;
  donationPurposes: string;
  donationBankAccountHolder: string;
  donationIban: string;
  donationBic: string;
  /** The receiving body's logo as JSON of its reference; "" without. */
  donationLogo: string;
  donationSignatoryName: string;
  donationSignatoryFunction: string;
  donationSigning: string;
  donationMachineNotifiedOn: string;
  donationPledgePrefix: string;
  donationReceiptPrefix: string;
  donationNumberWidth: string;
  donationPledgeText: string;
  donationReceiptLiabilityText: string;
}

interface LegalForm extends LegalBaseForm, DonationsForm {}

type FieldKey = keyof LegalForm;

const emptyDonations: DonationsForm = {
  donationsEnabled: "false",
  donationAssessmentFrom: "",
  donationAssessmentTo: "",
  donationBankAccountHolder: "",
  donationBic: "",
  donationCity: "",
  donationCountryCode: "DE",
  donationIban: "",
  donationLegalForm: "",
  donationLegalName: "",
  donationLogo: "",
  donationMachineNotifiedOn: "",
  donationNoticeDate: "",
  donationNoticeKind: "freistellungsbescheid",
  donationNumberWidth: "4",
  donationPledgePrefix: "",
  donationPledgeText: "",
  donationPostalCode: "",
  donationPurposes: "",
  donationReceiptLiabilityText: "",
  donationReceiptPrefix: "",
  donationSignatoryFunction: "",
  donationSignatoryName: "",
  donationSigning: "by_hand",
  donationStreetLine1: "",
  donationTaxNumber: "",
  donationTaxOffice: "",
};

function donationsFormFromValues(
  body: ReceivingBodyResponse | null,
): DonationsForm {
  if (!body) return emptyDonations;
  return {
    donationsEnabled: "true",
    donationAssessmentFrom:
      body.assessmentPeriodFrom === null
        ? ""
        : String(body.assessmentPeriodFrom),
    donationAssessmentTo:
      body.assessmentPeriodTo === null ? "" : String(body.assessmentPeriodTo),
    donationBankAccountHolder: body.bankAccountHolder,
    donationBic: body.bic ?? "",
    donationCity: body.city,
    donationCountryCode: body.countryCode,
    donationIban: body.iban,
    donationLegalForm: body.legalForm,
    donationLegalName: body.legalName,
    donationLogo: logoValue(body.logo),
    donationMachineNotifiedOn: body.machineNotifiedOn ?? "",
    donationNoticeDate: body.noticeDate,
    donationNoticeKind: body.noticeKind,
    donationNumberWidth: String(body.numberWidth),
    donationPledgePrefix: body.pledgePrefix,
    donationPledgeText: body.pledgeText,
    donationPostalCode: body.postalCode,
    donationPurposes: body.purposes,
    donationReceiptLiabilityText: body.receiptLiabilityText,
    donationReceiptPrefix: body.receiptPrefix,
    donationSignatoryFunction: body.signatoryFunction,
    donationSignatoryName: body.signatoryName,
    donationSigning: body.signing,
    donationStreetLine1: body.streetLine1,
    donationTaxNumber: body.taxNumber,
    donationTaxOffice: body.taxOffice,
  };
}

const donationsOn = (form: LegalForm) => form.donationsEnabled === "true";
/** § 60a AO notices carry no assessment period. */
const donationsWithAssessment = (form: LegalForm) =>
  donationsOn(form) && form.donationNoticeKind !== "feststellung_60a";
const donationsMachineSigned = (form: LegalForm) =>
  donationsOn(form) && form.donationSigning === "machine";

/**
 * The wire value of the part "Spenden": null when the club takes no
 * donations. Always sent, because an omitted field keeps the stored value.
 */
function donationsRequest(form: LegalForm): ReceivingBodyRequest | null {
  if (!donationsOn(form)) return null;
  const assessed = donationsWithAssessment(form);
  return {
    assessmentPeriodFrom: assessed
      ? toInteger(form.donationAssessmentFrom)
      : null,
    assessmentPeriodTo: assessed ? toInteger(form.donationAssessmentTo) : null,
    bankAccountHolder: form.donationBankAccountHolder.trim(),
    bic: optionalText(form.donationBic.toUpperCase()),
    city: form.donationCity.trim(),
    countryCode: form.donationCountryCode.trim().toUpperCase(),
    iban: form.donationIban.trim(),
    legalForm: form.donationLegalForm as ReceivingBodyRequest["legalForm"],
    legalName: form.donationLegalName.trim(),
    logo: parseLogo(form.donationLogo),
    machineNotifiedOn: donationsMachineSigned(form)
      ? form.donationMachineNotifiedOn
      : null,
    noticeDate: form.donationNoticeDate,
    noticeKind: form.donationNoticeKind as ReceivingBodyRequest["noticeKind"],
    numberWidth: toInteger(form.donationNumberWidth),
    pledgePrefix: form.donationPledgePrefix.trim().toUpperCase(),
    pledgeText: form.donationPledgeText.trim(),
    postalCode: form.donationPostalCode.trim(),
    purposes: form.donationPurposes.trim(),
    receiptLiabilityText: form.donationReceiptLiabilityText.trim(),
    receiptPrefix: form.donationReceiptPrefix.trim().toUpperCase(),
    signatoryFunction: form.donationSignatoryFunction.trim(),
    signatoryName: form.donationSignatoryName.trim(),
    signing: form.donationSigning as ReceivingBodyRequest["signing"],
    streetLine1: form.donationStreetLine1.trim(),
    taxNumber: form.donationTaxNumber.trim(),
    taxOffice: form.donationTaxOffice.trim(),
  };
}

/**
 * What the browser can say before the server does: rules of the part
 * "Spenden" that span fields. Null when the part is off or in order.
 */
export function donationsProblem(
  form: LegalForm,
): { readonly key: FieldKey; readonly message: string } | null {
  if (!donationsOn(form)) return null;
  if (donationsWithAssessment(form)) {
    const from = toInteger(form.donationAssessmentFrom);
    const to = toInteger(form.donationAssessmentTo);
    const year = (value: number) => value >= 1990 && value <= 2200;
    if (!year(from)) {
      return {
        key: "donationAssessmentFrom",
        message:
          "Bitte geben Sie das erste Jahr des Veranlagungszeitraums vierstellig an.",
      };
    }
    if (!year(to) || to < from) {
      return {
        key: "donationAssessmentTo",
        message:
          "Das letzte Jahr des Veranlagungszeitraums liegt nicht vor dem ersten.",
      };
    }
  }
  const prefixes = [
    form.numberPrefix,
    form.donationPledgePrefix,
    form.donationReceiptPrefix,
  ].map((prefix) => prefix.trim().toUpperCase());
  if (new Set(prefixes).size !== prefixes.length) {
    return {
      key:
        prefixes[1] === prefixes[0]
          ? "donationPledgePrefix"
          : "donationReceiptPrefix",
      message:
        "Die Präfixe für Rechnungen, Spendenzusagen und Zuwendungsbestätigungen müssen sich unterscheiden.",
    };
  }
  for (const key of [
    "donationPledgeText",
    "donationReceiptLiabilityText",
  ] as const) {
    if (form[key].trim().length < 40) {
      return {
        key,
        message:
          "Die Textbausteine für Spenden brauchen mindestens 40 Zeichen.",
      };
    }
  }
  return null;
}

const emptyForm: LegalForm = {
  ...emptyDonations,
  auditRetentionDays: "3650",
  bankAccountHolder: "",
  bic: "",
  city: "",
  commitmentRetentionDays: "3650",
  consentEvidenceRetentionDays: "3650",
  consentTextVersion: "public-order-v1",
  contactRetentionDays: "730",
  countryCode: "DE",
  eInvoiceDecision: "pending",
  eInvoiceEvidenceId: "",
  iban: "",
  imprintContentResponsibleAddress: "",
  imprintContentResponsibleName: "",
  imprintPhone: "",
  imprintEmail: "",
  imprintRegisterCourt: "",
  imprintRegisterNumber: "",
  imprintRepresentatives: "",
  imprintVatId: "",
  invoiceRetentionDays: "3650",
  issuerEmail: "",
  issuerLogo: "",
  legalForm: "",
  legalName: "",
  memberPrivacyNoticeText: MEMBER_PRIVACY_NOTICE_TEMPLATE,
  numberPrefix: "KT",
  numberWidth: "5",
  paymentTermsDays: "14",
  postalCode: "",
  privacyContactEmail: "",
  privacyEvidenceId: "",
  privacyPolicyText: PRIVACY_POLICY_TEMPLATE,
  publicOrderLegalBasis: "",
  publicOrderNoticeText: "",
  streetLine1: "",
  taxEvidenceId: "",
  taxIdentifier: "",
  taxNote: "",
  taxRatePercent: "0",
  taxTreatment: "tax_exempt",
};

// Labels of the activation findings: blockers (only a scope LeonAid lacks)
// and warnings (missing legal parts; the club decides, E-060).
const findingLabels: Record<string, string> = {
  e_invoice_decision_pending:
    "Die E-Rechnungs-Pflicht ist noch nicht entschieden.",
  e_invoice_evidence_missing: "Der Nachweis zur E-Rechnungsentscheidung fehlt.",
  e_invoice_scope_required:
    "E-Rechnungen sind erforderlich; das liegt außerhalb des ERP-light-Piloten.",
  synthetic_or_placeholder_value:
    "Produktive Angaben enthalten noch Test- oder Platzhalterwerte.",
  legal_form_missing: "Die Rechtsform des Trägers ist nicht gewählt.",
  imprint_representatives_missing:
    "Im Impressum fehlen die vertretungsberechtigten Personen.",
  imprint_phone_missing: "Im Impressum fehlt die Telefonnummer.",
  imprint_register_missing:
    "Im Impressum fehlt der Registereintrag (Gericht und Nummer), den die gewählte Rechtsform verlangt.",
  imprint_vat_id_missing:
    "Die Steuerkennung ist eine Umsatzsteuer-ID; sie gehört auch ins Impressum.",
  privacy_policy_missing: "Die Datenschutzerklärung fehlt.",
  member_privacy_notice_missing: "Der Datenschutzhinweis für Mitglieder fehlt.",
  template_placeholder_open:
    "Ein Text enthält noch offene Vorlagen-Platzhalter in [[ ]].",
};

function formFromValues(values: LegalConfigurationValuesResponse): LegalForm {
  return {
    ...donationsFormFromValues(values.donations),
    auditRetentionDays: String(values.retention.auditDays),
    bankAccountHolder: values.bankAccountHolder,
    bic: values.bic ?? "",
    city: values.issuer.city,
    commitmentRetentionDays: String(values.retention.commitmentDays),
    consentEvidenceRetentionDays: String(values.retention.consentEvidenceDays),
    consentTextVersion: values.consentTextVersion,
    contactRetentionDays: String(values.retention.contactDays),
    countryCode: values.issuer.countryCode,
    eInvoiceDecision: values.eInvoiceDecision,
    eInvoiceEvidenceId: values.eInvoiceEvidenceId ?? "",
    iban: values.iban,
    imprintContentResponsibleAddress:
      values.imprintContentResponsibleAddress ?? "",
    imprintContentResponsibleName: values.imprintContentResponsibleName ?? "",
    imprintPhone: values.imprintPhone ?? "",
    imprintEmail: values.imprintEmail ?? "",
    imprintRegisterCourt: values.imprintRegisterCourt ?? "",
    imprintRegisterNumber: values.imprintRegisterNumber ?? "",
    imprintRepresentatives: values.imprintRepresentatives ?? "",
    imprintVatId: values.imprintVatId ?? "",
    invoiceRetentionDays: String(values.retention.invoiceDays),
    issuerEmail: values.issuer.email,
    issuerLogo: logoValue(values.issuer.logo),
    legalForm: values.legalForm ?? "",
    legalName: values.issuer.legalName,
    // Shows what is stored: an empty text stays empty (four-eyes review).
    memberPrivacyNoticeText: values.memberPrivacyNoticeText ?? "",
    numberPrefix: values.numberPrefix,
    numberWidth: String(values.numberWidth),
    paymentTermsDays: String(values.paymentTermsDays),
    postalCode: values.issuer.postalCode,
    privacyContactEmail: values.privacyContactEmail,
    privacyEvidenceId: values.privacyEvidenceId,
    privacyPolicyText: values.privacyPolicyText ?? "",
    publicOrderLegalBasis: values.publicOrderLegalBasis,
    publicOrderNoticeText: values.publicOrderNoticeText,
    streetLine1: values.issuer.streetLine1,
    taxEvidenceId: values.taxEvidenceId,
    taxIdentifier: values.issuer.taxIdentifier,
    taxNote: values.taxNote,
    taxRatePercent: String(values.taxRateBasisPoints / 100),
    taxTreatment: values.taxTreatment,
  };
}

/**
 * The form a new edit starts from: empty privacy texts get the templates.
 * Only an edit seeds them; stored versions are always shown as stored, so
 * the reviewer sees a new policy as new.
 */
function seedForEditing(form: LegalForm): LegalForm {
  return {
    ...form,
    memberPrivacyNoticeText:
      form.memberPrivacyNoticeText || MEMBER_PRIVACY_NOTICE_TEMPLATE,
    privacyPolicyText: form.privacyPolicyText || PRIVACY_POLICY_TEMPLATE,
  };
}

/** Evidence IDs: the server accepts upper case without surrounding spaces. */
function evidenceId(value: string) {
  return value.trim().toUpperCase();
}

/** Optional text: empty means "not applicable" (null on the wire). */
function optionalText(value: string) {
  const trimmed = value.trim();
  return trimmed === "" ? null : trimmed;
}

function toInteger(value: string) {
  return Number.parseInt(value, 10);
}

/** The form value of a logo: the JSON of its reference, "" without one. */
function logoValue(logo: DocumentLogoReference | null | undefined): string {
  return logo ? JSON.stringify(logo) : "";
}

export function parseLogo(value: string): DocumentLogoReference | null {
  if (value === "") return null;
  return JSON.parse(value) as DocumentLogoReference;
}

/** What the version comparison and the read view show for a logo. */
function logoLabel(value: string): string {
  const logo = parseLogo(value);
  if (!logo) return "–";
  const kind = logo.mediaType === "image/png" ? "PNG" : "JPEG";
  return `${kind}, ${logo.width} × ${logo.height} px (${logo.sha256.slice(0, 12)})`;
}

function requestFromForm(
  form: LegalForm,
  revision: number,
): SaveLegalConfigurationDraftRequest {
  return {
    bankAccountHolder: form.bankAccountHolder,
    bic: form.bic || null,
    consentTextVersion: form.consentTextVersion,
    donations: donationsRequest(form),
    eInvoiceDecision: form.eInvoiceDecision,
    eInvoiceEvidenceId: evidenceId(form.eInvoiceEvidenceId) || null,
    expectedRevision: revision,
    iban: form.iban,
    imprintContentResponsibleAddress: optionalText(
      form.imprintContentResponsibleAddress,
    ),
    imprintContentResponsibleName: optionalText(
      form.imprintContentResponsibleName,
    ),
    imprintPhone: optionalText(form.imprintPhone),
    imprintEmail: optionalText(form.imprintEmail),
    imprintRegisterCourt: optionalText(form.imprintRegisterCourt),
    imprintRegisterNumber: optionalText(form.imprintRegisterNumber),
    imprintRepresentatives: optionalText(form.imprintRepresentatives),
    imprintVatId: optionalText(form.imprintVatId.toUpperCase()),
    issuer: {
      city: form.city,
      countryCode: form.countryCode.toUpperCase(),
      email: form.issuerEmail,
      legalName: form.legalName,
      // Always sent: an omitted logo keeps the stored one, null removes it.
      logo: parseLogo(form.issuerLogo),
      postalCode: form.postalCode,
      streetLine1: form.streetLine1,
      taxIdentifier: form.taxIdentifier.toUpperCase(),
    },
    legalForm: (form.legalForm ||
      null) as SaveLegalConfigurationDraftRequest["legalForm"],
    memberPrivacyNoticeText: optionalText(form.memberPrivacyNoticeText),
    numberPrefix: form.numberPrefix.toUpperCase(),
    numberWidth: toInteger(form.numberWidth),
    paymentTermsDays: toInteger(form.paymentTermsDays),
    privacyContactEmail: form.privacyContactEmail,
    privacyEvidenceId: evidenceId(form.privacyEvidenceId),
    privacyPolicyText: optionalText(form.privacyPolicyText),
    publicOrderLegalBasis: form.publicOrderLegalBasis,
    publicOrderNoticeText: form.publicOrderNoticeText,
    retention: {
      auditDays: toInteger(form.auditRetentionDays),
      commitmentDays: toInteger(form.commitmentRetentionDays),
      consentEvidenceDays: toInteger(form.consentEvidenceRetentionDays),
      contactDays: toInteger(form.contactRetentionDays),
      invoiceDays: toInteger(form.invoiceRetentionDays),
    },
    taxEvidenceId: evidenceId(form.taxEvidenceId),
    taxNote: form.taxNote,
    taxRateBasisPoints: Math.round(Number(form.taxRatePercent) * 100),
    taxTreatment: form.taxTreatment,
  };
}

/* ---------- the parts of the configuration ---------- */

interface FieldSpec {
  readonly key: FieldKey;
  readonly label: string;
  readonly hint: string;
  readonly kind?:
    | "checkbox"
    | "date"
    | "email"
    | "logo"
    | "number"
    | "select"
    | "tel"
    | "textarea";
  readonly options?: readonly (readonly [string, string])[];
  readonly placeholder?: string;
  readonly min?: number;
  readonly max?: number;
  readonly step?: string;
  readonly rows?: number;
  readonly wide?: boolean;
  readonly unit?: string;
  readonly optional?: boolean;
  /** Heading above the first field of a run with the same group. */
  readonly group?: string;
  /** The field belongs to the form only while this holds (default always). */
  readonly visible?: (form: LegalForm) => boolean;
  /** A proposed text; the editor offers a button that inserts it. */
  readonly template?: string;
}

const LEGAL_FORM_OPTIONS = [
  ["", "Bitte wählen"],
  ["registered_association", "Eingetragener Verein (e. V.)"],
  ["unregistered_association", "Nicht eingetragener Verein"],
  ["ggmbh", "Gemeinnützige GmbH (gGmbH)"],
  ["gmbh", "GmbH"],
  ["cooperative", "Eingetragene Genossenschaft (eG)"],
  ["foundation", "Stiftung"],
  ["other", "Sonstige"],
] as const;

/** A field of the part "Spenden": shown while the club takes donations. */
const donationField = (
  group: string,
  spec: Omit<FieldSpec, "group">,
): FieldSpec => ({ visible: donationsOn, ...spec, group });

const DONATION_FIELDS: readonly FieldSpec[] = [
  {
    key: "donationsEnabled",
    label: "Der Club nimmt Spenden entgegen",
    hint: "Ohne diesen Teil kann in keiner Aktion eine Spende erfasst werden, und die Bestellformulare zeigen keinen Spendenblock.",
    kind: "checkbox",
    wide: true,
  },
  donationField("Empfangende Körperschaft", {
    key: "donationLegalName",
    label: "Name der Körperschaft",
    hint: "Der vollständige Name der steuerbegünstigten Körperschaft, die Spenden empfängt und Zuwendungsbestätigungen unterschreibt.",
    placeholder: "z. B. Förderverein Lions Club Musterstadt e. V.",
    wide: true,
  }),
  donationField("Empfangende Körperschaft", {
    key: "donationLegalForm",
    label: "Rechtsform",
    hint: "Rechtsform der empfangenden Körperschaft.",
    kind: "select",
    options: LEGAL_FORM_OPTIONS,
  }),
  donationField("Empfangende Körperschaft", {
    key: "donationLogo",
    label: "Logo des Zuwendungsempfängers",
    hint: "Erscheint auf Spendenzusagen und Zuwendungsbestätigungen, auf der Bestätigung oben in der Mitte. PNG oder JPEG, höchstens 2 MiB und 4000 × 4000 Pixel.",
    kind: "logo",
    optional: true,
    wide: true,
  }),
  donationField("Empfangende Körperschaft", {
    key: "donationStreetLine1",
    label: "Anschrift",
    hint: "Straße und Hausnummer der Körperschaft.",
    placeholder: "Marktplatz 1",
  }),
  donationField("Empfangende Körperschaft", {
    key: "donationPostalCode",
    label: "Postleitzahl",
    hint: "Postleitzahl der Körperschaft.",
    placeholder: "12345",
  }),
  donationField("Empfangende Körperschaft", {
    key: "donationCity",
    label: "Ort",
    hint: "Ort der Körperschaft; er steht auch neben dem Datum der Zuwendungsbestätigung.",
    placeholder: "Musterstadt",
  }),
  donationField("Empfangende Körperschaft", {
    key: "donationCountryCode",
    label: "Land",
    hint: "Zweistelliger Ländercode; für Deutschland DE.",
    placeholder: "DE",
  }),
  donationField("Finanzamt und Bescheid", {
    key: "donationTaxOffice",
    label: "Finanzamt",
    hint: "Das Finanzamt, das den Bescheid erlassen hat.",
    placeholder: "Finanzamt Musterstadt",
  }),
  donationField("Finanzamt und Bescheid", {
    key: "donationTaxNumber",
    label: "Steuernummer",
    hint: "Steuernummer der Körperschaft, wie sie im Bescheid steht.",
    placeholder: "123/456/78901",
  }),
  donationField("Finanzamt und Bescheid", {
    key: "donationNoticeKind",
    label: "Art des Bescheids",
    hint: "Der Bescheid, auf den sich die Zuwendungsbestätigung stützt.",
    kind: "select",
    options: [
      ["freistellungsbescheid", "Freistellungsbescheid"],
      ["koerperschaftsteuer_anlage", "Anlage zum Körperschaftsteuerbescheid"],
      ["feststellung_60a", "Feststellungsbescheid nach § 60a AO"],
    ],
  }),
  donationField("Finanzamt und Bescheid", {
    key: "donationNoticeDate",
    label: "Datum des Bescheids",
    hint: "Ist der Bescheid zu alt (§ 63 Abs. 5 AO), stellt LeonAid keine Zuwendungsbestätigung aus.",
    kind: "date",
  }),
  {
    key: "donationAssessmentFrom",
    label: "Veranlagungszeitraum von",
    hint: "Erstes Jahr des letzten Veranlagungszeitraums laut Bescheid.",
    kind: "number",
    min: 1990,
    max: 2200,
    placeholder: "2021",
    group: "Finanzamt und Bescheid",
    visible: donationsWithAssessment,
  },
  {
    key: "donationAssessmentTo",
    label: "Veranlagungszeitraum bis",
    hint: "Letztes Jahr des letzten Veranlagungszeitraums laut Bescheid.",
    kind: "number",
    min: 1990,
    max: 2200,
    placeholder: "2023",
    group: "Finanzamt und Bescheid",
    visible: donationsWithAssessment,
  },
  donationField("Begünstigte Zwecke", {
    key: "donationPurposes",
    label: "Begünstigte Zwecke",
    hint: "Die steuerbegünstigten Zwecke, wörtlich wie im Bescheid.",
    kind: "textarea",
    rows: 2,
    wide: true,
    placeholder:
      "z. B. Förderung der Jugendhilfe, der Bildung und mildtätiger Zwecke",
  }),
  donationField("Spendenkonto", {
    key: "donationBankAccountHolder",
    label: "Kontoinhaber",
    hint: "Name, unter dem das Spendenkonto geführt wird. Es darf ein anderes Konto sein als das der Rechnungen.",
    wide: true,
  }),
  donationField("Spendenkonto", {
    key: "donationIban",
    label: "IBAN",
    hint: "Leerzeichen sind erlaubt; LeonAid speichert die IBAN normalisiert.",
    placeholder: "DE02 1203 0000 0000 2020 51",
  }),
  donationField("Spendenkonto", {
    key: "donationBic",
    label: "BIC",
    hint: "Optional bei inländischen Zahlungen; acht oder elf Zeichen.",
    placeholder: "BYLADEM1001",
    optional: true,
  }),
  donationField("Unterschrift", {
    key: "donationSignatoryName",
    label: "Name der unterzeichnenden Person",
    hint: "Wer die Zuwendungsbestätigung unterschreibt.",
    placeholder: "Erika Mustermann",
  }),
  donationField("Unterschrift", {
    key: "donationSignatoryFunction",
    label: "Funktion",
    hint: "Funktion der unterzeichnenden Person in der Körperschaft.",
    placeholder: "Schatzmeisterin",
  }),
  donationField("Unterschrift", {
    key: "donationSigning",
    label: "Art der Unterschrift",
    hint: "Maschinell erstellte Zuwendungsbestätigungen sind nur zulässig, wenn die Körperschaft das Verfahren ihrem Finanzamt angezeigt hat.",
    kind: "select",
    options: [
      ["by_hand", "eigenhändig"],
      [
        "machine",
        "maschinell (dem Finanzamt angezeigtes Verfahren, R 10b.1 Abs. 4 EStR)",
      ],
    ],
  }),
  {
    key: "donationMachineNotifiedOn",
    label: "Dem Finanzamt angezeigt am",
    hint: "Datum, an dem die Körperschaft das maschinelle Verfahren ihrem Finanzamt angezeigt hat.",
    kind: "date",
    group: "Unterschrift",
    visible: donationsMachineSigned,
  },
  donationField("Nummernkreise", {
    key: "donationPledgePrefix",
    label: "Präfix der Spendenzusagen",
    hint: "Kürzel am Anfang jeder Spendennummer. Es muss sich vom Rechnungspräfix und vom Präfix der Zuwendungsbestätigungen unterscheiden.",
    placeholder: "SP26-",
  }),
  donationField("Nummernkreise", {
    key: "donationReceiptPrefix",
    label: "Präfix der Zuwendungsbestätigungen",
    hint: "Kürzel am Anfang jeder Nummer einer Zuwendungsbestätigung.",
    placeholder: "ZB26-",
  }),
  donationField("Nummernkreise", {
    key: "donationNumberWidth",
    label: "Nummernlänge",
    hint: "Anzahl der Ziffern nach dem Präfix, zum Beispiel 0001.",
    kind: "number",
    min: 3,
    max: 8,
  }),
  donationField("Textbausteine", {
    key: "donationPledgeText",
    label: "Text der Spendenzusage",
    hint: "Steht auf jeder Spendenzusage unter Betrag und Kontoverbindung. 40 bis 2000 Zeichen.",
    kind: "textarea",
    rows: 5,
    wide: true,
    template: DONATION_PLEDGE_TEXT_TEMPLATE,
  }),
  donationField("Textbausteine", {
    key: "donationReceiptLiabilityText",
    label: "Haftungshinweis der Zuwendungsbestätigung",
    hint: "Der Hinweis am Ende jeder Zuwendungsbestätigung. 40 bis 3000 Zeichen. Vor dem ersten echten Einsatz mit dem aktuellen amtlichen Muster vergleichen.",
    kind: "textarea",
    rows: 8,
    wide: true,
    template: DONATION_RECEIPT_LIABILITY_TEMPLATE,
  }),
];

const retentionField = (
  key: FieldKey,
  label: string,
  hint: string,
): FieldSpec => ({
  hint,
  key,
  kind: "number",
  label,
  max: 36500,
  min: 1,
  unit: "Tage",
});

const PARTS = [
  {
    id: "carrier",
    name: "Träger & Anschrift",
    intro:
      "Diese Angaben erscheinen im unveränderlichen Rechnungssnapshot und gelten für die ganze Installation.",
    fields: [
      {
        key: "legalName",
        label: "Name des Trägers",
        hint: "Der vollständige juristische Name des Vereins oder Trägers, genau wie auf Rechnungen.",
        placeholder: "z. B. Förderverein Lions Club Musterstadt e. V.",
        wide: true,
      },
      {
        key: "legalForm",
        label: "Rechtsform",
        hint: "Bestimmt, welcher Registereintrag ins Impressum gehört. LeonAid liest die Rechtsform nicht aus dem Namen.",
        kind: "select",
        options: LEGAL_FORM_OPTIONS,
      },
      {
        key: "issuerEmail",
        label: "Rechnungs-E-Mail",
        hint: "Zentrale Kontaktadresse für Rückfragen zu ausgestellten Rechnungen.",
        kind: "email",
        placeholder: "rechnung@verein.de",
      },
      {
        key: "streetLine1",
        label: "Anschrift",
        hint: "Straße und Hausnummer der ladungsfähigen Anschrift.",
        placeholder: "Musterstraße 12",
      },
      {
        key: "postalCode",
        label: "Postleitzahl",
        hint: "Postleitzahl der Trägeranschrift.",
        placeholder: "86150",
      },
      {
        key: "city",
        label: "Ort",
        hint: "Ort der Trägeranschrift.",
        placeholder: "Augsburg",
      },
      {
        key: "issuerLogo",
        label: "Logo des Vereins",
        hint: "Erscheint oben auf Rechnungen, Stornorechnungen, Spendenzusagen und Zuwendungsbestätigungen. PNG oder JPEG, höchstens 2 MiB und 4000 × 4000 Pixel. Ohne Logo zeigen Rechnungen die LeonAid-Marke.",
        kind: "logo",
        optional: true,
        wide: true,
      },
      {
        key: "countryCode",
        label: "Land",
        hint: "Zweistelliger Ländercode; für Deutschland DE.",
        placeholder: "DE",
      },
      {
        key: "taxIdentifier",
        label: "Steuerkennung",
        hint: "Steuernummer oder Umsatzsteuer-ID, wie von der Steuerberatung bestätigt.",
        placeholder: "z. B. 103/123/45678",
      },
    ],
  },
  {
    id: "imprint",
    name: "Impressum",
    intro:
      "Pflichtangaben nach § 5 DDG für alle öffentlichen Seiten der Installation. Name und Anschrift kommen aus „Träger & Anschrift“, die E-Mail auch, solange hier keine eigene steht.",
    fields: [
      {
        key: "imprintRepresentatives",
        label: "Vertretungsberechtigte",
        hint: "Wer den Verein vertritt, mit Funktion, z. B. der Vorstand nach § 26 BGB.",
        kind: "textarea",
        rows: 2,
        wide: true,
        placeholder:
          "z. B. Vorstand: Erika Muster (Präsidentin), Max Muster (Schatzmeister)",
      },
      {
        key: "imprintPhone",
        label: "Telefon",
        hint: "Zweiter schneller Kontaktweg neben der E-Mail-Adresse.",
        kind: "tel",
        placeholder: "+49 821 123456",
      },
      {
        key: "imprintEmail",
        label: "E-Mail im Impressum",
        hint: "Nur ausfüllen, wenn das Impressum eine andere Adresse nennen soll als die Rechnungen. Rechnungen, Mails an Besteller und das Bestellformular nennen weiter die E-Mail aus „Träger & Anschrift“.",
        kind: "email",
        placeholder: "vorstand@example.org",
        optional: true,
      },
      {
        key: "imprintVatId",
        label: "Umsatzsteuer-ID",
        hint: "Angeben, wenn der Verein eine USt-IdNr. nach § 27a UStG hat; Pflicht, wenn sie als Steuerkennung auf Rechnungen steht.",
        placeholder: "DE123456789",
        optional: true,
      },
      {
        key: "imprintRegisterCourt",
        label: "Registergericht",
        hint: "Pflicht, wenn die Rechtsform ein Register hat (e. V., GmbH, gGmbH, eG): das Registergericht. Zusammen mit der Registernummer angeben.",
        placeholder: "Amtsgericht Augsburg",
        optional: true,
      },
      {
        key: "imprintRegisterNumber",
        label: "Registernummer",
        hint: "Nummer im Register, z. B. VR 1234 (Vereinsregister) oder HRB 5678 (Handelsregister).",
        placeholder: "VR 1234",
        optional: true,
      },
      {
        key: "imprintContentResponsibleName",
        label: "Inhaltlich verantwortlich",
        hint: "Für redaktionelle Inhalte wie Kampagnenseiten und Neuigkeiten (§ 18 Abs. 2 MStV). Zusammen mit der Anschrift angeben.",
        placeholder: "Erika Muster",
        optional: true,
      },
      {
        key: "imprintContentResponsibleAddress",
        label: "Anschrift der verantwortlichen Person",
        hint: "Ladungsfähige Anschrift der inhaltlich verantwortlichen Person.",
        placeholder: "Musterstraße 12, 86150 Augsburg",
        optional: true,
        wide: true,
      },
    ],
  },
  {
    id: "payment",
    name: "Zahlung & Nummernkreis",
    intro: "Konto, Rechnungsnummern und Zahlungsziel auf jeder Rechnung.",
    fields: [
      {
        key: "bankAccountHolder",
        label: "Kontoinhaber",
        hint: "Name, unter dem das Vereinskonto geführt wird.",
        wide: true,
      },
      {
        key: "iban",
        label: "IBAN",
        hint: "Leerzeichen sind erlaubt; LeonAid speichert die IBAN normalisiert.",
        placeholder: "DE02 1203 0000 0000 2020 51",
      },
      {
        key: "bic",
        label: "BIC",
        hint: "Optional bei inländischen Zahlungen; acht oder elf Zeichen.",
        placeholder: "GENODEF1XXX",
        optional: true,
      },
      {
        key: "numberPrefix",
        label: "Rechnungspräfix",
        hint: "Kurzes Kürzel am Anfang jeder Rechnungsnummer.",
        placeholder: "KT",
      },
      {
        key: "numberWidth",
        label: "Nummernlänge",
        hint: "Anzahl der Ziffern nach dem Präfix, zum Beispiel 00001.",
        kind: "number",
        min: 3,
        max: 8,
      },
      {
        key: "paymentTermsDays",
        label: "Zahlungsziel",
        hint: "Zeit zwischen Rechnungsdatum und gewünschtem Zahlungseingang.",
        kind: "number",
        min: 1,
        max: 120,
        unit: "Tage",
      },
    ],
  },
  {
    id: "tax",
    name: "Steuern",
    intro:
      "Nur entsprechend der schriftlichen steuerlichen Einordnung ausfüllen.",
    fields: [
      {
        key: "taxTreatment",
        label: "Umsatzsteuer",
        hint: "Die bestätigte steuerliche Behandlung.",
        kind: "select",
        options: [
          ["tax_exempt", "Steuerbefreit"],
          ["small_business", "Kein Ausweis nach § 19 UStG"],
          ["standard_vat", "Regelbesteuerung"],
        ],
      },
      {
        key: "taxRatePercent",
        label: "Steuersatz",
        hint: "Nur bei Regelbesteuerung größer als 0; sonst 0.",
        kind: "number",
        min: 0,
        max: 100,
        step: "0.01",
        unit: "%",
      },
      {
        key: "taxNote",
        label: "Steuerhinweis",
        hint: "Der bestätigte Hinweis, der auf jeder Rechnung zur steuerlichen Behandlung erscheint.",
        kind: "textarea",
        rows: 3,
        wide: true,
        placeholder: "z. B. Kein Ausweis von Umsatzsteuer aufgrund …",
      },
      {
        key: "taxEvidenceId",
        label: "Nachweis der Steuerfreigabe",
        hint: "Referenz auf Protokoll, Datei oder Ticket der fachlichen Steuerfreigabe; keine vertraulichen Inhalte.",
        placeholder: "z. B. STEUER-2026-01",
        wide: true,
      },
    ],
  },
  {
    id: "donations",
    name: "Spenden",
    intro:
      "Die Körperschaft, die Spenden empfängt. Sie darf eine andere juristische Person sein als der Rechnungssteller, oft der Förderverein; Spendenzusage und Zuwendungsbestätigung zeigen ihre Angaben.",
    fields: DONATION_FIELDS,
  },
  {
    id: "privacy",
    name: "Datenschutz",
    intro:
      "Die installationsweite Grundlage. Auskunft, Sperre und Anonymisierung einzelner Personen finden Sie unter System › Datenschutz.",
    fields: [
      {
        key: "publicOrderLegalBasis",
        label: "Rechtsgrundlage für öffentliche Bestellungen",
        hint: "Beschreibt knapp, auf welcher Rechtsgrundlage öffentliche Bestellungen verarbeitet werden.",
        kind: "textarea",
        rows: 2,
        wide: true,
        placeholder: "z. B. Vertragserfüllung nach Art. 6 Abs. 1 lit. b DSGVO",
      },
      {
        key: "publicOrderNoticeText",
        label: "Datenschutzhinweis im Bestellformular",
        hint: "Dieser Text wird im öffentlichen Bestellformular angezeigt und mit der Bestellung nachweisbar versioniert.",
        kind: "textarea",
        rows: 6,
        wide: true,
        placeholder:
          "Zweck, Empfänger, Speicherdauer und Kontaktmöglichkeit in klarer Sprache.",
      },
      {
        key: "consentTextVersion",
        label: "Textversion",
        hint: "Stabile Kennung des angezeigten Textes, zum Beispiel public-order-v1.",
        placeholder: "public-order-v1",
      },
      {
        key: "privacyContactEmail",
        label: "Datenschutz-Kontakt",
        hint: "Kontaktadresse für Datenschutzanfragen betroffener Personen.",
        kind: "email",
        placeholder: "datenschutz@verein.de",
      },
      {
        key: "privacyEvidenceId",
        label: "Nachweis der Datenschutzfreigabe",
        hint: "Referenz auf die dokumentierte Datenschutzprüfung; keine personenbezogenen oder vertraulichen Inhalte.",
        placeholder: "z. B. DATENSCHUTZ-2026-01",
        wide: true,
      },
    ],
  },
  {
    id: "privacy-page",
    name: "Datenschutzerklärung",
    intro:
      "Die öffentliche Seite /datenschutz für alle Besucher und Mitglieder. Die Vorlagen beschreiben nur, was LeonAid selbst tut; Angaben in [[ ]] muss der Verein ergänzen, sonst lässt sich die Version produktiv nicht aktivieren.",
    fields: [
      {
        key: "privacyPolicyText",
        label: "Datenschutzerklärung",
        hint: "Absätze durch eine Leerzeile trennen. „## “ am Zeilenanfang beginnt eine Überschrift, „- “ einen Listenpunkt.",
        kind: "textarea",
        rows: 18,
        wide: true,
      },
      {
        key: "memberPrivacyNoticeText",
        label: "Datenschutzhinweis für Mitglieder",
        hint: "Erscheint auf /datenschutz im Abschnitt für Mitglieder, verlinkt aus Verwaltung und Akquise-App. Er nennt auch, was die Akquise-App auf dem Gerät speichert.",
        kind: "textarea",
        rows: 14,
        wide: true,
      },
    ],
  },
  {
    id: "retention",
    name: "Aufbewahrungsfristen",
    intro:
      "Die Werte sind Tage. Vorbefüllte Vorschläge sind nicht automatisch rechtlich freigegeben.",
    fields: [
      retentionField(
        "invoiceRetentionDays",
        "Rechnungen",
        "Aufbewahrung ausgestellter Rechnungen und ihrer Dokumente.",
      ),
      retentionField(
        "commitmentRetentionDays",
        "Bestellungen & Zusagen",
        "Bestell- und Zusagedaten ohne Rechnungsbindung.",
      ),
      retentionField(
        "contactRetentionDays",
        "Kontakte",
        "Kontaktdaten nach Ende des aktiven Akquisezwecks.",
      ),
      retentionField(
        "consentEvidenceRetentionDays",
        "Einwilligungsnachweise",
        "Nachweise zu Hinweistexten, Einwilligungen und Sperren.",
      ),
      retentionField(
        "auditRetentionDays",
        "Protokoll",
        "Nachvollziehbarkeit sicherheitsrelevanter Änderungen.",
      ),
    ],
  },
  {
    id: "e-invoice",
    name: "E-Rechnung",
    intro:
      "Ist eine E-Rechnung erforderlich, stoppt LeonAid sichtbar statt mit einer stillen Teillösung. Solange das nicht geprüft ist, weist LeonAid darauf hin.",
    fields: [
      {
        key: "eInvoiceDecision",
        label: "E-Rechnung",
        hint: "Entscheidung aus der fachlichen Prüfung.",
        kind: "select",
        options: [
          ["pending", "Noch zu prüfen"],
          ["not_required", "Nicht erforderlich"],
          ["required", "Erforderlich"],
        ],
      },
      {
        key: "eInvoiceEvidenceId",
        label: "Nachweis-ID der Entscheidung",
        hint: "Referenz auf die dokumentierte Entscheidung. Solange die Entscheidung offen ist, bleibt das Feld leer; aktivieren lässt sich die Version erst mit Nachweis.",
        placeholder: "z. B. ERECHNUNG-2026-01",
        optional: true,
      },
    ],
  },
] as const satisfies readonly {
  readonly id: string;
  readonly name: string;
  readonly intro: string;
  readonly fields: readonly FieldSpec[];
}[];

type Part = (typeof PARTS)[number];
export type LegalPartId = Part["id"];

/** `/admin/legal[/<part>]` → the part shown; unknown parts fall back. */
export function legalPart(pathname: string): LegalPartId {
  const id = pathname.replace(/\/+$/, "").split(adminHref("legal/"))[1];
  return PARTS.find((part) => part.id === id)?.id ?? PARTS[0].id;
}

function earlierVersions(newest: number): string {
  return newest === 2 ? "Version 1" : `Version 1 bis ${newest - 1}`;
}

const isVisible = (spec: FieldSpec, form: LegalForm) =>
  spec.visible?.(form) ?? true;

/** The fields of a part that belong to this form, in list order. */
function visibleFields(part: Part, form: LegalForm): readonly FieldSpec[] {
  return part.fields.filter((spec: FieldSpec) => isVisible(spec, form));
}

/** Runs of fields under the same group heading. */
function fieldGroups(fields: readonly FieldSpec[]) {
  const groups: { group: string | undefined; fields: FieldSpec[] }[] = [];
  for (const spec of fields) {
    const last = groups.at(-1);
    if (last && last.group === spec.group) last.fields.push(spec);
    else groups.push({ group: spec.group, fields: [spec] });
  }
  return groups;
}

function shown(spec: FieldSpec, form: LegalForm): string {
  if (!isVisible(spec, form)) return "–";
  const raw = form[spec.key];
  if (spec.kind === "checkbox") return raw === "true" ? "Ja" : "Nein";
  if (spec.kind === "logo") return logoLabel(raw);
  if (raw === "") return "–";
  if (spec.kind === "date") return formatDate(raw);
  const option = spec.options?.find(([value]) => value === raw);
  if (option) return option[1];
  return spec.unit ? `${raw} ${spec.unit}` : raw;
}

function changedFields(
  part: Part,
  before: LegalForm | null,
  after: LegalForm | null,
): readonly FieldSpec[] {
  if (!after) return [];
  // A field hidden in both versions is not part of either.
  return part.fields.filter(
    (spec: FieldSpec) =>
      (isVisible(spec, after) || (before && isVisible(spec, before))) &&
      (!before || shown(spec, before) !== shown(spec, after)),
  );
}

/** The first required field left empty, in list order. */
export function firstMissingField(
  form: LegalForm,
): { readonly part: Part; readonly spec: FieldSpec } | null {
  for (const part of PARTS) {
    for (const spec of part.fields as readonly FieldSpec[]) {
      if (
        !spec.optional &&
        isVisible(spec, form) &&
        form[spec.key].trim() === ""
      ) {
        return { part, spec };
      }
    }
  }
  return null;
}

const fieldId = (key: FieldKey) => `legal-field-${key}`;

export interface LegalConfigurationPageProps {
  readonly client: LeonAidApiClient;
  readonly identity: CurrentIdentityResponse;
}

/**
 * Rechtliches (prototype pages/Legal.tsx): the installation's legal basis,
 * shown part by part. Changes start as a draft and become effective only
 * after a second system admin approves them (four eyes). The server
 * enforces that rule; this page only explains it and hides the approval
 * from the author.
 */
export function LegalConfigurationPage({
  client,
  identity,
}: LegalConfigurationPageProps) {
  const queryClient = useQueryClient();
  const toast = useOptionalToast();
  const discard = useDiscardDialog("Sie");
  const approveFormId = useId();
  const href = useLocationHref();
  const partId = legalPart(href.split("?")[0] ?? "");
  const part = PARTS.find((item) => item.id === partId)!;

  const [form, setForm] = useState<LegalForm | null>(null);
  const [baseline, setBaseline] = useState<LegalForm | null>(null);
  const [approvalEvidence, setApprovalEvidence] = useState("");
  const [confirmActivate, setConfirmActivate] = useState(false);
  const [error, setError] = useState<ActionErrorMessage>();

  const configuration = useQuery({
    queryFn: () => client.getLegalConfiguration(),
    queryKey: ["legal-configuration"],
  });
  const loadError = useActionErrorMessage(configuration.error);

  const editing = form !== null;
  const dirty = editing && JSON.stringify(form) !== JSON.stringify(baseline);
  useLeaveGuard(dirty);

  const applyState = (state: LegalConfigurationStateResponse) =>
    queryClient.setQueryData(["legal-configuration"], state);
  const failed = (cause: unknown) => setError(actionErrorMessage(cause));

  const save = useMutation({
    mutationFn: (values: LegalForm) => {
      if (!configuration.data) throw new Error("Konfiguration fehlt.");
      return client.saveLegalConfigurationDraft(
        requestFromForm(values, configuration.data.revision),
      );
    },
    onSuccess: (state) => {
      applyState(state);
      setForm(null);
      setBaseline(null);
      setError(undefined);
      toast?.show({
        title: `Entwurf Version ${state.draft?.version ?? ""} gespeichert. Eine zweite Person muss ihn freigeben.`,
        tone: "success",
      });
    },
    onError: failed,
  });
  const approve = useMutation({
    mutationFn: () => {
      const state = configuration.data;
      if (!state?.draft) throw new Error("Entwurf fehlt.");
      return client.approveLegalConfigurationDraft(state.draft.id, {
        evidenceId: evidenceId(approvalEvidence),
        expectedRevision: state.revision,
      });
    },
    onSuccess: (state) => {
      applyState(state);
      setApprovalEvidence("");
      setError(undefined);
      toast?.show({ title: "Entwurf freigegeben.", tone: "success" });
    },
    onError: failed,
  });
  const activate = useMutation({
    mutationFn: () => {
      const state = configuration.data;
      if (!state?.draft) throw new Error("Entwurf fehlt.");
      return client.activateLegalConfigurationDraft(state.draft.id, {
        expectedRevision: state.revision,
      });
    },
    onSuccess: (state) => {
      applyState(state);
      setConfirmActivate(false);
      setError(undefined);
      toast?.show({
        title: `Version ${state.active?.version ?? ""} ist aktiv.`,
        tone: "success",
      });
    },
    onError: async (cause) => {
      setConfirmActivate(false);
      if (
        cause instanceof ApiError &&
        cause.detail.code === "legal_configuration_activation_blocked"
      ) {
        // The server lists codes; show the labelled blockers of the
        // current draft instead.
        const refreshed = await configuration.refetch();
        const blockers = refreshed.data?.draft?.values.activationBlockers ?? [];
        setError({
          code: cause.detail.code,
          conflict: true,
          message: blockers.length
            ? `Nicht aktivierbar: ${blockers
                .map((blocker) => findingLabels[blocker] ?? blocker)
                .join(" ")}`
            : "Die Version ist noch nicht aktivierbar. Bitte laden Sie die Seite neu.",
          requestId: cause.detail.requestId,
        });
        return;
      }
      failed(cause);
    },
  });

  const go = useCallback((next: LegalPartId) => {
    const path = `${ADMIN_BASE}legal/${next}`;
    if (window.location.pathname !== path) {
      navigateInPage(`${path}${window.location.search}`, { replace: true });
    }
  }, []);
  const index = PARTS.findIndex((item) => item.id === partId);
  useHotkeys(
    [
      {
        keys: "j",
        label: "Nächster Bereich",
        group: "Rechtliches",
        run: () => go(PARTS[Math.min(PARTS.length - 1, index + 1)]!.id),
      },
      {
        keys: "k",
        label: "Vorheriger Bereich",
        group: "Rechtliches",
        run: () => go(PARTS[Math.max(0, index - 1)]!.id),
      },
    ],
    [go, index],
  );

  const state = configuration.data;
  const startEditing = useCallback(() => {
    if (!state) return;
    const source = state.draft ?? state.active;
    const values = seedForEditing(
      source ? formFromValues(source.values) : emptyForm,
    );
    setForm(values);
    setBaseline(values);
    setError(undefined);
  }, [state]);
  useContextCommands(
    useMemo(
      () =>
        state && !editing
          ? [
              {
                id: "legal:edit",
                label: state.draft
                  ? "Rechtliches: Entwurf bearbeiten"
                  : "Rechtliches: Neuen Entwurf beginnen",
                group: "Rechtliches",
                run: startEditing,
              },
            ]
          : [],
      [editing, startEditing, state],
    ),
  );

  async function cancelEditing() {
    if (dirty && !(await discard.confirmDiscard())) return;
    setForm(null);
    setBaseline(null);
  }

  function submitDraft(event: FormEvent) {
    event.preventDefault();
    if (!form) return;
    // Only the shown part's fields are in the page, so the browser cannot
    // check the others; open the part with the first empty field instead.
    const missing = firstMissingField(form);
    if (missing) {
      setError({
        code: null,
        conflict: false,
        message: `Bitte füllen Sie „${missing.spec.label}“ im Bereich ${missing.part.name} aus.`,
        requestId: null,
      });
      go(missing.part.id);
      window.requestAnimationFrame(() =>
        document.getElementById(fieldId(missing.spec.key))?.focus(),
      );
      return;
    }
    const problem = donationsProblem(form);
    if (problem) {
      setError({
        code: null,
        conflict: false,
        message: problem.message,
        requestId: null,
      });
      go("donations");
      window.requestAnimationFrame(() =>
        document.getElementById(fieldId(problem.key))?.focus(),
      );
      return;
    }
    save.mutate(form);
  }

  if (configuration.isPending) {
    return (
      <div className="legal">
        <LegalHeader count="Wird geladen …" />
        <SkeletonRows rows={6} />
      </div>
    );
  }
  if (configuration.isError || !state) {
    const forbidden =
      configuration.error instanceof ApiError &&
      configuration.error.status === 403;
    return (
      <div className="legal">
        <LegalHeader count="" />
        <ErrorState
          onRetry={forbidden ? undefined : () => void configuration.refetch()}
          title={
            forbidden
              ? "Nur für System-Admins"
              : "Rechtliche Angaben nicht erreichbar"
          }
        >
          {forbidden
            ? "Diese Angaben gelten für die gesamte LeonAid-Installation."
            : (loadError?.message ??
              "Die Konfiguration konnte gerade nicht geladen werden.")}
        </ErrorState>
      </div>
    );
  }

  const { active, draft, draftApproval } = state;
  const activeForm = active ? formFromValues(active.values) : null;
  const draftForm = draft ? formFromValues(draft.values) : null;
  const authoredByViewer = draft?.createdByUserId === identity.userId;
  const blockers = draft?.values.activationBlockers ?? [];
  const warnings = draft?.values.activationWarnings ?? [];
  // The active version can lack legal parts (activated with warnings, or
  // before newer fields such as the Impressum of migration 0054); say so.
  const activeWarnings = active?.values.activationWarnings ?? [];
  const changedParts = new Set(
    PARTS.filter(
      (item) => changedFields(item, activeForm, draftForm).length,
    ).map((item) => item.id),
  );
  const changes = changedFields(part, activeForm, draftForm);
  const current = activeForm ?? emptyForm;

  const headerCount = draft
    ? draftApproval
      ? `Entwurf Version ${draft.version} freigegeben, Aktivierung offen`
      : `Entwurf Version ${draft.version} wartet auf Freigabe`
    : "Keine offenen Entwürfe";

  return (
    <div className="legal" data-testid="legal-page">
      <LegalHeader count={headerCount} />
      <p className="small muted legal-intro">
        Angaben, die rechtlich wirken, ändern sich nur nach dem
        Vier-Augen-Prinzip: Eine Person entwirft, eine zweite gibt frei. Jede
        Version bleibt nachvollziehbar.
      </p>

      {active && activeWarnings.length ? (
        <div
          className="callout tone-warn legal-active-blockers"
          data-testid="legal-active-warnings"
          role="status"
        >
          <Icon icon={CircleAlert} size={16} />
          <span>
            <strong>
              Die aktive Version {active.version} ist unvollständig:
            </strong>{" "}
            {activeWarnings
              .map((warning) => findingLabels[warning] ?? warning)
              .join(" ")}{" "}
            Ob die Angaben so genügen, entscheidet der Verein. Zum Ergänzen
            legen Sie einen neuen Entwurf an, lassen ihn freigeben und
            aktivieren ihn.
          </span>
        </div>
      ) : null}

      {error ? (
        <StatusMessage className="legal-error" tone="error">
          <strong>Änderung nicht abgeschlossen</strong>
          <p>{error.message}</p>
        </StatusMessage>
      ) : null}

      <div className="legal-layout">
        <nav
          aria-label="Bereiche der rechtlichen Angaben"
          className="legal-list"
        >
          <ul>
            {PARTS.map((item) => {
              const changed = changedParts.has(item.id);
              return (
                <li key={item.id}>
                  <a
                    aria-current={item.id === partId ? "page" : undefined}
                    className={
                      item.id === partId ? "legal-item is-active" : "legal-item"
                    }
                    href={`${ADMIN_BASE}legal/${item.id}`}
                    onClick={(event) => {
                      event.preventDefault();
                      go(item.id);
                    }}
                  >
                    <StatusIcon
                      label={
                        changed ? "Entwurf wartet" : active ? "Aktiv" : "Offen"
                      }
                      status={changed ? "review" : active ? "done" : "open"}
                    />
                    <span className="legal-item-name">{item.name}</span>
                    <span className="legal-item-meta small muted">
                      {active ? `v${active.version}` : "noch nicht aktiv"}
                      {changed && draft ? ` · Entwurf v${draft.version}` : ""}
                    </span>
                  </a>
                </li>
              );
            })}
          </ul>
        </nav>

        <section aria-labelledby="legal-title" className="legal-detail">
          <header className="legal-detail-header">
            <h2 id="legal-title">{part.name}</h2>
            {active ? (
              <Badge icon={CheckCircle2} tone="ok">
                Version {active.version} aktiv
              </Badge>
            ) : (
              <Badge icon={CircleAlert} tone="warn">
                Noch keine aktive Version
              </Badge>
            )}
          </header>
          <p className="small muted">{part.intro}</p>

          {editing ? (
            <form
              aria-labelledby="legal-edit-title"
              className="panel"
              data-testid="legal-editor"
              onSubmit={submitDraft}
            >
              <header className="panel-header">
                <h3 className="cluster" id="legal-edit-title">
                  <Icon icon={FilePen} size={16} />
                  {draft
                    ? `Entwurf Version ${draft.version} bearbeiten`
                    : "Neuer Entwurf"}
                </h3>
                {dirty ? <Badge tone="warn">Nicht gespeichert</Badge> : null}
              </header>
              <div className="panel-pad legal-fields">
                {fieldGroups(visibleFields(part, form)).map((run) => (
                  <Fragment key={run.group ?? run.fields[0]!.key}>
                    {run.group ? (
                      <h4 className="legal-sub legal-field is-wide">
                        {run.group}
                      </h4>
                    ) : null}
                    {run.fields.map((spec) => (
                      <LegalField
                        client={client}
                        disabled={
                          spec.key === "taxRatePercent" &&
                          form.taxTreatment !== "standard_vat"
                        }
                        key={spec.key}
                        onChange={(value) =>
                          setForm((prev) =>
                            prev ? { ...prev, [spec.key]: value } : prev,
                          )
                        }
                        spec={spec}
                        value={form[spec.key]}
                      />
                    ))}
                  </Fragment>
                ))}
              </div>
              <footer className="panel-pad legal-edit-footer">
                <p className="small muted">
                  Gespeichert wird der ganze Entwurf mit allen Bereichen. Die
                  aktive Version bleibt unverändert, bis eine zweite Person
                  freigibt und die Version aktiviert wird.
                </p>
                <div className="cluster">
                  <Button
                    disabled={save.isPending}
                    onClick={() => void cancelEditing()}
                    variant="ghost"
                  >
                    Abbrechen
                  </Button>
                  <Button
                    icon={Save}
                    loading={save.isPending}
                    type="submit"
                    variant="primary"
                  >
                    Als Entwurf speichern
                  </Button>
                </div>
              </footer>
            </form>
          ) : draft ? (
            <div className="panel legal-draft" data-testid="legal-draft">
              <header className="panel-header">
                <h3 className="cluster">
                  <Icon icon={FilePen} size={16} />
                  Entwurf Version {draft.version}
                </h3>
                {draftApproval ? (
                  <Badge icon={ShieldCheck} tone="ok">
                    Freigegeben
                  </Badge>
                ) : (
                  <Badge icon={Clock} tone="warn">
                    Wartet auf zweite Freigabe
                  </Badge>
                )}
              </header>
              <div className="panel-pad stack">
                <DetailProps
                  items={[
                    {
                      label: "Geändert von",
                      value: draft.createdByDisplayName,
                    },
                    { label: "Am", value: formatDateTime(draft.createdAt) },
                    {
                      label: "Geänderte Bereiche",
                      value: changedParts.size
                        ? PARTS.filter((item) => changedParts.has(item.id))
                            .map((item) => item.name)
                            .join(", ")
                        : "Keine Abweichung zur aktiven Version",
                    },
                  ]}
                />
                <div>
                  <h4 className="legal-sub">Änderungen in diesem Bereich</h4>
                  {changes.length ? (
                    <div aria-label="Änderungen" className="diff" role="group">
                      {changes.map((spec) => (
                        <div className="diff-pair" key={spec.key}>
                          <p className="diff-label small muted">{spec.label}</p>
                          {activeForm ? (
                            <p className="diff-line is-removed">
                              <span className="sr-only">Bisher: </span>
                              <span aria-hidden="true">−</span>{" "}
                              {shown(spec, activeForm)}
                            </p>
                          ) : null}
                          <p className="diff-line is-added">
                            <span className="sr-only">Neu: </span>
                            <span aria-hidden="true">+</span>{" "}
                            {shown(spec, draftForm!)}
                          </p>
                        </div>
                      ))}
                    </div>
                  ) : (
                    <p className="small muted">
                      In diesem Bereich übernimmt der Entwurf die aktiven
                      Angaben.
                    </p>
                  )}
                </div>
                <div>
                  <h4 className="legal-sub">Freigaben</h4>
                  <ol className="approvals" data-testid="legal-approvals">
                    <li className="approval">
                      <StatusIcon label="Erledigt" status="done" />
                      <span>
                        1. Entwurf erstellt von {draft.createdByDisplayName}
                      </span>
                    </li>
                    <li className="approval">
                      <StatusIcon
                        label={draftApproval ? "Erledigt" : "Offen"}
                        status={draftApproval ? "done" : "open"}
                      />
                      <span>
                        {draftApproval
                          ? `2. Freigegeben von ${draftApproval.approvedByDisplayName} am ${formatDateTime(draftApproval.approvedAt)} · Nachweis ${draftApproval.evidenceId}`
                          : "2. Freigabe durch eine zweite Person mit Systemverwaltung"}
                      </span>
                    </li>
                    <li className="approval">
                      <StatusIcon label="Offen" status="open" />
                      <span>
                        3. Aktivierung: erst dann gilt die neue Version
                      </span>
                    </li>
                  </ol>
                </div>
                {blockers.length ? (
                  <div
                    className="callout tone-warn"
                    data-testid="legal-blockers"
                  >
                    <Icon icon={CircleAlert} size={16} />
                    <span>
                      <strong>Nicht aktivierbar:</strong>{" "}
                      {blockers
                        .map((blocker) => findingLabels[blocker] ?? blocker)
                        .join(" ")}
                    </span>
                  </div>
                ) : null}
                {warnings.length ? (
                  <div
                    className="callout tone-warn"
                    data-testid="legal-warnings"
                  >
                    <Icon icon={CircleAlert} size={16} />
                    <span>
                      <strong>Vor dem Livegang prüfen:</strong>{" "}
                      {warnings
                        .map((warning) => findingLabels[warning] ?? warning)
                        .join(" ")}{" "}
                      Die Aktivierung ist trotzdem möglich; für vollständige
                      Rechtstexte ist der Verein verantwortlich.
                    </span>
                  </div>
                ) : null}
                {authoredByViewer && !draftApproval ? (
                  <div
                    className="callout tone-warn"
                    data-testid="legal-author-lock"
                  >
                    <Icon icon={Lock} size={16} />
                    <span>
                      {identity.displayName}, Sie haben diesen Entwurf erstellt.
                      Freigeben muss eine andere Person mit Systemverwaltung.
                    </span>
                  </div>
                ) : null}

                {!draftApproval && !authoredByViewer ? (
                  <form
                    className="stack"
                    id={approveFormId}
                    onSubmit={(event) => {
                      event.preventDefault();
                      if (approvalEvidence.trim().length >= 3) approve.mutate();
                    }}
                  >
                    <Field
                      hint="Nur eine Referenz auf die fachliche Prüfung eintragen, keine vertraulichen Inhalte. Großbuchstaben, Ziffern und . _ : -"
                      label="Nachweis-ID der Freigabe"
                      required
                    >
                      <Input
                        autoComplete="off"
                        onChange={(event) =>
                          setApprovalEvidence(event.target.value)
                        }
                        placeholder="z. B. FREIGABE-2026-01"
                        value={approvalEvidence}
                      />
                    </Field>
                    <NextStep
                      action={
                        <Button
                          disabled={approvalEvidence.trim().length < 3}
                          form={approveFormId}
                          icon={ShieldCheck}
                          loading={approve.isPending}
                          type="submit"
                          variant="primary"
                        >
                          Entwurf freigeben
                        </Button>
                      }
                      alternatives={
                        <Button onClick={startEditing} variant="ghost">
                          Entwurf bearbeiten
                        </Button>
                      }
                      consequence={`Sie bestätigen als zweite Person die Änderungen von ${draft.createdByDisplayName}. Danach kann Version ${draft.version} aktiviert werden.`}
                      data-testid="legal-next-step"
                    />
                  </form>
                ) : draftApproval && blockers.length === 0 ? (
                  <NextStep
                    action={
                      <Button
                        icon={CheckCircle2}
                        loading={activate.isPending}
                        onClick={() => setConfirmActivate(true)}
                        variant="primary"
                      >
                        Version {draft.version} aktivieren
                      </Button>
                    }
                    consequence={`Version ${draft.version} gilt danach für alle neuen Rechnungen und Bestellungen.`}
                    data-testid="legal-next-step"
                  />
                ) : draftApproval ? (
                  <NextStep
                    action={
                      <Button
                        icon={FilePen}
                        onClick={startEditing}
                        variant="primary"
                      >
                        Entwurf bearbeiten
                      </Button>
                    }
                    consequence="Beheben Sie die offenen Punkte im Entwurf. Ein neuer Entwurf braucht wieder eine zweite Freigabe."
                    data-testid="legal-next-step"
                  />
                ) : (
                  <div className="cluster">
                    <Button
                      icon={FilePen}
                      onClick={startEditing}
                      variant="secondary"
                    >
                      Entwurf bearbeiten
                    </Button>
                  </div>
                )}
              </div>
            </div>
          ) : (
            <div className="panel panel-pad">
              <EmptyState
                action={
                  <Button
                    icon={FilePen}
                    onClick={startEditing}
                    variant="primary"
                  >
                    Neuen Entwurf beginnen
                  </Button>
                }
                description={
                  active
                    ? `Version ${active.version} ist aktiv. Änderungen beginnen als Entwurf und werden erst nach zweiter Freigabe wirksam.`
                    : "Es gibt noch keine aktive Grundlage. Legen Sie einen Entwurf an; eine zweite Person gibt ihn frei."
                }
                icon={FilePen}
                title="Kein offener Entwurf"
              />
            </div>
          )}

          {!editing ? (
            <section aria-labelledby="legal-current-title" className="panel">
              <header className="panel-header">
                <h3 id="legal-current-title">
                  {active
                    ? `Geltende Angaben · Version ${active.version}`
                    : "Geltende Angaben"}
                </h3>
              </header>
              <div className="panel-pad">
                {active ? (
                  <div className="stack" data-testid="legal-current">
                    {fieldGroups(visibleFields(part, current)).map((run) => (
                      <div key={run.group ?? run.fields[0]!.key}>
                        {run.group ? (
                          <h4 className="legal-sub">{run.group}</h4>
                        ) : null}
                        <DetailProps
                          items={run.fields.map((spec) => ({
                            label: spec.label,
                            value: shown(spec, current),
                          }))}
                        />
                      </div>
                    ))}
                  </div>
                ) : (
                  <p className="small muted">Noch keine Version aktiv.</p>
                )}
              </div>
            </section>
          ) : null}

          <section
            aria-labelledby="legal-history-title"
            className="legal-history"
          >
            <h3 className="cluster legal-sub" id="legal-history-title">
              <Icon icon={History} size={16} /> Versionen
            </h3>
            <ol className="timeline" data-testid="legal-versions">
              {draft ? (
                <li>
                  <span>
                    Version {draft.version} · Entwurf
                    <time dateTime={draft.createdAt}>
                      {formatDateTime(draft.createdAt)} ·{" "}
                      {draft.createdByDisplayName}
                    </time>
                  </span>
                </li>
              ) : null}
              {active ? (
                <li>
                  <span>
                    Version {active.version} · aktiv
                    <time dateTime={active.createdAt}>
                      erstellt {formatDateTime(active.createdAt)} ·{" "}
                      {active.createdByDisplayName}
                    </time>
                  </span>
                </li>
              ) : null}
              {/* Older numbers include drafts that were never in force, so
                  they are named neutrally; there is no history API yet. */}
              {(active?.version ?? draft?.version ?? 1) > 1 ? (
                <li>
                  <span>
                    {earlierVersions(active?.version ?? draft!.version)}
                    <time>
                      frühere Versionen, ohne Verlauf in dieser Ansicht
                    </time>
                  </span>
                </li>
              ) : null}
            </ol>
          </section>
          <p className="callout small">
            <Icon icon={Info} size={16} />
            <span>
              Bereits ausgestellte Rechnungen behalten die Angaben der Version,
              die beim Ausstellen galt.
            </span>
          </p>
        </section>
      </div>

      <ConfirmDialog
        confirmLabel="Jetzt aktivieren"
        description={`Version ${draft?.version ?? ""} wird sofort wirksam und gilt für alle neuen Rechnungen und Bestellungen. Die bisherige Version bleibt im Verlauf erhalten.`}
        onConfirm={() => activate.mutate()}
        onOpenChange={(open) => {
          if (!open && !activate.isPending) setConfirmActivate(false);
        }}
        open={confirmActivate}
        pending={activate.isPending}
        title={`Version ${draft?.version ?? ""} aktivieren?`}
      />
      {discard.dialog}
    </div>
  );
}

function LegalHeader({ count }: { readonly count: string }) {
  return (
    <header className="page-header">
      <div className="page-heading">
        <h1>Rechtliches</h1>
        {count ? <span className="page-count">{count}</span> : null}
      </div>
    </header>
  );
}

function LegalField({
  client,
  disabled,
  onChange,
  spec,
  value,
}: {
  readonly client: LeonAidApiClient;
  readonly disabled?: boolean;
  readonly onChange: (value: string) => void;
  readonly spec: FieldSpec;
  readonly value: string;
}) {
  if (spec.kind === "logo") {
    return (
      <LogoField
        client={client}
        disabled={disabled}
        onChange={onChange}
        spec={spec}
        value={value}
      />
    );
  }
  const common = {
    disabled,
    onChange: (
      event: ChangeEvent<
        HTMLInputElement | HTMLSelectElement | HTMLTextAreaElement
      >,
    ) => onChange(event.target.value),
    value,
  };
  if (spec.kind === "checkbox") {
    return (
      <div className="field legal-field is-wide">
        <label className="checkbox">
          <input
            checked={value === "true"}
            data-testid={fieldId(spec.key)}
            disabled={disabled}
            id={fieldId(spec.key)}
            onChange={(event) => onChange(String(event.target.checked))}
            type="checkbox"
          />
          {spec.label}
        </label>
        <p className="field-hint">{spec.hint}</p>
      </div>
    );
  }
  const className = spec.wide ? "legal-field is-wide" : "legal-field";
  const field = (
    <Field
      className={spec.template ? undefined : className}
      hint={spec.hint}
      id={fieldId(spec.key)}
      label={spec.unit ? `${spec.label} (${spec.unit})` : spec.label}
      optional={spec.optional}
      required={!spec.optional}
    >
      {spec.kind === "select" ? (
        <Select {...common}>
          {spec.options!.map(([option, label]) => (
            <option key={option} value={option}>
              {label}
            </option>
          ))}
        </Select>
      ) : spec.kind === "textarea" ? (
        <Textarea {...common} placeholder={spec.placeholder} rows={spec.rows} />
      ) : (
        <Input
          {...common}
          autoComplete="off"
          max={spec.max}
          min={spec.min}
          placeholder={spec.placeholder}
          step={spec.step}
          type={spec.kind ?? "text"}
        />
      )}
    </Field>
  );
  if (!spec.template) return field;
  const template = spec.template;
  return (
    <div className={`${className} stack`}>
      {field}
      <div className="cluster">
        <Button
          data-testid={`legal-template-${spec.key}`}
          disabled={disabled || value === template}
          icon={FilePen}
          onClick={() => onChange(template)}
          size="sm"
          variant="secondary"
        >
          Vorschlag einsetzen
        </Button>
        <span className="small muted">
          Der Vorschlag ist rechtlich noch nicht geprüft und ersetzt den Text im
          Feld.
        </span>
      </div>
    </div>
  );
}

/**
 * A logo of the configuration: upload, preview and removal. The upload
 * stores the cleaned file once (by its SHA-256); the draft only names it,
 * so a new logo goes through the four-eyes approval like every other field.
 */
function LogoField({
  client,
  disabled,
  onChange,
  spec,
  value,
}: {
  readonly client: LeonAidApiClient;
  readonly disabled?: boolean;
  readonly onChange: (value: string) => void;
  readonly spec: FieldSpec;
  readonly value: string;
}) {
  const logo = parseLogo(value);
  const input = useRef<HTMLInputElement>(null);
  const [error, setError] = useState<string | null>(null);
  const upload = useMutation({
    mutationFn: (file: File) => client.uploadLegalLogo({ file }),
    onSuccess: (reference) => {
      setError(null);
      onChange(JSON.stringify(reference));
    },
    onError: (failure) => setError(actionErrorMessage(failure).message),
    onSettled: () => {
      if (input.current) input.current.value = "";
    },
  });
  const preview = useQuery({
    enabled: logo !== null,
    queryFn: () => client.getLegalLogo(logo!.sha256),
    queryKey: ["legal-logo", logo?.sha256],
    // A logo never changes under its checksum.
    staleTime: Number.POSITIVE_INFINITY,
  });
  const [url, setUrl] = useState<string | null>(null);
  useEffect(() => {
    if (!preview.data) {
      setUrl(null);
      return;
    }
    const objectUrl = URL.createObjectURL(preview.data);
    setUrl(objectUrl);
    return () => URL.revokeObjectURL(objectUrl);
  }, [preview.data]);

  return (
    <div className="legal-field is-wide stack">
      <Field
        error={error}
        hint={spec.hint}
        id={fieldId(spec.key)}
        label={spec.label}
        optional
      >
        <input
          accept="image/png,image/jpeg"
          data-testid={fieldId(spec.key)}
          disabled={disabled || upload.isPending}
          onChange={(event) => {
            const file = event.target.files?.[0];
            if (file) upload.mutate(file);
          }}
          ref={input}
          type="file"
        />
      </Field>
      {logo ? (
        <div className="cluster">
          {url ? (
            <img
              alt={`${spec.label} (Vorschau)`}
              data-testid={`${fieldId(spec.key)}-preview`}
              className="legal-logo-preview"
              src={url}
            />
          ) : null}
          <span className="small muted">{logoLabel(value)}</span>
          <Button
            data-testid={`${fieldId(spec.key)}-remove`}
            disabled={disabled || upload.isPending}
            icon={Trash2}
            onClick={() => onChange("")}
            size="sm"
            variant="secondary"
          >
            Logo entfernen
          </Button>
        </div>
      ) : (
        <p className="small muted cluster">
          <Icon icon={ImageUp} size={16} />
          {upload.isPending
            ? "Logo wird hochgeladen …"
            : "Kein Logo hinterlegt."}
        </p>
      )}
    </div>
  );
}
