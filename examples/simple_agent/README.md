# Simple Agent Example

Minimal LangGraph agent deployed as Azure Functions HTTP endpoints.
Two nodes (`greet` -> `farewell`) connected sequentially.

## Prerequisites

- [Azure Functions Core Tools](https://learn.microsoft.com/azure/azure-functions/functions-run-local) v4+
- Python 3.11+ and `curl`

## Run locally

```bash
cd examples/simple_agent
pip install -r requirements.txt
func start
```

## Test

```bash
# Invoke the agent
curl -X POST http://localhost:7071/api/graphs/simple_agent/invoke \
  -H "Content-Type: application/json" \
  -d '{"input": {"messages": [{"role": "human", "content": "World"}], "greeting": ""}}'

# Stream the agent response
curl -N -X POST http://localhost:7071/api/graphs/simple_agent/stream \
  -H "Content-Type: application/json" \
  -d '{"input": {"messages": [{"role": "human", "content": "World"}], "greeting": ""}}'

# Health check
curl http://localhost:7071/api/health
```

## Against a deployed Function App

The same calls work against a deployed app. Set `BASE` and, when the function
auth level requires it, `FUNCTION_KEY` (sent as `?code=`):

```bash
BASE=http://localhost:7071/api            # or https://<app>.azurewebsites.net/api
CODE=${FUNCTION_KEY:+?code=$FUNCTION_KEY}

curl -fsS "$BASE/health$CODE"

curl -fsS -X POST "$BASE/graphs/simple_agent/invoke$CODE" \
  -H "Content-Type: application/json" \
  -d '{"input": {"messages": [{"role": "human", "content": "World"}], "greeting": ""}}'

# -N disables curl buffering. /stream is buffered SSE: frames arrive after the
# run completes, not token by token (see true_streaming_agent for true streaming).
curl -fsSN -X POST "$BASE/graphs/simple_agent/stream$CODE" \
  -H "Content-Type: application/json" -H "Accept: text/event-stream" \
  -d '{"input": {"messages": [{"role": "human", "content": "World"}], "greeting": ""}}'
```

For a step-by-step walkthrough of expected error response shapes and troubleshooting without cloud credentials, see the [native invocation troubleshooting guide](../../docs/troubleshooting.md#no-credentials-native-invocation-troubleshooting).
