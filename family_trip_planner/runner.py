"""Interactive CLI and programmatic runner for the Family Trip Planner ADK App.

Wires:
- Persistent session storage (``DatabaseSessionService`` / ``VertexAiSessionService``)
- Long-term memory (``VertexAiMemoryBankService`` / persistent SQLite store)
- OpenTelemetry end-to-end request spans
- Structured JSON logging
- Graceful draining of the asynchronous background memory worker on exit
"""

from __future__ import annotations

import asyncio
import sys
import uuid

from google.adk.runners import Runner
from google.genai import types

from .agent import app
from .config.secrets import get_secret_provider
from .config.settings import get_settings
from .memory.async_memory_manager import get_async_memory_manager
from .memory.session_factory import build_adk_memory_service, build_adk_session_service
from .observability.structured_logging import configure_structured_logging, get_logger
from .observability.tracing import configure_tracing, get_tracer

logger = get_logger("runner")
tracer = get_tracer("family_trip_planner.runner")


async def run_interactive_session(
    *,
    user_id: str = "family_demo_user",
    session_id: str | None = None,
) -> None:
    """Run an interactive terminal session backed by persistent ADK services."""
    settings = get_settings()
    secrets = get_secret_provider()
    configure_structured_logging(settings)
    configure_tracing(settings)

    # Ensure Gemini API key is available from Secret Manager when not using Vertex AI
    if not secrets.get_secret("gemini-api-key") and not settings.gcp_project_id:
        logger.warning(
            "No GOOGLE_API_KEY or GCP_PROJECT_ID detected; live Gemini calls require credentials."
        )

    session_service = build_adk_session_service(settings=settings, secrets=secrets)
    memory_service = build_adk_memory_service(settings=settings)
    runner = Runner(
        app=app,
        session_service=session_service,
        memory_service=memory_service,
        auto_create_session=True,
    )

    active_session_id = session_id or f"trip-{uuid.uuid4().hex[:8]}"
    sys.stdout.write(
        "\n=== Family Trip Planner Agent (Google ADK) ===\n"
        f"Session ID: {active_session_id} | Type 'exit' to quit.\n\n"
    )
    sys.stdout.flush()

    try:
        while True:
            try:
                user_text = input("You: ").strip()
            except (EOFError, KeyboardInterrupt):
                break
            if not user_text:
                continue
            if user_text.lower() in {"exit", "quit"}:
                break

            with tracer.start_as_current_span("user.turn") as span:
                span.set_attribute("session.id", active_session_id)
                span.set_attribute("user.id", user_id)

                content = types.Content(
                    role="user",
                    parts=[types.Part.from_text(text=user_text)],
                )
                async for event in runner.run_async(
                    user_id=user_id,
                    session_id=active_session_id,
                    new_message=content,
                ):
                    if event.content and event.content.parts:
                        text_chunks = [p.text for p in event.content.parts if p.text]
                        if text_chunks and event.is_final_response():
                            sys.stdout.write(f"\nAgent: {''.join(text_chunks)}\n\n")
                            sys.stdout.flush()
    finally:
        await get_async_memory_manager().close()


def cli_main() -> None:
    """Entry point registered in pyproject.toml [project.scripts]."""
    asyncio.run(run_interactive_session())


if __name__ == "__main__":
    cli_main()
