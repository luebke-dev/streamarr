"""Send one bounded gesture to the existing owner-bound Lightrays session."""

from typing import Annotated, ClassVar, Literal, get_args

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


class SessionGesture(BaseModel, extra="forbid"):
    action: ClassVar[Literal["input", "keyboard-mouse"]]
    duration_ms: InputDuration = 120

    def wire(self) -> dict:
        return self.model_dump(exclude_none=True)

    async def send(self, owner: str, session_id: str) -> bool:
        endpoint = await lightrays.session_endpoint(owner, session_id, self.action)
        if endpoint is None:
            return False
        url, headers = endpoint
        # Replaying input after a timeout could repeat an in-game action.
        async with httpx.AsyncClient(
            timeout=3, trust_env=False, follow_redirects=False
        ) as client:
            response = await client.post(
                url,
                headers=headers,
                json=self.wire(),
            )
            return (
                response.status_code == 200
                and response.json().get("status") == "released"
            )


class GameInput(SessionGesture):
    action = "input"
    buttons: GameButtons | None = None
    left_stick: StickPosition | None = None
    right_stick: StickPosition | None = None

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


# KeyboardEvent.code is resolved by the runner's existing Linux key map.
# Only identifiers, never text, clipboard payloads or arbitrary input events.
GameKeys = Annotated[
    list[Annotated[str, Field(strict=True, pattern=r"^[A-Z][a-zA-Z0-9]{1,21}$")]],
    Field(min_length=1, max_length=4),
]
MouseButton = Literal["left", "middle", "right", "back", "forward"]
MouseCoordinate = Annotated[float, Field(ge=0, le=1, strict=True, allow_inf_nan=False)]
MouseDelta = Annotated[int, Field(ge=-2048, le=2048, strict=True)]
WheelDelta = Annotated[int, Field(ge=-600, le=600, strict=True)]


class GameMouse(BaseModel, extra="forbid"):
    x: MouseCoordinate | None = None
    y: MouseCoordinate | None = None
    dx: MouseDelta = 0
    dy: MouseDelta = 0
    buttons: list[MouseButton] = Field(default_factory=list, max_length=3)
    wheel_x: WheelDelta = 0
    wheel_y: WheelDelta = 0

    @model_validator(mode="after")
    def valid_mouse(self):
        absolute = self.x is not None
        relative = self.dx or self.dy
        if absolute != (self.y is not None) or (absolute and relative):
            raise ValueError("Choose one x/y position or a relative dx/dy motion.")
        if len(set(self.buttons)) != len(self.buttons):
            raise ValueError("Choose distinct mouse buttons.")
        if not (absolute or relative or self.buttons or self.wheel_x or self.wheel_y):
            raise ValueError("Choose a mouse movement, button or scroll.")
        return self


class KeyboardMouseInput(SessionGesture):
    action = "keyboard-mouse"
    keys: GameKeys | None = None
    mouse: GameMouse | None = None

    @model_validator(mode="after")
    def valid_controls(self):
        if not self.keys and not self.mouse:
            raise ValueError("Choose keys or a mouse action.")
        if self.keys and len(set(self.keys)) != len(self.keys):
            raise ValueError("Choose distinct keys.")
        return self

    def wire(self) -> dict:
        payload = super().wire()
        if self.mouse:
            names = get_args(MouseButton)
            payload["mouse"]["buttons"] = [names.index(b) for b in self.mouse.buttons]
        return payload
