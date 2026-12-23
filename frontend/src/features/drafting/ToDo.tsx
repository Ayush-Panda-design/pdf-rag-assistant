import type { DraftField } from "../../api/types";
import { Icon } from "../../components/Icon";
import { EditsToConfirm } from "./Changes";
import { Directions } from "./Directions";
import { DraftFieldRow } from "./DraftFieldRow";
import { RuleQuestion } from "./Rules";
import type { DraftForm } from "./useDraftForm";
import type { Point, usePoints } from "./usePoints";

/** The part of the page a point is shown in, to lead the officer to it. */
export const pointId = (key: string) => `point-${key}`;
export const LAST_STEP = "last-step";

const TITLES = {
  rule: "Does this rule apply?",
  directions: "What the court directed",
  edits: "Changes made for you",
  mismatch: "These do not fit together",
} as const;

function leftText(left: number): string {
  if (left === 0) return "Everything is filled in";
  return left === 1 ? "1 point needs you" : `${left} points need you`;
}

interface Props {
  form: DraftForm;
  points: ReturnType<typeof usePoints>;
  onAt: (field: DraftField) => void;
  read: boolean;
  onRead: (read: boolean) => void;
  onDownload: () => void;
  downloading: boolean;
  downloadError: string | null;
}

/** Everything between the officer and the Word file, one point after another. */
export function ToDo({ form, points, onAt, read, onRead, onDownload, downloading, downloadError }: Props) {
  const { draft } = form;
  const left = points.filter((point) => !point.done).length;
  const notes = draft.issues.filter((issue) => issue.severity !== "blocking");
  // A detail that is also part of a contradiction is shown once.
  const shown = new Set(points.map((point) => point.key));

  const fields = (names: string[]) =>
    draft.fields
      .filter((field) => names.includes(field.name) && form.applies(field))
      .map((field) => <DraftFieldRow key={field.name} field={field} form={form} onAt={onAt} />);

  function content(point: Point) {
    switch (point.kind) {
      case "field":
        return fields([point.name]);
      case "rule":
        return <RuleQuestion rule={point.rule} form={form} />;
      case "directions":
        return <Directions form={form} />;
      case "edits":
        return <EditsToConfirm edits={point.edits} form={form} />;
      case "mismatch": {
        const names = point.names.filter((name) => !shown.has(name));
        names.forEach((name) => shown.add(name));
        return (
          <>
            <p>{point.message}</p>
            {fields(names)}
          </>
        );
      }
    }
  }

  return (
    <>
      <header className="todo-head">
        <h2>{leftText(left)}</h2>
        {points.length > 0 && (
          <>
            <div className="bar" aria-hidden="true">
              <div style={{ transform: `scaleX(${(points.length - left) / points.length})` }} />
            </div>
            <p className="hint">
              {points.length - left} of {points.length} done. Each one saves by itself.
            </p>
          </>
        )}
      </header>

      <ol className="points" aria-label="Points to settle">
        {points.map((point) => (
          <li
            key={point.key}
            id={pointId(point.key)}
            tabIndex={-1}
            className={`point${point.done ? " is-done" : ""}`}
          >
            <span className="point-mark">
              {point.done && <Icon name="check" />}
              <span className="visually-hidden">{point.done ? "Done" : "To do"}</span>
            </span>
            <div className="point-body">
              {point.kind !== "field" && <h3 className="point-title">{TITLES[point.kind]}</h3>}
              {content(point)}
            </div>
          </li>
        ))}
      </ol>

      {notes.length > 0 && (
        <section className="notes" aria-labelledby="notes-title">
          <h3 id="notes-title">Good to know</h3>
          <ul>
            {notes.map((note) => (
              <li key={`${note.code} ${note.message}`}>{note.message}</li>
            ))}
          </ul>
        </section>
      )}

      <section className="last-step" id={LAST_STEP} tabIndex={-1} aria-labelledby="last-step-title">
        <h3 id="last-step-title">Last step</h3>
        <label className="tick">
          <input
            type="checkbox"
            checked={read}
            disabled={left > 0 || !draft.can_export}
            onChange={(e) => onRead(e.target.checked)}
          />
          <span>
            I have read the whole document
            {draft.pages_total === null ? " and checked its facts" : " and checked its facts against the order"}
          </span>
        </label>
        <button
          type="button"
          className="button button-primary pill"
          disabled={!read || downloading}
          onClick={onDownload}
        >
          <Icon name="download" />
          {downloading ? "Preparing the file…" : "Download Word file"}
        </button>
        {left > 0 && <p className="hint">First settle the points above.</p>}
        {downloadError && (
          <p role="alert" className="field-problem">
            {downloadError}
          </p>
        )}
      </section>
    </>
  );
}
