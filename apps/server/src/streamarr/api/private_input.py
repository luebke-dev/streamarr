"""Keep rejected request bodies with secrets out of validation errors."""

from fastapi import HTTPException
from fastapi.exceptions import RequestValidationError
from fastapi.routing import APIRoute


class PrivateInputRoute(APIRoute):
    validation_message = "Invalid private settings"

    def get_route_handler(self):
        handler = super().get_route_handler()

        async def route(request):
            try:
                return await handler(request)
            except RequestValidationError:
                # Validation errors for a missing field normally echo the whole
                # request body, including any sibling credentials.
                raise HTTPException(422, self.validation_message) from None

        return route
