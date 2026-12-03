import { AlertTriangle } from "lucide-react";
import { type ReactNode, useState } from "react";
import { Button } from "@/components/ui/button";
import { Dialog } from "@/components/ui/dialog";

/** A permanent delete (decision 0048): the warnings, what goes, an optional backup
 * first, and a tick that the warnings were read before the button works. */
export function ConfirmDangerDialog({
  title,
  warnings,
  children,
  options,
  confirmLabel,
  busy,
  onConfirm,
  onClose,
}: {
  title: string;
  warnings: ReactNode[];
  /** What will be deleted: a document list, or counts. */
  children?: ReactNode;
  /** More options, shown above the backup tick (e.g. "Reset settings too"). */
  options?: ReactNode;
  confirmLabel: string;
  busy?: boolean;
  onConfirm: (options: { backup: boolean }) => void;
  onClose: () => void;
}) {
  const [backup, setBackup] = useState(true);
  const [read, setRead] = useState(false);
  return (
    <Dialog
      open
      onClose={onClose}
      className="max-w-xl"
      title={title}
      footer={
        <>
          <Button variant="outline" onClick={onClose}>
            Cancel
          </Button>
          <Button variant="destructive" disabled={!read || busy} onClick={() => onConfirm({ backup })}>
            {confirmLabel}
          </Button>
        </>
      }
    >
      <div className="space-y-4 text-sm">
        <div className="space-y-2 rounded-md border border-destructive/40 bg-destructive/10 px-3 py-2.5">
          <p className="flex items-center gap-2 font-medium text-destructive">
            <AlertTriangle className="size-4" /> This cannot be undone
          </p>
          <ul className="list-disc space-y-1 pl-5">
            {warnings.map((w, i) => (
              <li key={i}>{w}</li>
            ))}
          </ul>
        </div>
        {children}
        <div className="space-y-2 border-t pt-3">
          {options}
          <label className="flex items-start gap-2">
            <input
              type="checkbox"
              className="mt-0.5"
              checked={backup}
              onChange={(e) => setBackup(e.target.checked)}
            />
            <span>
              Make a backup first <span className="text-muted-foreground">(recommended; if it fails, nothing is deleted)</span>
            </span>
          </label>
          <label className="flex items-start gap-2 font-medium">
            <input type="checkbox" className="mt-0.5" checked={read} onChange={(e) => setRead(e.target.checked)} />
            <span>I have read all the warnings above and understand this cannot be undone.</span>
          </label>
        </div>
      </div>
    </Dialog>
  );
}
