"use client"

import * as React from "react"
import {
  Dialog,
  DialogContent,
  DialogHeader,
  DialogTitle,
  DialogDescription,
  DialogFooter,
} from "@/components/ui/dialog"
import { Button } from "@/components/ui/button"

interface DeleteChatModalProps {
  open: boolean;
  sessionTitle: string;
  isDeleting: boolean;
  onClose: () => void;
  onConfirm: () => Promise<void>;
}

export function DeleteChatModal({
  open,
  sessionTitle,
  isDeleting,
  onClose,
  onConfirm,
}: DeleteChatModalProps) {
  return (
    <Dialog
      open={open}
      onOpenChange={(nextOpen) => {
        if (!nextOpen && !isDeleting) {
          onClose()
        }
      }}
    >
      <DialogContent className="sm:max-w-[420px] rounded-2xl bg-card border border-border p-6 shadow-xl">
        <DialogHeader className="mb-2">
          <DialogTitle className="text-[18px] font-semibold text-foreground">
            Delete chat?
          </DialogTitle>
          <DialogDescription className="text-[14px] text-foreground/90 mt-2 leading-relaxed">
            This will delete <span className="font-semibold">&ldquo;{sessionTitle}&rdquo;</span>.
          </DialogDescription>
        </DialogHeader>

        <p className="text-[13px] text-muted-foreground leading-relaxed">
          This conversation will be permanently deleted. This action cannot be undone.
        </p>

        <DialogFooter className="mt-6 flex flex-col-reverse sm:flex-row sm:justify-end gap-2.5">
          <Button
            type="button"
            variant="outline"
            onClick={onClose}
            disabled={isDeleting}
            className="h-9 px-4 rounded-lg border-border bg-transparent hover:bg-muted text-foreground font-medium cursor-pointer"
          >
            Cancel
          </Button>
          <Button
            type="button"
            onClick={onConfirm}
            disabled={isDeleting}
            className="h-9 px-4 rounded-lg bg-error hover:bg-error/90 text-white font-medium cursor-pointer disabled:opacity-60"
          >
            {isDeleting ? "Deleting..." : "Delete"}
          </Button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  )
}
