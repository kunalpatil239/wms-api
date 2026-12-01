from django.db import DatabaseError, connection
from django.urls import include, path
from rest_framework import status
from rest_framework.decorators import api_view, authentication_classes, permission_classes
from rest_framework.permissions import AllowAny
from rest_framework.request import Request
from rest_framework.response import Response


@api_view(["GET"])
@authentication_classes([])
@permission_classes([AllowAny])
def health_check(_request: Request) -> Response:
    try:
        with connection.cursor() as cursor:
            cursor.execute("SELECT 1")
            cursor.fetchone()
    except DatabaseError:
        return Response({"status": "error"}, status=status.HTTP_503_SERVICE_UNAVAILABLE)
    return Response({"status": "ok"}, status=status.HTTP_200_OK)


urlpatterns = [
    path("health/", health_check, name="health-check"),
    path("api/", include("apps.users.urls")),
    path("api/", include("apps.warehouse.urls")),
]
