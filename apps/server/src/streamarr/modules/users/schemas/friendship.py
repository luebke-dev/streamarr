import uuid

from pydantic import BaseModel


class FriendUserRead(BaseModel):
    guid: uuid.UUID
    email: str
    first_name: str
    last_name: str
    preferred_username: str | None = None
    picture: str | None = None

    model_config = {"from_attributes": True}


class FriendshipRead(BaseModel):
    guid: uuid.UUID
    status: str
    requester: FriendUserRead
    addressee: FriendUserRead

    model_config = {"from_attributes": True}
