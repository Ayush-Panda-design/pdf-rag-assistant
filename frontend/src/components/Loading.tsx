const WIDTHS = [92, 76, 58];

/** Grey bars where content will appear, for a wait long enough to notice. The label is for screen
 * readers. */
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
    <div className="loading">
      <div className="loading-mine skeleton" aria-hidden="true">
        <i />
      </div>
      <LoadingLines label="Loading your chat…" />
    </div>
  );
}

/** A whole page that is still being fetched. */
export function LoadingPage({ label }: { label: string }) {
  return (
    <div className="loading">
      <LoadingLines label={label} lines={6} />
    </div>
  );
}
