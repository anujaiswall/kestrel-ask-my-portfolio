import { useEffect, useState } from "react";

const EXAMPLES = [
  "What was the total market value of all accounts in USD on 2026-09-30?",
  "Which account had the highest return in Q3 2026, excluding deposits and withdrawals?",
  "How much was paid in fees in 2026, by account?",
  "What is the realized gain on all sales in 2026?",
  "What share of the total portfolio was in equities on 2026-06-30?",
  "What was the bond fund's dividend yield in 2025?",
];
const FALLBACK_MODELS = ["openai/gpt-oss-120b", "openai/gpt-oss-20b"];

export default function App() {
  const [question, setQuestion] = useState("");
  const [models, setModels] = useState(FALLBACK_MODELS);
  const [model, setModel] = useState(FALLBACK_MODELS[0]);
  const [loading, setLoading] = useState(false);
  const [result, setResult] = useState(null);
  const [error, setError] = useState(null);

  useEffect(() => {
    fetch("/api/models")
      .then((r) => (r.ok ? r.json() : Promise.reject()))
      .then((d) => {
        setModels(d.models);
        setModel(d.default);
      })
      .catch(() => {}); // the ask call reports the API being down
  }, []);

  async function ask(q = question) {
    const text = q.trim();
    if (!text || loading) return;
    setQuestion(text);
    setLoading(true);
    setError(null);
    setResult(null);
    try {
      const res = await fetch("/api/ask", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ question: text, model }),
      });
      const body = await res.json().catch(() => null);
      if (!body) throw new TypeError("no JSON"); // the Vite proxy answers with an empty 502 when the API is down
      if (!res.ok) throw new Error(detail(body) || `The API returned ${res.status}.`);
      setResult(body);
    } catch (err) {
      setError(
        err instanceof TypeError
          ? "Can't reach the API. Is it running? Start it with: uvicorn api:app --port 8000"
          : err.message
      );
    } finally {
      setLoading(false);
    }
  }

  return (
    <main>
      <h1>Ask My Portfolio</h1>
      <p className="sub">Questions about the Kestrel accounts, answered from the data with the SQL shown.</p>

      <form
        onSubmit={(e) => {
          e.preventDefault();
          ask();
        }}
      >
        <input
          value={question}
          onChange={(e) => setQuestion(e.target.value)}
          placeholder="e.g. What was ACC-1 worth on 2026-02-27?"
          aria-label="Question"
        />
        <select value={model} onChange={(e) => setModel(e.target.value)} aria-label="Model">
          {models.map((m) => (
            <option key={m} value={m}>
              {m.replace("openai/", "")}
            </option>
          ))}
        </select>
        <button type="submit" disabled={loading || !question.trim()}>
          {loading ? "Thinking…" : "Ask"}
        </button>
      </form>

      <div className="chips">
        {EXAMPLES.map((q) => (
          <button key={q} className="chip" onClick={() => ask(q)} disabled={loading}>
            {q}
          </button>
        ))}
      </div>

      {loading && <p className="muted">Thinking… writing and running a query.</p>}
      {error && <div className="box error">{error}</div>}
      {result && <Result r={result} />}
    </main>
  );
}

function Result({ r }) {
  const single = r.status === "answered" && r.rows.length === 1;
  return (
    <section>
      {r.status === "refused" && (
        <div className="box refused">
          <strong>{r.answer}</strong>
          {r.explanation && <p>{r.explanation}</p>}
        </div>
      )}
      {r.status === "error" && <div className="box error">{r.answer}</div>}

      {r.status === "answered" && (
        <>
          {single ? <p className="answer">{r.answer}</p> : <p className="answer small">{r.rows.length} rows</p>}
          {r.explanation && <p className="explanation">{r.explanation}</p>}
        </>
      )}

      {r.sql && (
        <>
          <h2>SQL that ran</h2>
          <pre>{r.sql.trim()}</pre>
        </>
      )}

      {r.columns.length > 0 && r.display_rows.length > 0 && (
        <>
          <h2>Rows</h2>
          <div className="table-wrap">
            <table>
              <thead>
                <tr>
                  {r.columns.map((c) => (
                    <th key={c}>{c}</th>
                  ))}
                </tr>
              </thead>
              <tbody>
                {r.display_rows.map((row, i) => (
                  <tr key={i}>
                    {row.map((v, j) => (
                      <td key={j}>{v}</td>
                    ))}
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </>
      )}

      {r.warnings.length > 0 && (
        <ul className="warnings">
          {r.warnings.map((w) => (
            <li key={w}>⚠ {w}</li>
          ))}
        </ul>
      )}

      <p className="meta">
        {r.model.replace("openai/", "")} · {r.latency_s.toFixed(2)}s
        {r.waited_s > 0 && ` (+${r.waited_s.toFixed(1)}s rate-limit wait)`} ·{" "}
        {r.cost_usd == null ? "cost n/a" : `$${r.cost_usd.toFixed(6)} est.`} · {r.input_tokens + r.output_tokens} tokens
        · {r.attempts} attempt{r.attempts === 1 ? "" : "s"}
      </p>
    </section>
  );
}

function detail(body) {
  if (!body) return null;
  if (typeof body.detail === "string") return body.detail;
  if (Array.isArray(body.detail)) return body.detail.map((d) => d.msg).join("; ");
  return null;
}
