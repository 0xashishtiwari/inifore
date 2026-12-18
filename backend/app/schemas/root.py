"""Response schemas for the root endpoint."""

from pydantic import BaseModel


class RootResponse(BaseModel):
    """Payload returned by ``GET /``."""

    message: str
    version: str
