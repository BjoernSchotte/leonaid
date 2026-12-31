import type { ReactNode } from "react";

import { Button } from "./button";
import { Modal } from "./modal";

export interface ConfirmDialogProps {
  /** Default "Abbrechen". */
  readonly cancelLabel?: string;
  /** A field the decision needs, below the description. */
  readonly children?: ReactNode;
  /** The decision is not complete yet. */
  readonly confirmDisabled?: boolean;
  readonly confirmLabel: string;
  readonly description: string;
  readonly onConfirm: () => void;
  readonly open: boolean;
  readonly pending?: boolean;
  readonly title: string;
  readonly tone?: "danger" | "primary";
  readonly onOpenChange: (open: boolean) => void;
}

/** A small alert dialog that names the consequence before a critical change. */
export function ConfirmDialog({
  cancelLabel = "Abbrechen",
  children,
  confirmDisabled = false,
  confirmLabel,
  description,
  onConfirm,
  onOpenChange,
  open,
  pending = false,
  title,
  tone = "primary",
}: ConfirmDialogProps) {
  return (
    <Modal
      description={description}
      footer={
        <>
          <Button
            disabled={pending}
            onClick={() => onOpenChange(false)}
            variant="ghost"
          >
            {cancelLabel}
          </Button>
          <Button
            disabled={confirmDisabled}
            loading={pending}
            onClick={onConfirm}
            variant={tone}
          >
            {pending ? "Wird gespeichert …" : confirmLabel}
          </Button>
        </>
      }
      onClose={() => onOpenChange(false)}
      open={open}
      role="alertdialog"
      size="sm"
      title={title}
    >
      {children}
    </Modal>
  );
}
