"""Send one bounded gesture to the existing owner-bound Lightrays session."""

import re
from typing import Annotated, Literal, get_args

import httpx
from pydantic import BaseModel, Field, model_validator

from streamarr.modules.gaming.services import lightrays

# The order matches the W3C standard controller layout, including Guide at 16.
GameButtonName = Literal[
    "A",
    "B",
    "X",
    "Y",
    "LB",
    "RB",
    "LT",
    "RT",
    "View",
    "Menu",
    "L3",
    "R3",
    "Up",
    "Down",
    "Left",
    "Right",
    "Xbox",
]
GameButtons = Annotated[list[GameButtonName], Field(min_length=1, max_length=4)]
InputDuration = Annotated[int, Field(ge=50, le=300, strict=True)]
StickAxis = Annotated[float, Field(ge=-1, le=1, strict=True, allow_inf_nan=False)]


class StickPosition(BaseModel, extra="forbid"):
    x: StickAxis = Field(default=0, description="Left -1 to right +1")
    y: StickAxis = Field(default=0, description="Up -1 to down +1")

    @model_validator(mode="after")
    def displaced(self):
        if self.x == 0 and self.y == 0:
            raise ValueError("Provide a nonzero stick direction.")
        return self


class GameInput(BaseModel, extra="forbid"):
    buttons: GameButtons | None = None
    left_stick: StickPosition | None = None
    right_stick: StickPosition | None = None
    duration_ms: InputDuration = 120

    @model_validator(mode="after")
    def valid_controls(self):
        if not (self.buttons or self.left_stick or self.right_stick):
            raise ValueError("Choose buttons or a stick direction.")
        if self.buttons:
            keys = set(self.buttons)
            if (
                len(keys) != len(self.buttons)
                or {"Up", "Down"} <= keys
                or {"Left", "Right"} <= keys
            ):
                raise ValueError("Choose distinct, compatible buttons.")
        return self

    def wire(self) -> dict:
        labels = get_args(GameButtonName)
        return {
            "buttons": [labels.index(name) for name in self.buttons or ()],
            "sticks": [
                axis
                for stick in (self.left_stick, self.right_stick)
                for axis in ((stick.x, stick.y) if stick else (0, 0))
            ],
            "duration_ms": self.duration_ms,
        }

    async def send(self, owner: str, session_id: str) -> bool:
        if not re.fullmatch(r"[a-f0-9]{16}", session_id):
            return False
        node = await lightrays.session_host(session_id)
        token = node.token(owner, f"lightrays:input:{session_id}", minutes=1)
        # Replaying input after a timeout could repeat an in-game action.
        async with httpx.AsyncClient(
            timeout=3, trust_env=False, follow_redirects=False
        ) as client:
            response = await client.post(
                f"{node.url}/api/input/{session_id}",
                headers={"Authorization": f"Bearer {token}"},
                json=self.wire(),
            )
            return (
                response.status_code == 200
                and response.json().get("status") == "released"
            )
