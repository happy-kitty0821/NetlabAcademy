"""
apps.labs.urls
~~~~~~~~~~~~~~
URL routing for the labs / simulation API.
"""

from django.urls import path

from apps.courses.assignment_views import LiveCheckView
from apps.exams.attempt_views import RunningConfigsView
from apps.exams.captures import CaptureSaveView

from .live_views import (
    InternalLabDetailView, InternalLabListView, InternalUsageView, LabUsageHistoryView, LabUsageView,
    LiveSimulationDetailView, LiveSimulationListView,
)
from .views import (
    LabCopyView,
    LabDetailView,
    LabFolderDetailView,
    LabFolderListCreateView,
    LabListCreateView,
    SharedLabListView,
    SimulationDetailView,
    SimulationDeviceStateView,
    SimulationDevicesView,
    SimulationLiveStateView,
    SimulationConfigsView,
    SimulationServerServicesView,
    SimulationBrowseView,
    SimulationCloudView,
    SimulationGenericView,
    SimulationCucmView,
    SimulationPhoneView,
    SimulationListCreateView,
    SimulationPingView,
    SimulationResetView,
    SimulationCaptureExportView,
    SimulationCapturePacketView,
    SimulationTraceView,
    SimulationUpdatesView,
    SimulationStreamView,
    SimulationCLIView,
    SimulationConsoleView,
    SimulationLinkDetailView,
    SimulationLinksView,
    SimulationSyslogView,
)

urlpatterns = [
    # ── Lab persistence ───────────────────────────────────────────────
    path("labs/", LabListCreateView.as_view(), name="lab-list-create"),
    path("labs/shared/", SharedLabListView.as_view(), name="lab-shared-list"),
    path("labs/<uuid:lab_id>/", LabDetailView.as_view(), name="lab-detail"),
    path("labs/<uuid:lab_id>/copy/", LabCopyView.as_view(), name="lab-copy"),
    path("folders/", LabFolderListCreateView.as_view(), name="lab-folder-list-create"),
    path("folders/<uuid:folder_id>/", LabFolderDetailView.as_view(), name="lab-folder-detail"),

    # ── Simulation sessions ───────────────────────────────────────────
    path("simulations/", SimulationListCreateView.as_view(), name="sim-list-create"),
    # Administrators: every running lab, and ending one.
    path("live-simulations/", LiveSimulationListView.as_view(), name="live-sim-list"),
    path("live-simulations/usage/", LabUsageView.as_view(), name="live-sim-usage"),
    path("live-simulations/usage/history/", LabUsageHistoryView.as_view(), name="live-sim-usage-history"),
    path("live-simulations/<str:session_id>/", LiveSimulationDetailView.as_view(), name="live-sim-detail"),
    # The main API calling a lab worker (shared key; see services/lab_workers.py).
    path("internal/labs/", InternalLabListView.as_view(), name="internal-lab-list"),
    path("internal/labs/<str:session_id>/", InternalLabDetailView.as_view(), name="internal-lab-detail"),
    path("internal/usage/", InternalUsageView.as_view(), name="internal-usage"),
    path("simulations/<str:session_id>/", SimulationDetailView.as_view(), name="sim-detail"),
    path("simulations/<str:session_id>/ping/", SimulationPingView.as_view(), name="sim-ping"),
    path("simulations/<str:session_id>/trace/", SimulationTraceView.as_view(), name="sim-trace"),
    path("simulations/<str:session_id>/capture/export/", SimulationCaptureExportView.as_view(),
         name="sim-capture-export"),
    path("simulations/<str:session_id>/capture/save/", CaptureSaveView.as_view(), name="sim-capture-save"),
    path("simulations/<str:session_id>/capture/<int:seq>/", SimulationCapturePacketView.as_view(),
         name="sim-capture-packet"),
    path("simulations/<str:session_id>/reset/", SimulationResetView.as_view(), name="sim-reset"),
    path("simulations/<str:session_id>/live/", SimulationLiveStateView.as_view(), name="sim-live"),
    path("simulations/<str:session_id>/updates/", SimulationUpdatesView.as_view(), name="sim-updates"),
    path("simulations/<str:session_id>/stream/", SimulationStreamView.as_view(), name="sim-stream"),
    path("simulations/<str:session_id>/configs/", SimulationConfigsView.as_view(), name="sim-configs"),
    path("simulations/<str:session_id>/running-configs/", RunningConfigsView.as_view(),
         name="sim-running-configs"),
    path("simulations/<str:session_id>/assignment-checks/", LiveCheckView.as_view(), name="sim-assignment-checks"),
    path("simulations/<str:session_id>/cli/", SimulationCLIView.as_view(), name="sim-cli"),
    path("simulations/<str:session_id>/console/<str:device_id>/", SimulationConsoleView.as_view(), name="sim-console"),
    path("simulations/<str:session_id>/syslog/", SimulationSyslogView.as_view(), name="sim-syslog"),
    path("simulations/<str:session_id>/links/", SimulationLinksView.as_view(), name="sim-links"),
    path("simulations/<str:session_id>/links/<str:link_id>/", SimulationLinkDetailView.as_view(), name="sim-link-detail"),
    path("simulations/<str:session_id>/devices/", SimulationDevicesView.as_view(), name="sim-devices"),
    path(
        "simulations/<str:session_id>/devices/<str:device_id>/",
        SimulationDeviceStateView.as_view(),
        name="sim-device-state",
    ),
    path(
        "simulations/<str:session_id>/devices/<str:device_id>/services/",
        SimulationServerServicesView.as_view(),
        name="sim-server-services",
    ),
    path(
        "simulations/<str:session_id>/devices/<str:device_id>/browse/",
        SimulationBrowseView.as_view(),
        name="sim-browse",
    ),
    path(
        "simulations/<str:session_id>/devices/<str:device_id>/cucm/",
        SimulationCucmView.as_view(),
        name="sim-cucm",
    ),
    path(
        "simulations/<str:session_id>/devices/<str:device_id>/cloud/",
        SimulationCloudView.as_view(),
        name="sim-cloud",
    ),
    path(
        "simulations/<str:session_id>/devices/<str:device_id>/generic/",
        SimulationGenericView.as_view(),
        name="sim-generic",
    ),
    path(
        "simulations/<str:session_id>/devices/<str:device_id>/phone/",
        SimulationPhoneView.as_view(),
        name="sim-phone",
    ),
]
