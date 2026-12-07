from django.urls import path

from .views import MailSendView, MailServerView, MailStatusView, MailTestView

urlpatterns = [
    path("", MailStatusView.as_view(), name="mail-status"),
    path("test/", MailTestView.as_view(), name="mail-test"),
    path("server/", MailServerView.as_view(), name="mail-server"),
    path("send/", MailSendView.as_view(), name="mail-send"),
]
