from django.db import IntegrityError, OperationalError
from rest_framework import status
from rest_framework.response import Response
from rest_framework.views import exception_handler


def custom_exception_handler(exc: Exception, context: dict[str, object]) -> Response | None:
    if isinstance(exc, OperationalError):
        return Response(
            {"detail": "Database temporarily busy; please retry.", "code": "db_busy"},
            status=status.HTTP_503_SERVICE_UNAVAILABLE,
            headers={"Retry-After": "1"},
        )
    if isinstance(exc, IntegrityError):
        return Response(
            {
                "detail": "Concurrent modification or uniqueness conflict.",
                "code": "integrity_conflict",
            },
            status=status.HTTP_409_CONFLICT,
        )
    return exception_handler(exc, context)
