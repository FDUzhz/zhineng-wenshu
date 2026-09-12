import asyncio
import json

from services.streaming import stream_queue_events


def _payload(encoded_event: str) -> dict:
    data_line = next(
        line for line in encoded_event.splitlines() if line.startswith("data:")
    )
    return json.loads(data_line.removeprefix("data:").strip())


def test_stream_queue_events_emits_heartbeat_while_queue_is_idle():
    async def exercise():
        queue = asyncio.Queue()
        stream = stream_queue_events(queue, run_id="run-1", heartbeat_interval=0.01)

        encoded = await anext(stream)
        payload = _payload(encoded)

        assert "event: heartbeat" in encoded
        assert payload["kind"] == "heartbeat"
        assert payload["run_id"] == "run-1"
        await stream.aclose()

    asyncio.run(exercise())


def test_stream_queue_events_stops_after_terminal_event():
    async def exercise():
        queue = asyncio.Queue()
        queue.put_nowait({"type": "done", "data": {"message": "ok"}})
        stream = stream_queue_events(queue, run_id="run-2", heartbeat_interval=1)

        encoded = await anext(stream)

        assert "event: terminal" in encoded
        try:
            await anext(stream)
        except StopAsyncIteration:
            return
        raise AssertionError("stream should stop after the terminal event")

    asyncio.run(exercise())
