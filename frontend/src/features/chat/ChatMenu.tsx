import { useChats } from "../../api/chat";
import { Icon } from "../../components/Icon";
import { usePopover } from "../../lib/usePopover";

interface Props {
  documentId: string;
  /** The chat on screen; null for one that has no message yet. */
  currentId: string | null;
  disabled: boolean;
  onOpen: (chatId: string) => void;
}

function when(iso: string): string {
  const date = new Date(iso);
  const today = new Date().toDateString() === date.toDateString();
  return today
    ? date.toLocaleTimeString(undefined, { hour: "numeric", minute: "2-digit" })
    : date.toLocaleDateString(undefined, { day: "numeric", month: "short", year: "numeric" });
}

/** The saved chats about a document, to go back to an earlier one. */
export function ChatMenu({ documentId, currentId, disabled, onOpen }: Props) {
  const { open, setOpen, holder } = usePopover();
  const chats = useChats(documentId).data ?? [];
  if (!chats.some((chat) => chat.id !== currentId)) return null;

  return (
    <div className="chat-menu" ref={holder}>
      <button
        type="button"
        className="button pill"
        aria-haspopup="menu"
        aria-expanded={open}
        disabled={disabled}
        onClick={() => setOpen(!open)}
      >
        <Icon name="chat" />
        Your chats
      </button>
      {open && (
        <div className="chat-popover" role="menu" aria-label="Your chats">
          {chats.map((chat) => (
            <button
              key={chat.id}
              type="button"
              role="menuitem"
              className="chat-link"
              aria-current={chat.id === currentId ? "true" : undefined}
              onClick={() => {
                setOpen(false);
                if (chat.id !== currentId) onOpen(chat.id);
              }}
            >
              <span className="chat-link-title">{chat.title}</span>
              <span className="hint">{when(chat.last_message_at)}</span>
            </button>
          ))}
        </div>
      )}
    </div>
  );
}
