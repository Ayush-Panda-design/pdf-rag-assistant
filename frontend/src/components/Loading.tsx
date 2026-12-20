const WIDTHS = [92, 76, 58];

/** Grey bars that shimmer where content will appear. The label is for screen readers. */
export function LoadingLines({ label, lines = 3 }: { label: string; lines?: number }) {
  return (
    <div className="skeleton" role="status">
      <span className="visually-hidden">{label}</span>
      {Array.from({ length: lines }, (_, index) => (
        <i key={index} style={{ width: `${WIDTHS[index % WIDTHS.length]}%` }} />
      ))}
    </div>
  );
}

/** What a chat looks like while it loads: your message, then a reply being filled in. */
export function LoadingChat() {
  return (
    <div className="chat-loading">
      <div className="chat-loading-user skeleton" aria-hidden="true">
        <i />
      </div>
      <LoadingLines label="Loading your chat…" />
    </div>
  );
}
