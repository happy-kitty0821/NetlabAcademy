"""
apps.exams.urls
~~~~~~~~~~~~~~~
The question bank, exams and attempts, mounted at /api/v1/exams/.
"""

from django.urls import path

from . import attempt_views as attempts
from . import captures, downloads
from . import exam_views as exams
from . import grade_views as grades
from . import question_views as questions
from . import review_views as reviews

urlpatterns = [
    # ── Question bank
    path("blueprints/", questions.BlueprintView.as_view(), name="exam-blueprints"),
    path("questions/", questions.QuestionListCreateView.as_view(), name="question-list"),
    path("questions/topics/", questions.QuestionTopicsView.as_view(), name="question-topics"),
    path("questions/counts/", questions.QuestionCountsView.as_view(), name="question-counts"),
    path("questions/bulk/", questions.QuestionBulkView.as_view(), name="question-bulk"),
    path("questions/import/", questions.QuestionImportView.as_view(), name="question-import"),
    path("questions/lab-devices/<uuid:lab_id>/", questions.QuestionLabDevicesView.as_view(),
         name="question-lab-devices"),
    path("questions/clean-checks/", questions.QuestionCleanChecksView.as_view(),
         name="question-clean-checks"),
    path("questions/suggest-checks/", questions.QuestionSuggestChecksView.as_view(),
         name="question-suggest-checks"),
    path("questions/download/", downloads.BankDownloadView.as_view(), name="question-download"),
    path("questions/reviewers/", reviews.ReviewersView.as_view(), name="question-reviewers"),
    path("questions/<uuid:question_id>/review/", reviews.QuestionReviewView.as_view(),
         name="question-review"),
    path("questions/<uuid:question_id>/", questions.QuestionDetailView.as_view(),
         name="question-detail"),
    path("questions/<uuid:question_id>/duplicate/", questions.QuestionDuplicateView.as_view(),
         name="question-duplicate"),
    path("captures/", captures.CaptureListView.as_view(), name="capture-list"),
    path("captures/<uuid:capture_id>/", captures.CaptureDetailView.as_view(), name="capture-detail"),
    # ── Taking an exam
    path("attempts/<uuid:attempt_id>/", attempts.AttemptView.as_view(), name="attempt-detail"),
    path("attempts/<uuid:attempt_id>/items/<int:position>/", attempts.AttemptItemView.as_view(),
         name="attempt-item"),
    path("attempts/<uuid:attempt_id>/items/<int:position>/check/",
         attempts.AttemptCheckView.as_view(), name="attempt-check"),
    path("attempts/<uuid:attempt_id>/items/<int:position>/lab/",
         attempts.AttemptLabView.as_view(), name="attempt-lab"),
    path("attempts/<uuid:attempt_id>/items/<int:position>/capture/",
         captures.AttemptCaptureView.as_view(), name="attempt-capture"),
    path("attempts/<uuid:attempt_id>/items/<int:position>/points/",
         grades.AttemptPointsView.as_view(), name="attempt-points"),
    path("attempts/<uuid:attempt_id>/next/", attempts.AttemptNextView.as_view(), name="attempt-next"),
    path("attempts/<uuid:attempt_id>/submit/", attempts.AttemptSubmitView.as_view(),
         name="attempt-submit"),
    path("attempts/<uuid:attempt_id>/left/", attempts.AttemptLeftView.as_view(), name="attempt-left"),
    # ── Exams
    path("courses/<uuid:course_id>/", exams.ExamListCreateView.as_view(), name="exam-list"),
    path("<uuid:exam_id>/", exams.ExamDetailView.as_view(), name="exam-detail"),
    path("<uuid:exam_id>/start/", attempts.ExamStartView.as_view(), name="exam-start"),
    path("<uuid:exam_id>/questions/", exams.ExamQuestionsView.as_view(), name="exam-questions"),
    path("<uuid:exam_id>/questions/<int:item_id>/exclude/", exams.ExamQuestionExcludeView.as_view(),
         name="exam-question-exclude"),
    path("<uuid:exam_id>/questions/download/", downloads.ExamDownloadView.as_view(),
         name="exam-questions-download"),
    path("<uuid:exam_id>/duplicate/", exams.ExamDuplicateView.as_view(), name="exam-duplicate"),
    path("<uuid:exam_id>/results/", exams.ExamResultsView.as_view(), name="exam-results"),
    path("<uuid:exam_id>/allowances/<uuid:student_id>/", exams.ExamAllowanceView.as_view(),
         name="exam-allowance"),
]
