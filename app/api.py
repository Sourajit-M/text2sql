"""
FastAPI Application
Exposes the text-to-SQL LangGraph pipeline as a REST API.
"""

from fastapi import FastAPI, HTTPException
from fastapi.responses import StreamingResponse
from pydantic import BaseModel
from typing import Optional
import json
import asyncio
from datetime import datetime

from app.graph import app_graph
from app.state import GraphState
from app.agents.explanation_agent import stream_explanation

from fastapi.middleware.cors import CORSMiddleware

api = FastAPI(
    title="Text-to-SQL API",
    description="Multi-agent text-to-SQL system with clarification engine.",
    version="0.1.0",
)

api.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],  # Allows all origins for local dev and easy deployment
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)


# ── Request / Response models ──────────────────────────────────────────────────

class ClarificationTurn(BaseModel):
    agent_question: str
    user_answer: str


class QueryRequest(BaseModel):
    question: str
    clarification_history: Optional[list[ClarificationTurn]] = None


class QueryResponse(BaseModel):
    success: bool
    needs_clarification: bool = False
    clarifying_question: Optional[str] = None
    final_answer: Optional[str] = None
    sql_query: Optional[str] = None
    query_result: Optional[list] = None
    clarification_history: Optional[list[ClarificationTurn]] = None
    error_message: Optional[str] = None


# ── Helpers ────────────────────────────────────────────────────────────────────

def build_initial_state(request: QueryRequest) -> GraphState:
    """Build initial LangGraph state from the API request."""
    incoming_history = [
        {"agent_question": turn.agent_question, "user_answer": turn.user_answer}
        for turn in (request.clarification_history or [])
    ]
    return {
        "question": request.question,
        "clarification_history": incoming_history,
        "clarification_retries": len(incoming_history),
        "is_clear": False,
        "schema_context": None,
        "sql_query": None,
        "validation_result": None,
        "validation_retries": 0,
        "query_result": None,
        "final_answer": None,
        "error_message": None,
        "pending_clarification": None,
        "current_node": None,
    }


def _sanitize_for_sse(data: dict) -> dict:
    """Make state data JSON-serializable for SSE."""
    sanitized = {}
    for key, value in data.items():
        if value is None:
            sanitized[key] = None
        elif isinstance(value, (str, int, float, bool)):
            sanitized[key] = value
        elif isinstance(value, (list, dict)):
            try:
                json.dumps(value)  # Test if serializable
                sanitized[key] = value
            except (TypeError, ValueError):
                sanitized[key] = str(value)
        else:
            sanitized[key] = str(value)
    return sanitized


# ── Routes ─────────────────────────────────────────────────────────────────────

@api.get("/health")
def health():
    return {"status": "ok"}


@api.post("/query", response_model=QueryResponse)
def query(request: QueryRequest):
    """
    Submit a natural language question about the e-commerce database.
    The system will clarify ambiguities, generate SQL, validate, execute,
    and return a plain-English explanation.
    """
    initial_state = build_initial_state(request)

    try:
        result: GraphState = app_graph.invoke(initial_state)
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))

    history = [
        ClarificationTurn(**turn)
        for turn in (result.get("clarification_history") or [])
    ]

    pending = result.get("pending_clarification")
    needs_clarification = bool(pending)
    success = result.get("final_answer") is not None

    return QueryResponse(
        success=success,
        needs_clarification=needs_clarification,
        clarifying_question=pending,
        final_answer=result.get("final_answer"),
        sql_query=result.get("sql_query"),
        query_result=result.get("query_result"),
        clarification_history=history if history else None,
        error_message=result.get("error_message"),
    )


@api.post("/query/stream")
async def query_stream(request: QueryRequest):
    """Stream agent progress as Server-Sent Events.

    Event types:
    - node_complete: fired after each LangGraph node finishes
    - explanation_token: individual tokens from the explanation (typewriter effect)
    - done: final result payload (same shape as /query response)
    - error: pipeline error
    """
    async def event_generator():
        initial_state = build_initial_state(request)
        accumulated_state = dict(initial_state)  # Track full state

        try:
            for event in app_graph.stream(initial_state, stream_mode="updates"):
                for node_name, node_output in event.items():
                    # Merge updates into accumulated state
                    accumulated_state.update(node_output)

                    payload = {
                        "event": "node_complete",
                        "node": node_name,
                        "data": _sanitize_for_sse(node_output),
                        "timestamp": datetime.utcnow().isoformat() + "Z",
                    }
                    yield f"data: {json.dumps(payload, default=str)}\n\n"
                    await asyncio.sleep(0.01)

            # Token-by-token explanation streaming
            # If the pipeline produced query results (explanation_agent ran),
            # re-stream the explanation token by token for typewriter effect
            if accumulated_state.get("query_result") is not None and accumulated_state.get("error_message") is None:
                explanation_tokens = []
                for token in stream_explanation(accumulated_state):
                    explanation_tokens.append(token)
                    token_payload = {
                        "event": "explanation_token",
                        "token": token,
                        "timestamp": datetime.utcnow().isoformat() + "Z",
                    }
                    yield f"data: {json.dumps(token_payload)}\n\n"
                    await asyncio.sleep(0.005)

                # Override the accumulated final_answer with the streamed version
                accumulated_state["final_answer"] = "".join(explanation_tokens)

            # Build final response from accumulated state
            history = [
                {"agent_question": t["agent_question"], "user_answer": t["user_answer"]}
                for t in (accumulated_state.get("clarification_history") or [])
            ]
            pending = accumulated_state.get("pending_clarification")

            done_payload = {
                "event": "done",
                "result": {
                    "success": accumulated_state.get("final_answer") is not None,
                    "needs_clarification": bool(pending),
                    "clarifying_question": pending,
                    "final_answer": accumulated_state.get("final_answer"),
                    "sql_query": accumulated_state.get("sql_query"),
                    "query_result": accumulated_state.get("query_result"),
                    "clarification_history": history if history else None,
                    "error_message": accumulated_state.get("error_message"),
                },
                "timestamp": datetime.utcnow().isoformat() + "Z",
            }
            yield f"data: {json.dumps(done_payload, default=str)}\n\n"

        except Exception as e:
            yield f"data: {json.dumps({'event': 'error', 'message': str(e)})}\n\n"

    return StreamingResponse(
        event_generator(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "Connection": "keep-alive", "X-Accel-Buffering": "no"},
    )


# ── Mount built frontend if available ──────────────────────────────────────────
import os
from fastapi.staticfiles import StaticFiles

frontend_dist = os.path.join(os.path.dirname(os.path.dirname(__file__)), "frontend", "dist")
if os.path.isdir(frontend_dist):
    api.mount("/", StaticFiles(directory=frontend_dist, html=True), name="static")

