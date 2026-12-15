# Run the weather agent locally

Run the commands from the repository root with Docker and Docker Compose v2.

## Configure Thor

Create a local `.env` file with these settings for the Thor gateway. Replace `<api_key>` with your API key. Git ignores `.env`. Compose supplies these settings to the HTTP container at startup, and the WebSocket container forwards requests through it.

```dotenv
OPENAI_API_KEY=<api_key>
OPENAI_BASE_URL=http://thor.akto.io/v1
OPENAI_MODEL=openai.gpt-oss-20b
PORT=8000
```

`PORT=8000` reproduces the original local HTTP port. Compose defaults to host port `80` if `PORT` is unset. Uvicorn listens on port `80` inside the HTTP container in either case.

## Build images locally

Build only the HTTP image with `docker compose build weather-agent`. Build both images with `docker compose --profile ws build`. Use the commands below when you want to build and start the containers together.

For local Python setup and the CLI or HTTP API, see [README.md](README.md).

## HTTP container

```bash
docker compose up -d --build weather-agent
curl -fsS http://localhost:8000/health
curl -fsS http://localhost:8000/chat \
  -H 'Content-Type: application/json' \
  -d '{"message":"What is the weather in Mumbai?"}'
```

The HTTP API returns `reply` and `thread_id`. Include that `thread_id` on a follow-up HTTP request to reuse the conversation context.

## WebSocket container

```bash
docker compose --profile ws up -d --build
curl -fsS http://localhost:8000/health
```

Compose starts both containers. The WebSocket service forwards each message to `http://weather-agent:80/chat` on the Compose network. The original local setup ran the WebSocket container as a separate Compose project and forwarded requests to `http://host.docker.internal:8000/chat`.

Connect to `ws://127.0.0.1:8765` with a WebSocket client such as `wscat`. Send the JSON line at the interactive prompt.

```bash
wscat -c ws://127.0.0.1:8765
```

```json
{"message":"What is the weather in Mumbai?"}
```

Expect an `{"type":"ack"}` frame followed by a frame with `type: "reply"` and the weather response in `reply`. The service also accepts `{"data":{"user_query":"What is the weather in Mumbai?"}}`. Each WebSocket message starts a fresh HTTP conversation.

To require authentication on the WebSocket handshake, set `WS_TOKEN` in `.env` before bringing up the service and send the same value in the `Authorization: Bearer <token>` handshake header.

The WebSocket container also exposes HTTP routes on `127.0.0.1:8766`. `POST /chat` forwards a message, `POST /chat-429` always returns HTTP 429 with `Retry-After: 30`, and `POST /chat-flaky` alternates between HTTP 429 with `Retry-After: 1` and forwarding the message, starting with 429.

## Stop the containers

```bash
docker compose --profile ws down
```
