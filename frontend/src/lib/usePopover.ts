import { useEffect, useRef, useState } from "react";
import type { RefObject } from "react";

/** A small menu that closes on a click outside it or on Escape. */
export function usePopover(): {
  open: boolean;
  setOpen: (open: boolean) => void;
  holder: RefObject<HTMLDivElement | null>;
} {
  const [open, setOpen] = useState(false);
  const holder = useRef<HTMLDivElement>(null);

  useEffect(() => {
    if (!open) return;
    const onPointer = (event: MouseEvent) => {
      if (holder.current && !holder.current.contains(event.target as Node)) setOpen(false);
    };
    const onKey = (event: KeyboardEvent) => {
      if (event.key === "Escape") setOpen(false);
    };
    document.addEventListener("mousedown", onPointer);
    document.addEventListener("keydown", onKey);
    return () => {
      document.removeEventListener("mousedown", onPointer);
      document.removeEventListener("keydown", onKey);
    };
  }, [open]);

  return { open, setOpen, holder };
}
