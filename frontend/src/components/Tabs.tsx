import type { KeyboardEvent } from "react";

export interface Tab<Id extends string> {
  id: Id;
  label: string;
  /** Shown after the label when there is something to count. */
  count?: number;
}

interface Props<Id extends string> {
  /** What the tabs are about, for screen readers. */
  label: string;
  /** Starts the ids that tie each tab to its panel. */
  prefix: string;
  tabs: Tab<Id>[];
  current: Id;
  onChange: (id: Id) => void;
}

export const tabId = (prefix: string, id: string) => `${prefix}-tab-${id}`;
export const panelId = (prefix: string, id: string) => `${prefix}-panel-${id}`;

/** A row of tabs. The arrow keys move between them, Tab goes on into the panel. */
export function Tabs<Id extends string>({ label, prefix, tabs, current, onChange }: Props<Id>) {
  function onKeyDown(event: KeyboardEvent) {
    const at = tabs.findIndex((tab) => tab.id === current);
    const to = { ArrowRight: at + 1, ArrowLeft: at - 1, Home: 0, End: tabs.length - 1 }[event.key];
    const next = to === undefined ? undefined : tabs[(to + tabs.length) % tabs.length];
    if (!next) return;
    event.preventDefault();
    onChange(next.id);
    document.getElementById(tabId(prefix, next.id))?.focus();
  }

  return (
    <div className="tabs" role="tablist" aria-label={label} onKeyDown={onKeyDown}>
      {tabs.map((tab) => (
        <button
          key={tab.id}
          type="button"
          role="tab"
          id={tabId(prefix, tab.id)}
          className="tab"
          aria-selected={tab.id === current}
          aria-controls={panelId(prefix, tab.id)}
          tabIndex={tab.id === current ? 0 : -1}
          onClick={() => onChange(tab.id)}
        >
          {tab.label}
          {tab.count ? <span className="tab-count">{tab.count}</span> : null}
        </button>
      ))}
    </div>
  );
}
