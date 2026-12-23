import { useRef, useState } from "react";
import type { ReactNode } from "react";

import { Icon } from "../../components/Icon";
import { config } from "../../config";
import { useDialog } from "../../lib/useDialog";

/* The pictures are small copies of the real screens, so each card shows what to look for. */

function UploadArt() {
  return (
    <div className="tour-drop">
      <div className="tour-page tour-page-back" />
      <div className="tour-page">
        <span className="tour-tag">PDF</span>
        <i />
        <i />
        <i />
        <i />
      </div>
    </div>
  );
}

function AskArt() {
  return (
    <div className="tour-talk">
      <p className="tour-question">How much notice must I give?</p>
      <div className="tour-answer">
        <p>You must give 30 days of notice in writing.</p>
        <div className="tour-source">
          <span>Notice period</span>
          <b>p. 4</b>
        </div>
      </div>
    </div>
  );
}

function LetterArt() {
  return (
    <div className="tour-letter">
      <p>Dear Manager,</p>
      <p>
        I, <span className="seg-user">Asha Rao</span>, am giving{" "}
        <span className="seg-doc">30 days of notice</span> as required by{" "}
        <span className="seg-doc">section 4.2</span>.
      </p>
      <div className="tour-key">
        <span className="seg-doc">From the document</span>
        <span className="seg-user">Your details</span>
      </div>
    </div>
  );
}

interface Card {
  title: string;
  text: string;
  art: ReactNode;
}

function cards(firstName: string): Card[] {
  return [
    {
      title: firstName ? `Welcome, ${firstName}` : "Welcome",
      text: `The rulebook is ready to use: open it and start asking. You can also add a PDF of your own, up to ${config.maxUploadMb} MB. Each has its own chats.`,
      art: <UploadArt />,
    },
    {
      title: "Ask in your own words",
      text: "Every answer comes from the document you have open and shows the page it was found on. You can open that page to check it.",
      art: <AskArt />,
    },
    {
      title: "Draft letters you can check",
      text: "Say what letter you need, or attach the court order. You'll be asked for anything missing, and you get a Word file.",
      art: <LetterArt />,
    },
  ];
}

interface Props {
  name: string;
  onClose: () => void;
}

/** Welcome cards, one at a time, for someone who has just signed in. */
export function Onboarding({ name, onClose }: Props) {
  useDialog(onClose);
  const [step, setStep] = useState(0);
  const next = useRef<HTMLButtonElement>(null);
  const all = cards(name.trim().split(/\s+/)[0] ?? "");
  const card = all[step];
  if (!card) return null;
  const last = step === all.length - 1;

  function back() {
    setStep(step - 1);
    next.current?.focus(); // Back disappears on the first card
  }

  return (
    <div className="auth-overlay">
      <div className="tour" role="dialog" aria-modal="true" aria-labelledby="tour-title">
        <button
          type="button"
          className="icon-button tour-close"
          aria-label="Skip introduction"
          onClick={onClose}
        >
          <Icon name="close" />
        </button>
        <div className="tour-art" aria-hidden="true">
          <div key={step} className="tour-scene">
            {card.art}
          </div>
        </div>
        <div className="tour-text" aria-live="polite">
          <h2 id="tour-title">{card.title}</h2>
          <p>{card.text}</p>
        </div>
        <div className="tour-foot">
          <div className="tour-dots">
            <span className="visually-hidden">
              Card {step + 1} of {all.length}
            </span>
            {all.map((item, index) => (
              <span key={item.title} className={index === step ? "tour-dot is-on" : "tour-dot"} />
            ))}
          </div>
          {step > 0 && (
            <button type="button" className="button pill" onClick={back}>
              Back
            </button>
          )}
          <button
            ref={next}
            type="button"
            className="button button-primary pill"
            autoFocus
            onClick={() => (last ? onClose() : setStep(step + 1))}
          >
            {last ? "Get started" : "Next"}
          </button>
        </div>
      </div>
    </div>
  );
}
