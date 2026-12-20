# AI logs

AI tools were used throughout, as the brief allows. This folder holds the chat history.

| File | What it is |
|---|---|
| `claude-chat.md` | The main Claude conversation: data checks, design, code, evals, debugging, README |
| `claude-chat.json` | The same conversation as exported from Claude (raw) |

How the AI was used:
- Explaining the finance concepts and inspecting the data (found the GB1 pence prices and the CHF fee).
- Designing the approach; I chose to keep the CSVs untouched, keep result rows away from the model,
  use two open models on Groq, and fix column names rather than prompts.
- Writing code, which I reviewed, applied and ran myself (`check.py`, evals, the web app).
- Reading eval failures and drafting the README.

Every number in the README comes from running the code, and the expected answers come from
`ground_truth.py`, not from the AI.
