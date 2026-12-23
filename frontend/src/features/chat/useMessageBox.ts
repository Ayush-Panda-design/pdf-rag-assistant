import { useCallback, useRef, useState } from "react";

import type { AttachedOrder } from "../../api/types";
import { useAttachedOrder } from "./useAttachedOrder";

/** Sent when an order is attached without a word. */
const ORDER_ONLY = "Prepare the document this order needs";

/**
 * The message being written. It is the same on the new-chat page and in every chat, so what was
 * typed or attached goes along when a document is chosen afterwards.
 */
export function useMessageBox() {
  const [text, setText] = useState("");
  const attachment = useAttachedOrder();
  const input = useRef<HTMLTextAreaElement | null>(null);
  // Set while the page with the box is still on its way in: it gets the cursor once it is there.
  const wanted = useRef(false);

  const inputRef = useCallback((box: HTMLTextAreaElement | null) => {
    input.current = box;
    if (box && wanted.current) {
      wanted.current = false;
      box.focus();
    }
  }, []);

  /** Puts the cursor in the box, after the words that are being put there. */
  function focus(select = false) {
    wanted.current = !input.current;
    window.setTimeout(() => {
      const box = input.current;
      if (!box) return;
      wanted.current = false;
      box.focus();
      if (select) box.select();
      else box.setSelectionRange(box.value.length, box.value.length);
    });
  }

  return {
    text,
    setText,
    attachment,
    inputRef,
    focus,

    clear() {
      setText("");
      attachment.clear();
    },

    /** Puts words in the box to go on from. An example is selected, so typing replaces it. */
    write(words: string, { example = false } = {}) {
      setText(words);
      focus(example);
    },

    /** Takes what is ready to be sent out of the box; null when there is nothing. An order goes
     * only to the rule book, so for another document it stays attached. */
    take(withOrder: boolean): { text: string; order: AttachedOrder | null } | null {
      const order = withOrder ? attachment.order : null;
      const said = text.trim() || (order ? ORDER_ONLY : "");
      if (!said) return null;
      setText("");
      if (withOrder) attachment.clear();
      return { text: said, order };
    },
  };
}

export type MessageBox = ReturnType<typeof useMessageBox>;
