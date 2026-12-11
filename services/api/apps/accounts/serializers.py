"""
apps.accounts.serializers
~~~~~~~~~~~~~~~~~~~~~~~~~
DRF serializers for user registration, login response and profile.

The correct answer (e.g. password, hidden fields) is never returned
in any response serializer.
"""

from zoneinfo import available_timezones

from django.contrib.auth.password_validation import validate_password
from django.core.exceptions import ValidationError as DjangoValidationError
from django.db import transaction
from rest_framework import serializers
from rest_framework_simplejwt.serializers import (
    TokenObtainPairSerializer,
    TokenRefreshSerializer,
)
from rest_framework_simplejwt.settings import api_settings
from rest_framework_simplejwt.tokens import RefreshToken
from rest_framework_simplejwt.utils import get_md5_hash_password

from .models import AccountStatus, Role, User, UserProfile


class UserRegistrationSerializer(serializers.ModelSerializer):
    """Accepts the minimum fields needed to create a student account."""

    password = serializers.CharField(write_only=True, validators=[validate_password])
    password_confirm = serializers.CharField(write_only=True)

    class Meta:
        model = User
        fields = ["email", "first_name", "last_name", "password", "password_confirm"]

    def validate(self, attrs):
        if attrs["password"] != attrs.pop("password_confirm"):
            raise serializers.ValidationError(
                {"password_confirm": "Passwords do not match."}
            )
        return attrs

    def create(self, validated_data):
        return User.objects.create_user(**validated_data)


class WorkspacePrefsSerializer(serializers.Serializer):
    """
    The lab canvas options a user picks on the settings page: the
    background grid (lines, dots or none), its spacing in canvas pixels,
    and whether devices snap to it when placed or moved.
    """

    GRID_STYLES = ("lines", "dots", "none")
    GRID_SIZES = (10, 20, 25, 40, 50)
    DEFAULTS = {"grid": "lines", "grid_size": 20, "snap": True}

    grid = serializers.ChoiceField(choices=GRID_STYLES, required=False)
    grid_size = serializers.ChoiceField(choices=GRID_SIZES, required=False)
    snap = serializers.BooleanField(required=False)

    def to_internal_value(self, data):
        if isinstance(data, dict):
            unknown = set(data) - set(self.fields)
            if unknown:
                raise serializers.ValidationError(f"Unknown option: {', '.join(sorted(unknown))}.")
        return super().to_internal_value(data)

    @classmethod
    def effective(cls, stored) -> dict:
        """The stored options over the defaults (anything stale is dropped)."""
        out = dict(cls.DEFAULTS)
        if isinstance(stored, dict):
            for key, value in stored.items():
                if key in out and cls(data={key: value}).is_valid():
                    out[key] = value
        return out


class UserProfileSerializer(serializers.ModelSerializer):
    workspace = serializers.SerializerMethodField()

    class Meta:
        model = UserProfile
        fields = ["timezone", "bio", "avatar", "workspace"]

    def get_workspace(self, profile) -> dict:
        return WorkspacePrefsSerializer.effective(profile.workspace)


class UserSerializer(serializers.ModelSerializer):
    """Safe read-only representation of a user (no password, no sensitive fields)."""

    full_name = serializers.CharField(read_only=True)
    profile = UserProfileSerializer(read_only=True)

    class Meta:
        model = User
        fields = [
            "id", "email", "first_name", "last_name", "full_name",
            "role", "status", "date_joined", "profile",
        ]
        read_only_fields = ["id", "role", "status", "date_joined"]


class UserUpdateSerializer(serializers.ModelSerializer):
    """
    Allows a user to update their own non-sensitive fields: their names, and
    their profile's time zone and bio (sent flat, next to the names, so field
    errors come back flat too), and their lab workspace options (merged into
    the ones they have: send only what changes).
    """

    timezone = serializers.CharField(required=False, max_length=64)
    bio = serializers.CharField(required=False, allow_blank=True, max_length=500)
    workspace = WorkspacePrefsSerializer(required=False)

    PROFILE_FIELDS = ("timezone", "bio")

    class Meta:
        model = User
        fields = ["first_name", "last_name", "timezone", "bio", "workspace"]
        extra_kwargs = {
            "first_name": {"allow_blank": False},
            "last_name": {"allow_blank": False},
        }

    def validate_timezone(self, value: str) -> str:
        if value not in available_timezones():
            raise serializers.ValidationError("Unknown time zone.")
        return value

    def update(self, instance, validated_data):
        profile_changes = {
            field: validated_data.pop(field)
            for field in self.PROFILE_FIELDS
            if field in validated_data
        }
        workspace = validated_data.pop("workspace", None)
        with transaction.atomic():
            instance = super().update(instance, validated_data)
            if profile_changes or workspace:
                profile, _ = UserProfile.objects.get_or_create(user=instance)
                for field, value in profile_changes.items():
                    setattr(profile, field, value)
                if workspace:
                    profile.workspace = {
                        **WorkspacePrefsSerializer.effective(profile.workspace), **workspace}
                profile.save()
        return instance


class PasswordChangeSerializer(serializers.Serializer):
    """
    The signed-in user changes their own password.  The current password is
    required; the new one must pass the password validators and differ from
    the current one.  Changing it revokes every token issued before (see
    SIMPLE_JWT["CHECK_REVOKE_TOKEN"]).
    """

    current_password = serializers.CharField(write_only=True, trim_whitespace=False)
    new_password = serializers.CharField(write_only=True, trim_whitespace=False)

    def validate_current_password(self, value: str) -> str:
        if not self.context["request"].user.check_password(value):
            raise serializers.ValidationError("Your current password is incorrect.")
        return value

    def validate(self, attrs):
        user = self.context["request"].user
        if attrs["new_password"] == attrs["current_password"]:
            raise serializers.ValidationError(
                {"new_password": "Choose a password different from your current one."}
            )
        try:
            validate_password(attrs["new_password"], user)
        except DjangoValidationError as exc:
            raise serializers.ValidationError({"new_password": list(exc.messages)})
        return attrs

    def save(self, **kwargs):
        user = self.context["request"].user
        user.set_password(self.validated_data["new_password"])
        user.save(update_fields=["password"])
        return user


# ---------------------------------------------------------------------------
# JWT
# ---------------------------------------------------------------------------

class NetlabTokenObtainPairSerializer(TokenObtainPairSerializer):
    """
    Login: issues access/refresh tokens for an ACTIVE account.

    The tokens carry ``email``, ``role`` and ``status`` claims so the
    frontend can shape its UI without an extra request.  The claims are
    informational only: the API always authorizes from the database user.
    """

    @classmethod
    def get_token(cls, user):
        token = super().get_token(user)
        token["email"] = user.email
        token["role"] = user.role
        token["status"] = user.status
        return token


class NetlabTokenRefreshSerializer(TokenRefreshSerializer):
    """
    Refuses to refresh tokens for accounts that are no longer active, and
    tokens issued before the account's password last changed.
    """

    def validate(self, attrs):
        refresh = RefreshToken(attrs["refresh"])
        user_id = refresh.payload.get("user_id")
        user = User.objects.filter(pk=user_id).first()
        if user is None or not user.is_active:
            raise serializers.ValidationError(
                {"refresh": "This account is not active."}, code="account_inactive"
            )
        if api_settings.CHECK_REVOKE_TOKEN and refresh.payload.get(
            api_settings.REVOKE_TOKEN_CLAIM
        ) != get_md5_hash_password(user.password):
            raise serializers.ValidationError(
                {"refresh": "The password has been changed. Sign in again."},
                code="password_changed",
            )
        return super().validate(attrs)


# ---------------------------------------------------------------------------
# Administrator user management
# ---------------------------------------------------------------------------

class AdminUserSerializer(serializers.ModelSerializer):
    """
    A user as seen and edited by a platform administrator.

    Editable: names, role and status.  Guard rails (checked in ``update``):
    an administrator cannot demote or deactivate themselves, and the last
    active administrator cannot be demoted or deactivated.
    """

    full_name = serializers.CharField(read_only=True)
    courses = serializers.SerializerMethodField()

    class Meta:
        model = User
        fields = [
            "id", "email", "first_name", "last_name", "full_name",
            "role", "status", "date_joined", "last_login", "courses",
        ]
        read_only_fields = ["id", "email", "date_joined", "last_login"]

    def get_courses(self, obj) -> list[dict]:
        """The courses a student is enrolled in (empty for everyone else)."""
        if obj.role != Role.STUDENT:
            return []
        return [
            {"id": str(e.course_id), "name": e.course.name, "code": e.course.code}
            for e in obj.enrollments.all()
        ]

    def update(self, instance, validated_data):
        acting = self.context["request"].user
        new_role = validated_data.get("role", instance.role)
        new_status = validated_data.get("status", instance.status)
        loses_admin = (
            instance.role == Role.ADMIN
            and instance.status == AccountStatus.ACTIVE
            and (new_role != Role.ADMIN or new_status != AccountStatus.ACTIVE)
        )
        if loses_admin and instance.pk == acting.pk:
            raise serializers.ValidationError(
                {"role": "You cannot remove your own administrator access."}
            )
        with transaction.atomic():
            if loses_admin:
                others = (
                    User.objects.select_for_update()
                    .filter(role=Role.ADMIN, status=AccountStatus.ACTIVE)
                    .exclude(pk=instance.pk)
                )
                if not others.exists():
                    raise serializers.ValidationError(
                        {"role": "At least one active administrator is required."}
                    )
            return super().update(instance, validated_data)


class BulkStatusSerializer(serializers.Serializer):
    """Activate or deactivate many accounts at once."""

    user_ids = serializers.ListField(
        child=serializers.UUIDField(), min_length=1, max_length=500)
    status = serializers.ChoiceField(choices=[AccountStatus.ACTIVE, AccountStatus.SUSPENDED])


class AdminUserCreateSerializer(serializers.ModelSerializer):
    """
    An administrator creates an account with any role (e.g. instructors):
    either with a password they share themselves, or with ``invite: true``
    (no password), which creates it as "invited" and emails the user a
    link to set their own password (apps.accounts.tokens).
    """

    password = serializers.CharField(write_only=True, required=False, allow_blank=True,
                                     trim_whitespace=False)
    invite = serializers.BooleanField(write_only=True, required=False, default=False)

    class Meta:
        model = User
        fields = ["id", "email", "first_name", "last_name", "role", "status", "password", "invite"]
        read_only_fields = ["id"]

    def validate(self, attrs):
        password = attrs.get("password") or ""
        if attrs.get("invite"):
            if password:
                raise serializers.ValidationError(
                    {"password": "Leave the password empty: the user sets it from the invitation."})
            attrs["status"] = AccountStatus.INVITED
        else:
            if not password:
                raise serializers.ValidationError(
                    {"password": "Enter a password, or send an invitation instead."})
            try:
                validate_password(password)
            except DjangoValidationError as exc:
                raise serializers.ValidationError({"password": list(exc.messages)})
        return attrs

    def create(self, validated_data):
        validated_data.pop("invite", None)
        password = validated_data.pop("password", "") or None
        user = User.objects.create_user(password=password, **validated_data)
        UserProfile.objects.get_or_create(user=user)
        return user


class EmailSerializer(serializers.Serializer):
    email = serializers.EmailField()


class AccountLinkSerializer(serializers.Serializer):
    token = serializers.CharField(max_length=200, trim_whitespace=True)


class AccountLinkPasswordSerializer(AccountLinkSerializer):
    password = serializers.CharField(write_only=True, trim_whitespace=False)


class UserImportSerializer(serializers.Serializer):
    """CSV import of many accounts (see apps.accounts.importer)."""

    file = serializers.FileField()
    commit = serializers.BooleanField(required=False, default=False)
    send_invites = serializers.BooleanField(required=False, default=True)
    default_role = serializers.ChoiceField(choices=Role.choices, required=False, default=Role.STUDENT)
    course_id = serializers.UUIDField(required=False, allow_null=True)
