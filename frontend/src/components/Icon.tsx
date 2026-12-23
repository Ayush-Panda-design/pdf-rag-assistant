const PATHS = {
  plus: "M12 5v14M5 12h14",
  folder: "M3 7a2 2 0 0 1 2-2h4l2 2.5h8a2 2 0 0 1 2 2V17a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2z",
  pen: "M4 20h4L19 9l-4-4L4 16zM13.5 6.5l4 4",
  panel: "M4 5h16v14H4zM9.5 5v14",
  send: "M12 19V5M6 11l6-6 6 6",
  copy: "M9 9h10v10H9zM5 15V5h10",
  download: "M12 4v11M7 10.5l5 5 5-5M5 20h14",
  restart: "M4 12a8 8 0 1 0 2.5-5.8M4 4v4.5h4.5",
  clip: "M8 12.5l6.5-6.5a3 3 0 0 1 4.2 4.2l-8.4 8.4a5 5 0 0 1-7-7L11 4",
  file: "M6 3h8l4 4v14H6zM14 3v4h4M9 12h6M9 16h6",
  close: "M6 6l12 12M18 6L6 18",
  chat: "M5 5h14v10h-8.5L6 19v-4H5z",
  lock: "M7 11V8a5 5 0 0 1 10 0v3M6 11h12v9H6z",
  search: "M11 5a6 6 0 1 0 0 12 6 6 0 0 0 0-12zM15.5 15.5L20 20",
  court: "M4 9l8-5 8 5M5 9h14M7 12v5M12 12v5M17 12v5M4 20h16",
  drafts: "M8 3h7l4 4v10H8zM15 3v4h4M5 7v14h10",
  book: "M5 5a2 2 0 0 1 2-2h12v15H7a2 2 0 0 0-2 2zM5 20a2 2 0 0 0 2 1h12v-3",
  people: "M9 11a3 3 0 1 0 0-6 3 3 0 0 0 0 6zM3.5 19a5.5 5.5 0 0 1 11 0M16 11a2.6 2.6 0 1 0-1-5M17 14a5 5 0 0 1 3.5 5",
  back: "M19 12H5M11 6l-6 6 6 6",
  down: "M6 9.5l6 6 6-6",
  check: "M5 12.5l4.5 4.5L19 7.5",
  bin: "M5 7h14M10 7V4.5h4V7M7 7l1 12.5h8L17 7M10.5 10.5v5.5M13.5 10.5v5.5",
  alert: "M12 4l9 16H3zM12 10v4.5M12 17.2v.2",
} as const;

export type IconName = keyof typeof PATHS;

/** Line icons. They are decoration: the button or link around one carries the name. */
export function Icon({ name }: { name: IconName }) {
  return (
    <svg
      className="icon"
      viewBox="0 0 24 24"
      fill="none"
      stroke="currentColor"
      strokeWidth="1.6"
      strokeLinecap="round"
      strokeLinejoin="round"
      aria-hidden="true"
    >
      <path d={PATHS[name]} />
    </svg>
  );
}

/** The assistant's face in a conversation: the brand mark in a small round badge. */
export function Avatar() {
  return (
    <span className="avatar" aria-hidden="true">
      <BrandMark />
    </span>
  );
}

export function BrandMark() {
  return (
    <svg className="brand-mark" viewBox="0 0 24 24" aria-hidden="true">
      <path d="M3 3c5 1 8 4 9 9-5-1-8-4-9-9zM21 21c-5-1-8-4-9-9 5 1 8 4 9 9z" fill="#ef6a4e" />
      <path d="M21 3c-1 5-4 8-9 9 1-5 4-8 9-9zM3 21c1-5 4-8 9-9-1 5-4 8-9 9z" fill="#f6d9d0" />
    </svg>
  );
}
