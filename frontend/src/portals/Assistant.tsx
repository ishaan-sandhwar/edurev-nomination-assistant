/* The analytics assistant: ask in your own words, get the answer as a picture.
 *
 * The question is read on the server into a request from fixed lists, and the
 * server computes the answer from this desk's own reach - the model never sees a
 * row (src/analytics/assistant.py). Here each answer leads with its sentence, then
 * shows what the numbers look like - tiles for a handful of figures, bars for a
 * ranking, stacked bars for outcomes - with the full table and any file one click
 * away. What the question was taken to mean stays on the answer, so a reader can
 * tell at once when it was read wrongly.
 */

import { useState, type FormEvent } from "react";
import { ApiError, askAnalytics, downloadAssistantFile, saveFile } from "../api/client";
import type { AssistantAnswer, Reach } from "../api/types";
import { Bars, StackedBars } from "../components/Charts";
import { InfoButton } from "../components/InfoButton";
import { Overlay } from "../components/Overlay";
import { viewFor, type AnswerTable } from "../components/answerViz";

interface Turn {
  question: string;
  answer: AssistantAnswer | null;
  error: string | null;
}

const EXAMPLES: Record<Reach, string[]> = {
  school: [
    "Department wise acceptance",
    "Which teacher decided the most last month?",
    "Why are internships being rejected?",
    "CSE ke rejected NPTEL ka Excel chahiye",
    "Master report as a designed Excel",
  ],
  department: [
    "Why were nominations rejected this month?",
    "What gets accepted most in NPTEL?",
    "Top 10 students who applied most",
    "Timeline for this year as CSV",
    "Master report as a designed Excel",
  ],
};

function AnswerTableView({ table }: { table: AnswerTable }) {
  return (
    <div className="viz-table-wrap">
      <table className="viz-table">
        <thead>
          <tr>
            {table.columns.map((column) => (
              <th key={column} scope="col">
                {column}
              </th>
            ))}
          </tr>
        </thead>
        <tbody>
          {table.rows.map((row, rowIndex) => (
            <tr key={rowIndex}>
              {row.map((cell, cellIndex) => (
                <td key={cellIndex}>{cell}</td>
              ))}
            </tr>
          ))}
        </tbody>
      </table>
      {table.total > table.rows.length && (
        <p className="fineprint">
          The first {table.rows.length} of {table.total}. Ask for the file to get them all.
        </p>
      )}
    </div>
  );
}

function Answer({ answer, onTake }: { answer: AssistantAnswer; onTake: (token: string) => void }) {
  const [tableOpen, setTableOpen] = useState(false);
  const table = answer.table && answer.table.rows.length > 0 ? answer.table : null;
  const view = viewFor(table);
  const points = answer.summary?.points ?? [];
  const about = [`Understood as: ${answer.understood}`, ...answer.notes].join("\n");

  return (
    <div className="assistant__answer">
      <p className="assistant__text">{answer.text}</p>

      {view.kind === "tiles" && (
        <div className="assistant__tiles">
          {view.tiles.map((tile) => (
            <div className="assistant__tile" key={tile.label}>
              <strong>{tile.value}</strong>
              <span>{tile.label}</span>
            </div>
          ))}
        </div>
      )}
      {view.kind === "stacked" && (
        <div className="assistant__chart">
          <p className="assistant__chart-title">{table?.title}</p>
          <StackedBars rows={view.rows} segments={view.segments} />
        </div>
      )}
      {view.kind === "bars" && (
        <div className="assistant__chart">
          <p className="assistant__chart-title">
            {table?.title} · {view.measure}
          </p>
          <Bars
            rows={view.rows}
            scale={view.percent ? 100 : undefined}
            format={(value) => (view.percent ? `${value}%` : String(value))}
          />
        </div>
      )}

      {points.length > 0 && (
        <ul className="assistant__points">
          {points.map((point) => (
            <li key={point}>{point}</li>
          ))}
        </ul>
      )}

      <div className="assistant__tools">
        {answer.file && (
          <button
            className="button button--primary"
            type="button"
            onClick={() => onTake(answer.file!.token)}
          >
            Download {answer.file.filename}
          </button>
        )}
        {table && (
          <button className="viz-toggle" type="button" onClick={() => setTableOpen(true)}>
            Table ({table.total})
          </button>
        )}
        <span className="assistant__understood">{answer.understood}</span>
        <InfoButton title="How this was read" text={about} label="How this question was read" />
      </div>

      {table && (
        <Overlay open={tableOpen} onClose={() => setTableOpen(false)} title={table.title} size="lg">
          <AnswerTableView table={table} />
        </Overlay>
      )}
    </div>
  );
}

export function Assistant({ reach }: { reach: Reach; on: boolean }) {
  const [question, setQuestion] = useState("");
  const [turns, setTurns] = useState<Turn[]>([]);
  const [busy, setBusy] = useState(false);

  async function ask(text: string): Promise<void> {
    const asked = text.trim();
    if (asked.length < 2 || busy) return;
    setBusy(true);
    setQuestion("");
    setTurns((prior) => [{ question: asked, answer: null, error: null }, ...prior].slice(0, 12));
    try {
      const answer = await askAnalytics(asked);
      setTurns((prior) => [{ question: asked, answer, error: null }, ...prior.slice(1)]);
    } catch (cause) {
      const error = cause instanceof ApiError ? cause.message : "The assistant could not answer that.";
      setTurns((prior) => [{ question: asked, answer: null, error }, ...prior.slice(1)]);
    } finally {
      setBusy(false);
    }
  }

  async function take(token: string): Promise<void> {
    try {
      saveFile(await downloadAssistantFile(token));
    } catch (cause) {
      setTurns((prior) => [
        {
          question: "Download",
          answer: null,
          error: cause instanceof ApiError ? cause.message : "That file could not be downloaded.",
        },
        ...prior,
      ]);
    }
  }

  function submit(event: FormEvent): void {
    event.preventDefault();
    void ask(question);
  }

  return (
    <section className="panel assistant" aria-labelledby="assistant-title">
      <header className="panel__head">
        <h2 className="panel__title" id="assistant-title">
          Ask the assistant
        </h2>
        <InfoButton
          title="Ask the assistant"
          text={
            'Ask in English or Hinglish for any figure, list or file - "which teacher decided the most", "CSE ke rejected NPTEL ka excel".\n' +
            "It answers only from what your desk may see, shows the numbers as a chart, and keeps the full table and the file one click away."
          }
        />
      </header>
      <form className="assistant__ask" onSubmit={submit}>
        <input
          className="field__input"
          type="text"
          value={question}
          maxLength={500}
          placeholder="Ask about nominations, reviewers, reasons or a report…"
          aria-label="Your question"
          onChange={(event) => setQuestion(event.target.value)}
          disabled={busy}
        />
        <button className="button button--primary" type="submit" disabled={busy || question.trim().length < 2}>
          {busy ? "Working…" : "Ask"}
        </button>
      </form>
      <div className="assistant__examples">
        {EXAMPLES[reach].map((example) => (
          <button key={example} className="assistant__example" type="button" onClick={() => ask(example)} disabled={busy}>
            {example}
          </button>
        ))}
      </div>

      <ol className="assistant__turns" aria-live="polite">
        {turns.map((turn, index) => (
          <li key={`${turn.question}-${turns.length - index}`} className="assistant__turn">
            <p className="assistant__question">{turn.question}</p>
            {!turn.answer && !turn.error && <p className="assistant__thinking">Working it out…</p>}
            {turn.error && <p className="notice notice--gap">{turn.error}</p>}
            {turn.answer && <Answer answer={turn.answer} onTake={take} />}
          </li>
        ))}
      </ol>
    </section>
  );
}
