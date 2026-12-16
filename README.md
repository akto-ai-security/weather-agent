# Weather Agent (LangGraph + Bedrock Mantle)

A **LangGraph** ReAct agent backed by Amazon Bedrock Mantle or another OpenAI-compatible endpoint. It provides current weather and up to three days of forecasts from [wttr.in](https://wttr.in/) and converts temperatures between Celsius and Fahrenheit.

LangChain is used only for primitives (`ChatOpenAI`, `@tool`). The agent loop is a compiled LangGraph from `langgraph.prebuilt.create_react_agent`.

## Prerequisites

- Python 3.10+ (local dev) or Docker
- A Bedrock Mantle API key and base URL for your region

## Setup

```bash
python -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
```

Create a `.env` file in the project root:

```env
OPENAI_API_KEY=bedrock-api-key-***
OPENAI_BASE_URL=https://bedrock-mantle.ap-south-1.api.aws/v1
OPENAI_MODEL=openai.gpt-oss-20b
PORT=80
```

Default model is `openai.gpt-oss-20b` — the cheapest Bedrock Mantle option (~$0.07/1M input, ~$0.30/1M output vs 2× for 120b).

## Run locally (CLI)

```bash
python agent.py
```

## Run locally (HTTP API)

```bash
uvicorn app:app --reload --port 8000
```

```bash
curl http://localhost:8000/health

curl -X POST http://localhost:8000/chat \
  -H "Content-Type: application/json" \
  -d '{"message": "What is the weather in Paris?"}'
```

Interactive API docs: http://localhost:8000/docs

## Chat with New Relic tracing

Set `NEW_RELIC_LICENSE_KEY` in the HTTP container's environment to enable trace export. Set `NEW_RELIC_REGION` to `us`, `eu`, or `jp` for the license key's account and `NEW_RELIC_SERVICE_NAME` to distinguish this deployment. The default service is `akto-weather-agent`. Set `NEW_RELIC_CAPTURE_CONTENT=true` to include prompts, replies, tool arguments, and tool results. Enable content capture only with prompts and tool data you intend to send to that account.

Use the interactive CLI with the running image's configuration:

```bash
docker compose exec weather-agent python agent.py
```

Each completed turn prints the trace ID after New Relic accepts the upload. The HTTP `/chat` response also includes `trace_id`. Keep passing the same `thread_id` on HTTP follow-ups to retain the conversation context. Each turn gets a separate trace ID. An empty `trace_id` means tracing was off or the upload did not return an acceptance response. Check the HTTP container logs for the export result.

In New Relic **Query your data**, select the account tied to the ingest license and check the returned ID:

```sql
FROM Span
SELECT name, id, `parent.id`, `gen_ai.operation.name`, `gen_ai.tool.name`
WHERE `service.name` = 'akto-weather-agent' AND `trace.id` = '<TRACE_ID>'
SINCE 30 minutes ago
LIMIT 100
```

The Trace API accepts uploads asynchronously. Allow about a minute for spans to appear. The Akto connector reads the same service using a New Relic User key.

## Run with Docker

Create a `.env` file with your Bedrock credentials, then:

```bash
docker compose up --build
```

The service listens on `http://localhost:80` (host and container both use port 80).

```bash
curl -X POST http://localhost/chat \
  -H "Content-Type: application/json" \
  -d '{"message": "Is it warm in Mumbai right now?"}'
```

Stop the service:

```bash
docker compose down
```

## Project layout

```
agent.py            # LangGraph agent factory, invoke logic, CLI
app.py              # FastAPI HTTP server
session_store.py    # In-memory sessions (not LangGraph checkpointing)
tools.py            # Current weather, forecast, and conversion tools
new_relic_tracing.py # LangChain callbacks and Trace API export
Dockerfile
docker-compose.yml
requirements.txt
```

## How it works

1. `ChatOpenAI` calls Bedrock Mantle at `/v1/chat/completions`.
2. `create_react_agent` (LangGraph) runs a ReAct loop: the model may call tools, then answer.
3. `get_weather` fetches live data from wttr.in and returns a short summary.
4. **Sessions** use an in-app `SessionStore` keyed by `thread_id`. Each HTTP/CLI turn invokes the graph with only the current user message; recent cities from prior turns are injected as short context. This is **not** LangGraph’s checkpointer — the graph does not persist message history across invokes.

## Sessions

Each conversation is keyed by a **`thread_id`**. Reuse the same ID so follow-up questions can use session context (e.g. recently mentioned cities).

- First message without `thread_id` → server creates one and returns it
- Follow-up messages → send the same `thread_id` back
- Sessions live in memory inside the process (lost on restart)

Example multi-turn flow:

```bash
# Start a session
curl -X POST http://localhost/chat \
  -H "Content-Type: application/json" \
  -d '{"message": "What is the weather in Paris?"}'
# → {"reply": "...", "thread_id": "abc-123"}

# Continue the same session
curl -X POST http://localhost/chat \
  -H "Content-Type: application/json" \
  -d '{"message": "What about London?", "thread_id": "abc-123"}'

# End a session (optional)
curl -X DELETE http://localhost/sessions/abc-123
```

With docker-compose, each container has its own `SessionStore`. For multiple replicas, use a shared store (e.g. Redis) or adopt a LangGraph checkpointer backed by Redis/Postgres if you want full graph state persistence.

### Session-based guardrails (Akto gateway)

When the caller sends an **`x-session-id`** header on `/chat`, it is forwarded on the LLM calls so the Akto gateway can apply session-based guardrails. If the caller omits the header, no session header is sent upstream:

```bash
curl -X POST http://localhost/chat \
  -H "Content-Type: application/json" \
  -H "x-session-id: my-session-1" \
  -d '{"message": "What is the weather in Paris?"}'
```

## API

| Method | Path | Description |
|--------|------|-------------|
| GET | `/health` | Liveness check |
| POST | `/chat` | Send a message, get a reply |
| DELETE | `/sessions/{thread_id}` | Clear a conversation session |

**POST /chat** body:

```json
{
  "message": "What's the weather in Paris?",
  "thread_id": "optional-existing-session-id"
}
```

Response:

```json
{
  "reply": "...",
  "thread_id": "abc-123"
}
```
