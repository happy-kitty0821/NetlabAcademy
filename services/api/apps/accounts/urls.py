from django.urls import path

from .views import (
    AccountLinkPasswordView,
    AccountLinkView,
    MeView,
    PasswordChangeView,
    PasswordResetRequestView,
    RegisterView,
)

urlpatterns = [
    path("register/", RegisterView.as_view(), name="register"),
    path("password-reset/", PasswordResetRequestView.as_view(), name="password-reset"),
    path("account-link/", AccountLinkView.as_view(), name="account-link"),
    path("account-link/password/", AccountLinkPasswordView.as_view(), name="account-link-password"),
    path("me/", MeView.as_view(), name="me"),
    path("password/", PasswordChangeView.as_view(), name="password-change"),
]
