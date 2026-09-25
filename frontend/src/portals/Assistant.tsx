/* The analytics assistant: ask in your own words, get an answer, a table and a file.
 *
 * The question is read on the server by the local model into a request from fixed
 * lists, and the server computes the answer from this desk's own reach - the model
 * never sees a row (src/analytics/assistant.py). This screen shows what it
 * understood, so a reader can tell at once when it read the question wrongly, and
 * hands over any file it built.
 */

import { useState, type FormEvent } from "react";
import { ApiError, askAnalytics, downloadAssistantFile, saveFile } from "../api/client";
import type { AssistantAnswer, Reach } from "../api/types";

interface Turn {
  question: string;
  answer: AssistantAnswer | null;
  error: string | null;
}

const EXAMPLES: Record<Reach, string[]> = {
  school: [
    "Master report as a designed Excel",
    "Which teacher decided the most last month?",
    "CSE ke rejected NPTEL ka Excel chahiye",
    "Why are internships being rejected?",
    "Department wise acceptance",
  ],
  department: [
    "Why were nominations rejected this month?",
    "What gets accepted most in NPTEL?",
    "Timeline for this year as CSV",
    "Top 10 students who applied most",
    "Master report as a designed Excel",
  ],
};

export function Assistant({ reach, on }: { reach: Reach; on: boolean }) {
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
        <span className={`chip ${on ? "chip--met" : "chip--pending"}`}>
          {on ? "Runs on this server" : "Keyword mode"}
        </span>
      </header>
      <p className="fineprint">
        Ask in English or Hinglish for any figure, list or file - "which teacher decided the
        most", "CSE ke rejected NPTEL ka excel". It answers from what this desk may see, and
        says what it understood.
      </p>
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
            {!turn.answer && !turn.error && <p className="fineprint">Reading your question…</p>}
            {turn.error && <p className="notice notice--gap">{turn.error}</p>}
            {turn.answer && (
              <div className="assistant__answer">
                <p className="assistant__understood">
                  <span>Understood as</span> {turn.answer.understood}
                </p>
                <p className="assistant__text">{turn.answer.text}</p>
                {turn.answer.summary && turn.answer.summary.points.length > 0 && (
                  <ul className="assistant__points">
                    {turn.answer.summary.points.map((point) => (
                      <li key={point}>{point}</li>
                    ))}
                  </ul>
                )}
                {turn.answer.table && turn.answer.table.rows.length > 0 && (
                  <div className="viz-table-wrap">
                    <table className="viz-table">
                      <caption>
                        {turn.answer.table.title}
                        {turn.answer.table.total > turn.answer.table.rows.length &&
                          ` - first ${turn.answer.table.rows.length} of ${turn.answer.table.total}`}
                      </caption>
                      <thead>
                        <tr>
                          {turn.answer.table.columns.map((column) => (
                            <th key={column} scope="col">
                              {column}
                            </th>
                          ))}
                        </tr>
                      </thead>
                      <tbody>
                        {turn.answer.table.rows.map((row, rowIndex) => (
                          <tr key={rowIndex}>
                            {row.map((cell, cellIndex) => (
                              <td key={cellIndex}>{cell}</td>
                            ))}
                          </tr>
                        ))}
                      </tbody>
                    </table>
                  </div>
                )}
                {turn.answer.file && (
                  <button className="button" type="button" onClick={() => take(turn.answer!.file!.token)}>
                    Download {turn.answer.file.filename}
                  </button>
                )}
                {turn.answer.notes.map((note) => (
                  <p key={note} className="fineprint">
                    {note}
                  </p>
                ))}
              </div>
            )}
          </li>
        ))}
      </ol>
    </section>
  );
}
