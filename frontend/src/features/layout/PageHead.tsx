import { createContext, useContext } from "react";
import type { ReactNode } from "react";

import { Icon } from "../../components/Icon";

/** Opens the sidebar; null while it is open, or when a visitor's top bar has the button. */
export const SidebarContext = createContext<(() => void) | null>(null);

/** Every page has this button in its own header, so none needs a bar of its own for it. */
export function OpenSidebar() {
  const open = useContext(SidebarContext);
  if (!open) return null;
  return (
    <button type="button" className="icon-button open-sidebar" aria-label="Open sidebar" onClick={open}>
      <Icon name="panel" />
    </button>
  );
}

interface HeadProps {
  title: string;
  /** Lets the page be named by its title. */
  id?: string;
  /** What the page is for, in a sentence. */
  about?: string;
  /** What can be done here. */
  children?: ReactNode;
}

/** The top of a page that lists things. */
export function PageHead({ title, id, about, children }: HeadProps) {
  return (
    <header className="library-head">
      <OpenSidebar />
      <div className="library-name">
        <h1 id={id}>{title}</h1>
        {about && <p className="hint">{about}</p>}
      </div>
      {children}
    </header>
  );
}
