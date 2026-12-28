import { Download } from "lucide-react";
import { useRef, useState } from "react";

import type {
  ActionListExportRequest,
  LeonAidApiClient,
} from "@leonaid/api-client";
import {
  Button,
  OptionMenu,
  Popover,
  useOptionalToast,
  type OptionMenuOption,
} from "@leonaid/ui";

import { actionErrorMessage } from "../action-admin/errors";

export type ExportList = ActionListExportRequest["list"];
export type ExportFormat = ActionListExportRequest["format"];

const FORMATS: readonly OptionMenuOption<ExportFormat>[] = [
  { value: "csv", label: "CSV", hint: "Semikolon, UTF-8" },
  { value: "xlsx", label: "Excel (XLSX)" },
];

const FALLBACK_NAMES: Readonly<Record<ExportList, string>> = {
  orders: "bestellungen",
  invoices: "rechnungen",
  donations: "spenden",
};

/** Hands a downloaded file to the browser under the server's file name. */
function saveFile(blob: Blob, fallback: string) {
  const url = URL.createObjectURL(blob);
  const link = document.createElement("a");
  link.href = url;
  link.download = blob instanceof File && blob.name ? blob.name : fallback;
  document.body.append(link);
  link.click();
  link.remove();
  setTimeout(() => URL.revokeObjectURL(url), 1000);
}

/**
 * "Exportieren" in a list header: the rows the list shows (view, filters,
 * search, order) as CSV or Excel file. The server loads the rows by id
 * with the list's own permission and keeps the order.
 */
export function ExportMenu<T>({
  actionId,
  client,
  getId,
  list,
  rows,
}: {
  readonly actionId: string;
  readonly client: LeonAidApiClient;
  readonly getId: (row: T) => string;
  readonly list: ExportList;
  /** The rows the list shows, in display order. */
  readonly rows: readonly T[];
}) {
  const anchor = useRef<HTMLButtonElement>(null);
  const [open, setOpen] = useState(false);
  const [busy, setBusy] = useState(false);
  const toast = useOptionalToast();
  const count = rows.length;

  async function download(format: ExportFormat) {
    setOpen(false);
    setBusy(true);
    try {
      const file = await client.exportActionList(actionId, {
        list,
        format,
        ids: rows.map(getId),
      });
      saveFile(file, `${FALLBACK_NAMES[list]}.${format}`);
    } catch (cause) {
      toast?.show({
        title: "Export fehlgeschlagen",
        description: actionErrorMessage(cause).message,
        tone: "error",
      });
    } finally {
      setBusy(false);
    }
  }

  return (
    <>
      <Button
        aria-expanded={open}
        aria-haspopup="dialog"
        data-testid={`export-${list}`}
        disabled={count === 0}
        icon={Download}
        loading={busy}
        onClick={() => setOpen((value) => !value)}
        ref={anchor}
        title={
          count === 0
            ? "Keine Zeilen zum Exportieren"
            : `${count} ${count === 1 ? "Zeile" : "Zeilen"} exportieren`
        }
        variant="secondary"
      >
        Exportieren
      </Button>
      <Popover
        align="end"
        anchor={anchor}
        label={`${count} ${count === 1 ? "Zeile" : "Zeilen"} exportieren`}
        onClose={() => setOpen(false)}
        open={open}
      >
        <OptionMenu<ExportFormat>
          onSelect={(format) => void download(format)}
          options={FORMATS}
          placeholder={`${count} ${count === 1 ? "Zeile" : "Zeilen"} exportieren als …`}
          value={[]}
        />
      </Popover>
    </>
  );
}
