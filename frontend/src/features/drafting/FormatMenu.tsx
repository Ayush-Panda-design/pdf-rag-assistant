import { useChangeFormat, useDraftTemplates } from "../../api/drafts";
import type { DraftView } from "../../api/types";
import { Icon } from "../../components/Icon";
import { describeError } from "../../lib/errors";
import { usePopover } from "../../lib/usePopover";

/** The department's formats, each with when to use it. The facts entered stay. */
export function FormatMenu({ draft, disabled }: { draft: DraftView; disabled: boolean }) {
  const { open, setOpen, holder } = usePopover();
  const templates = useDraftTemplates().data ?? [];
  const change = useChangeFormat(draft.id);
  if (templates.length < 2) return null;

  return (
    <div className="menu" ref={holder}>
      <button
        type="button"
        className="button pill"
        title="Change format"
        aria-haspopup="menu"
        aria-expanded={open}
        disabled={disabled || change.isPending}
        onClick={() => setOpen(!open)}
      >
        <Icon name="drafts" />
        <span>{change.isPending ? "Changing the format…" : "Change format"}</span>
      </button>
      {open && (
        <div className="menu-list" role="menu" aria-label="Formats">
          {templates.map((template) => {
            const current = template.id === draft.template;
            return (
              <button
                key={template.id}
                type="button"
                role="menuitemradio"
                aria-checked={current}
                className="menu-item"
                onClick={() => {
                  setOpen(false);
                  if (!current) change.mutate(template.id);
                }}
              >
                <strong>{template.title}</strong>
                <span className="hint">{template.when}</span>
              </button>
            );
          })}
        </div>
      )}
      {change.error && (
        <p className="menu-list field-problem" role="alert">
          {describeError(change.error).message}
        </p>
      )}
    </div>
  );
}
