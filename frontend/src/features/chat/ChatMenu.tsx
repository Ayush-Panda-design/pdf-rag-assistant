import { useChats } from "../../api/chat";
import { Icon } from "../../components/Icon";
import { usePopover } from "../../lib/usePopover";
import { when } from "../../lib/when";

interface Props {
  documentId: string;
  /** The chat on screen; null for one that has no message yet. */
  currentId: string | null;
  disabled: boolean;
  onOpen: (chatId: string) => void;
  /** The pointer or the keyboard is on a chat, so it is likely to be opened next. */
  onPointAt: (chatId: string) => void;
}

/** The saved chats about a document, to go back to an earlier one. */
export function ChatMenu({ documentId, currentId, disabled, onOpen, onPointAt }: Props) {
  const { open, setOpen, holder } = usePopover();
  const chats = useChats(documentId).data ?? [];
  if (!chats.some((chat) => chat.id !== currentId)) return null;

  return (
    <div className="menu" ref={holder}>
      <button
        type="button"
        className="button pill"
        aria-haspopup="menu"
        aria-expanded={open}
        disabled={disabled}
        onClick={() => setOpen(!open)}
      >
        <Icon name="chat" />
        <span>Your chats</span>
      </button>
      {open && (
        <div className="menu-list" role="menu" aria-label="Your chats">
          {chats.map((chat) => (
            <button
              key={chat.id}
              type="button"
              role="menuitem"
              className="menu-item"
              aria-current={chat.id === currentId ? "true" : undefined}
              onPointerEnter={() => onPointAt(chat.id)}
              onFocus={() => onPointAt(chat.id)}
              onClick={() => {
                setOpen(false);
                if (chat.id !== currentId) onOpen(chat.id);
              }}
            >
              <span className="menu-item-title">{chat.title}</span>
              <span className="hint">Last used {when(chat.last_message_at)}</span>
            </button>
          ))}
        </div>
      )}
    </div>
  );
}
