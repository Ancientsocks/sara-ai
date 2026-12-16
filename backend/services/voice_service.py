"""Voice sessions: lightweight, authenticated, in-process bookkeeping.

The actual audio pipeline runs in the browser (Web Speech recognition and
synthesis) against the existing provider-backed chat endpoint, so the server
does not proxy audio. These endpoints let the client announce a session, enforce
authentication/rate limits, and clean it up when the call ends.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass, field
from datetime import datetime
from typing import Dict, List, Optional

from core.security import utcnow


@dataclass
class VoiceSession:
    id: str
    user_id: uuid.UUID
    conversation_id: uuid.UUID
    model: str
    provider: Optional[str]
    transport: str = "browser"
    created_at: datetime = field(default_factory=utcnow)
    last_seen_at: datetime = field(default_factory=utcnow)
    turns: int = 0


class VoiceSessionRegistry:
    """Bounded registry; sessions expire so a dropped client cannot leak."""

    def __init__(self, max_sessions: int = 500, ttl_seconds: int = 6 * 60 * 60) -> None:
        self._sessions: Dict[str, VoiceSession] = {}
        self.max_sessions = max_sessions
        self.ttl_seconds = ttl_seconds

    def _prune(self) -> None:
        now = utcnow()
        expired = [
            key
            for key, session in self._sessions.items()
            if (now - session.last_seen_at).total_seconds() > self.ttl_seconds
        ]
        for key in expired:
            self._sessions.pop(key, None)
        if len(self._sessions) >= self.max_sessions:
            oldest = sorted(self._sessions.values(), key=lambda item: item.last_seen_at)
            for session in oldest[: len(self._sessions) - self.max_sessions + 1]:
                self._sessions.pop(session.id, None)

    def create(
        self,
        user_id: uuid.UUID,
        conversation_id: uuid.UUID,
        model: str,
        provider: Optional[str],
    ) -> VoiceSession:
        self._prune()
        session = VoiceSession(
            id=uuid.uuid4().hex,
            user_id=user_id,
            conversation_id=conversation_id,
            model=model,
            provider=provider,
        )
        self._sessions[session.id] = session
        return session

    def get(self, session_id: str, user_id: uuid.UUID) -> Optional[VoiceSession]:
        session = self._sessions.get(session_id)
        if session is None or session.user_id != user_id:
            return None
        session.last_seen_at = utcnow()
        return session

    def close(self, session_id: str, user_id: uuid.UUID) -> bool:
        session = self._sessions.get(session_id)
        if session is None or session.user_id != user_id:
            return False
        self._sessions.pop(session_id, None)
        return True

    def active(self, user_id: uuid.UUID) -> List[VoiceSession]:
        self._prune()
        return [item for item in self._sessions.values() if item.user_id == user_id]


registry = VoiceSessionRegistry()
