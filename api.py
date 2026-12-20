"""HTTP API for the React page.

Run: uvicorn api:app --reload --port 8000
The database is built once at startup; each request gets its own cursor on it, because a
single DuckDB connection must not be used from several threads at once.
"""
from contextlib import asynccontextmanager

from fastapi import FastAPI, HTTPException
from openai import AuthenticationError
from pydantic import BaseModel, Field

import agent
import llm

MODELS = ["openai/gpt-oss-120b", "openai/gpt-oss-20b"]
state = {}


@asynccontextmanager
async def lifespan(app: FastAPI):
    state["con"] = agent.connect()  # load CSVs and create the views once
    yield
    state["con"].close()


app = FastAPI(title="Ask My Portfolio", lifespan=lifespan)


class AskRequest(BaseModel):
    question: str = Field(min_length=1, max_length=500)
    model: str | None = None


@app.get("/api/models")
def models():
    return {"models": MODELS, "default": llm.DEFAULT_MODEL if llm.DEFAULT_MODEL in MODELS else MODELS[0]}


@app.post("/api/ask")
def ask(req: AskRequest):  # plain def: FastAPI runs it in a worker thread
    if req.model and req.model not in MODELS:
        raise HTTPException(400, f"Unknown model {req.model}. Choose one of {MODELS}.")
    try:
        result = agent.ask(req.question.strip(), model=req.model, con=state["con"].cursor())
    except AuthenticationError:
        raise HTTPException(502, "The model API rejected the key. Check LLM_API_KEY in .env.")
    except Exception as err:  # provider down, rate limit not cleared after retries, ...
        raise HTTPException(502, f"The model API failed: {type(err).__name__}: {err}")
    result["display_rows"] = [[agent.format_value(c, v) for c, v in zip(result["columns"], row)]
                              for row in result["rows"]]
    return result
