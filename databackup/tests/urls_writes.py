"""The ERP's addresses plus two pages that save something merely by being opened."""
from django.http import HttpResponse
from django.urls import include, path
from rest_framework.permissions import AllowAny
from rest_framework.response import Response
from rest_framework.views import APIView

from api.exceptions import api_exception_handler
from broiler.models import Region


def saves_when_opened(request):
    Region.objects.create(description="Saved by looking")
    return HttpResponse("saved")


class PhoneSavesWhenOpened(APIView):
    authentication_classes = []
    permission_classes = [AllowAny]

    def get_exception_handler(self):
        return api_exception_handler

    def get(self, request):
        Region.objects.create(description="Saved by looking")
        return Response({"saved": True})


urlpatterns = [
    path("test/saves-when-opened/", saves_when_opened),
    path("api/v1/test-saves-when-opened/", PhoneSavesWhenOpened.as_view()),
    path("", include("Hitech_BIMS.urls")),
]
