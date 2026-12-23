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
