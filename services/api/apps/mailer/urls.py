from django.urls import path

from .views import MailStatusView, MailTestView

urlpatterns = [
    path("", MailStatusView.as_view(), name="mail-status"),
    path("test/", MailTestView.as_view(), name="mail-test"),
]
