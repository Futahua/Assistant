"""Shared OpenCode subprocess + REST client.

Replaces duplicated session-creation / dispatch / polling logic in
call_llm() and browse_mode_decision().

Callers documented with their specific parameters below — do NOT silently
normalize differences without updating this docstring.

Caller comparison (before extraction):
  browse_mode_decision: subprocess_timeout=30, poll_count=15, poll_interval=1.0, no cancel_token
  call_llm:             subprocess_timeout=60, poll_count=30, poll_interval=2.0, cancel_token
  browse_mode_decision: parses for "browse"/"answer" keyword
  call_llm:             parses for step-finish marker
"""

from __future__ import annotations

import asyncio
import base64
import json
import logging
import os
import urllib.request
from typing import Any

logger = logging.getLogger(__name__)


async def _async_urlopen(req: urllib.request.Request, timeout: int = 5) -> object:
    """Non-blocking wrapper around urllib.request.urlopen."""
    return await asyncio.to_thread(urllib.request.urlopen, req, timeout=timeout)


DEFAULT_OPENCODE_EXE = (
    r"C:\Users\admin\AppData\Roaming\npm\node_modules\opencode-ai"
    r"\node_modules\opencode-windows-x64\bin\opencode.exe"
)


class OpenCodeClientError(Exception):
    """Raised when OpenCode session creation, dispatch, or polling fails."""


class OpenCodeClient:
    """Creates an OpenCode session, dispatches a prompt, and polls for the response.

    Usage:
        client = OpenCodeClient.from_config(config, model_name)
        messages = await client.complete(prompt, timeout=60, poll_count=30)

    The caller is responsible for parsing the returned messages list according
    to their expected response format.
    """

    def __init__(
        self,
        opencode_url: str = "http://localhost:4099",
        model: str = "",
        opencode_exe: str = "",
        server_pass: str = "",
    ) -> None:
        self.opencode_url = opencode_url.rstrip("/")
        self.model = model or "opencode/big-pickle"
        self.opencode_exe = opencode_exe or DEFAULT_OPENCODE_EXE
        self.server_pass = server_pass

    @classmethod
    def from_config(cls, config: Any, model_name: str | None = None) -> OpenCodeClient:
        """Construct from a BrowserConfig-like object."""
        opencode_url = getattr(config, "agent_opencode_url", "http://localhost:4099")
        active_model = (
            model_name
            or getattr(config, "agent_opencode_model", "")
            or "opencode/big-pickle"
        )
        server_pass = os.environ.get("OPENCODE_SERVER_PASSWORD", "")
        return cls(
            opencode_url=opencode_url,
            model=active_model,
            server_pass=server_pass,
        )

    def _auth_header(self) -> dict[str, str]:
        if not self.server_pass:
            return {}
        auth_bytes = base64.b64encode(
            f"opencode:{self.server_pass}".encode()
        ).decode()
        return {"Authorization": f"Basic {auth_bytes}"}

    async def create_session(self) -> str:
        """POST /session, return session_id."""
        payload = json.dumps({"model": self.model}).encode("utf-8")
        req = urllib.request.Request(
            f"{self.opencode_url}/session",
            data=payload,
            headers={"Content-Type": "application/json", **self._auth_header()},
            method="POST",
        )
        try:
            resp = await _async_urlopen(req, timeout=5)
            with resp:
                data = json.loads(resp.read())
        except Exception as e:
            raise OpenCodeClientError(f"Session creation failed: {e}") from e

        session_id = data.get("id")
        if not session_id:
            raise OpenCodeClientError(f"No session id in response: {data}")
        return session_id

    async def _dispatch_subprocess(
        self,
        prompt: str,
        session_id: str,
        timeout: int = 60,
        cancel_token: asyncio.Event | None = None,
    ) -> None:
        """Run ``opencode.exe run`` in a subprocess.

        On timeout or cancellation the subprocess is killed.
        """
        proc_args = [
            self.opencode_exe,
            "run",
            prompt,
            "--model",
            self.model,
            "--session",
            session_id,
            "--attach",
            self.opencode_url,
        ]
        if self.server_pass:
            proc_args += ["--password", self.server_pass]

        env = os.environ.copy()
        if self.server_pass:
            env.pop("OPENCODE_SERVER_PASSWORD", None)

        proc = await asyncio.create_subprocess_exec(
            *proc_args,
            env=env,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
        )

        try:
            if cancel_token is not None:
                await self._wait_with_cancel(proc, timeout, cancel_token)
            else:
                stdout, stderr = await asyncio.wait_for(
                    proc.communicate(), timeout=timeout
                )
                if proc.returncode != 0:
                    err = (stderr or b"").decode("utf-8", errors="replace")[:200]
                    raise OpenCodeClientError(
                        f"Subprocess exited {proc.returncode}: {err}"
                    )
        except asyncio.TimeoutError:
            try:
                proc.kill()
            except Exception:
                pass
            raise OpenCodeClientError(
                f"Subprocess timed out after {timeout}s"
            ) from None

    async def _wait_with_cancel(
        self,
        proc: asyncio.subprocess.Process,
        timeout: int,
        cancel_token: asyncio.Event,
    ) -> None:
        """Wait for subprocess, respecting cancel_token."""

        async def _wait_proc():
            return await proc.communicate()

        async def _wait_cancel():
            await cancel_token.wait()
            return None, None

        done, pending = await asyncio.wait(
            [
                asyncio.create_task(_wait_proc()),
                asyncio.create_task(_wait_cancel()),
            ],
            timeout=timeout,
            return_when=asyncio.FIRST_COMPLETED,
        )
        for t in pending:
            t.cancel()
            try:
                await t
            except asyncio.CancelledError:
                pass

        if cancel_token.is_set():
            try:
                proc.kill()
            except Exception:
                pass
            raise OpenCodeClientError("Cancelled by operator")

        stdout, stderr = None, None
        for task in done:
            result = task.result()
            if result is not None:
                stdout, stderr = result
                break

        if stdout is None:
            try:
                proc.kill()
            except Exception:
                pass
            raise OpenCodeClientError("Subprocess timed out with cancel_token")

        if proc.returncode != 0:
            err = (stderr or b"").decode("utf-8", errors="replace")[:200]
            raise OpenCodeClientError(f"Subprocess exited {proc.returncode}: {err}")

    async def _poll_messages(
        self,
        session_id: str,
        poll_count: int = 30,
        poll_interval: float = 2.0,
    ) -> list[dict]:
        """GET /session/{id}/message, return message list."""
        get_req = urllib.request.Request(
            f"{self.opencode_url}/session/{session_id}/message",
            method="GET",
            headers=self._auth_header(),
        )
        for attempt in range(1, poll_count + 1):
            await asyncio.sleep(poll_interval)
            try:
                resp = await _async_urlopen(get_req, timeout=5)
                with resp:
                    msgs = json.loads(resp.read())
            except Exception as e:
                logger.warning("Poll attempt %d failed: %s", attempt, e)
                continue
            if msgs:
                return msgs
        raise OpenCodeClientError(
            f"Polling timed out after {poll_count * poll_interval}s"
        )

    async def complete(
        self,
        prompt: str,
        timeout: int = 60,
        poll_count: int = 30,
        poll_interval: float = 2.0,
        cancel_token: asyncio.Event | None = None,
    ) -> list[dict]:
        """Create session, dispatch subprocess, poll for messages.

        Returns the complete messages list from the session.
        The caller is responsible for parsing out the assistant response.
        """
        session_id = await self.create_session()
        await self._dispatch_subprocess(prompt, session_id, timeout, cancel_token)
        return await self._poll_messages(session_id, poll_count, poll_interval)
