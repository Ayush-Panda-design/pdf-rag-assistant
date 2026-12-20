/** Small drawings for empty states. They are decoration only, so they are hidden from screen readers. */

const INK = "#2f2e2c";
const CORAL = "#ef6a4e";
const BLUSH = "#f6d9d0";

function Sparkle({ x, y, size }: { x: number; y: number; size: number }) {
  const s = size;
  return (
    <path
      d={`M${x} ${y - s}C${x} ${y - s / 3} ${x + s / 3} ${y} ${x + s} ${y}C${x + s / 3} ${y} ${x} ${y + s / 3} ${x} ${y + s}C${x} ${y + s / 3} ${x - s / 3} ${y} ${x - s} ${y}C${x - s / 3} ${y} ${x} ${y - s / 3} ${x} ${y - s}Z`}
      fill={CORAL}
    />
  );
}

/** A page with one line picked out under a magnifier: answers come with their evidence. */
export function HeroArt() {
  return (
    <svg className="art art-hero" viewBox="0 0 240 170" aria-hidden="true">
      <ellipse cx="120" cy="156" rx="84" ry="9" fill={INK} opacity="0.08" />
      <circle cx="120" cy="84" r="68" fill={BLUSH} opacity="0.55" />
      <g className="art-float">
        <rect
          x="68"
          y="28"
          width="86"
          height="112"
          rx="10"
          fill={BLUSH}
          transform="rotate(-9 111 84)"
        />
        <rect x="80" y="22" width="86" height="112" rx="10" fill="#fff" stroke={INK} strokeWidth="2" />
        <rect x="94" y="42" width="40" height="6" rx="3" fill={INK} />
        <rect x="94" y="58" width="58" height="5" rx="2.5" fill="#d9d4cd" />
        <rect x="91" y="71" width="64" height="14" rx="4" fill={CORAL} opacity="0.22" />
        <rect x="94" y="74" width="52" height="5" rx="2.5" fill={CORAL} />
        <rect x="94" y="94" width="58" height="5" rx="2.5" fill="#d9d4cd" />
        <rect x="94" y="108" width="36" height="5" rx="2.5" fill="#d9d4cd" />
        <circle cx="158" cy="104" r="22" fill="#fff" fillOpacity="0.7" stroke={CORAL} strokeWidth="4" />
        <path d="M174 120l16 16" stroke={CORAL} strokeWidth="7" strokeLinecap="round" />
        <path
          d="M149 104l7 7 13-14"
          fill="none"
          stroke={CORAL}
          strokeWidth="4"
          strokeLinecap="round"
          strokeLinejoin="round"
        />
      </g>
      <Sparkle x={52} y={44} size={9} />
      <Sparkle x={196} y={40} size={7} />
      <Sparkle x={204} y={96} size={5} />
    </svg>
  );
}

/** Two chat bubbles: the first message in a chat is yours. */
export function EmptyChatArt() {
  return (
    <svg className="art art-chat" viewBox="0 0 200 120" aria-hidden="true">
      <ellipse cx="100" cy="110" rx="62" ry="6" fill={INK} opacity="0.07" />
      <g className="art-float">
        <rect x="22" y="14" width="100" height="44" rx="16" fill="#fff" stroke={INK} strokeWidth="2" />
        <path d="M44 58l-6 14 18-14z" fill="#fff" stroke={INK} strokeWidth="2" strokeLinejoin="round" />
        <rect x="38" y="28" width="68" height="6" rx="3" fill="#d9d4cd" />
        <rect x="38" y="42" width="44" height="6" rx="3" fill={CORAL} />
        <rect x="84" y="54" width="94" height="40" rx="16" fill={INK} />
        <path d="M158 94l8 12-20-12z" fill={INK} />
        <rect x="98" y="66" width="64" height="6" rx="3" fill="#fff" opacity="0.9" />
        <rect x="98" y="78" width="38" height="6" rx="3" fill={CORAL} />
      </g>
      <Sparkle x={168} y={26} size={8} />
      <Sparkle x={14} y={84} size={6} />
    </svg>
  );
}
