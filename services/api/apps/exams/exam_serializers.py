"""
apps.exams.exam_serializers
~~~~~~~~~~~~~~~~~~~~~~~~~~~
Exams as managers and students see them, and the checks on their settings.
"""

from __future__ import annotations

from django.utils import timezone
from rest_framework import serializers

from . import engine
from .blueprints import domain_weights
from .models import AttemptStatus, Exam, ExamAllowance, ExamStatus, Feedback
from .question_serializers import version_data

# Changing these would make attempts already taken unfair to compare.
FIXED_AFTER_START = ("draw_count", "partial_credit", "blueprint", "one_way")


def attempt_summary(exam: Exam, attempt) -> dict:
    """One line about an attempt, without its questions."""
    return {
        "id": str(attempt.pk),
        "number": attempt.number,
        "status": attempt.status,
        "started_at": attempt.started_at,
        "deadline": attempt.deadline,
        "submitted_at": attempt.submitted_at,
        "timed_out": attempt.timed_out,
        # Handed in by the exam's locks, at their last warning.
        "locked_out": attempt.locked_out,
        "warnings": attempt.warnings,
        # A lab's checks haven't run yet, so the score isn't known.
        "grading": engine.being_graded(attempt),
        "earned": attempt.earned,
        "possible": attempt.possible,
        "percent": attempt.percent,
        "passed": passed(exam, attempt),
    }


def passed(exam: Exam, attempt) -> bool | None:
    if exam.pass_percent is None or attempt is None or attempt.percent is None:
        return None
    return attempt.percent >= exam.pass_percent


def exam_question_data(eq) -> dict:
    """A question of an exam, answers included (managers only)."""
    q = eq.question
    return {
        "id": eq.pk,
        "question_id": str(q.pk),
        "position": eq.position,
        "points": eq.points,
        "excluded": eq.excluded,
        "track": q.track,
        "domain": q.domain,
        "topic": q.topic,
        "difficulty": q.difficulty,
        # The bank has a newer version than the one this exam asks.
        "outdated": q.current_id != eq.version_id,
        **version_data(eq.version),
    }


def question_tags(exam: Exam) -> list[tuple[str, str]]:
    return list(exam.exam_questions.filter(excluded=False).values_list("question__track", "question__domain"))


class ExamSerializer(serializers.ModelSerializer):
    """
    context: ``manager`` (bool).  Managers also get ``counts`` (per exam pk in
    the context); students get ``mine``: their own limits, attempts and result.
    """

    course_id = serializers.UUIDField(read_only=True)
    course_name = serializers.CharField(source="course.name", read_only=True)

    class Meta:
        model = Exam
        fields = [
            "id", "course_id", "course_name", "title", "instructions", "status", "published_at",
            "opens_at", "closes_at", "time_limit", "max_attempts", "score_policy",
            "draw_count", "blueprint", "one_way", "shuffle_questions", "shuffle_options", "partial_credit", "feedback",
            "graded", "points", "pass_percent", "lock_copy", "lock_tabs", "lock_limit",
            "created_at", "updated_at",
        ]
        read_only_fields = ["id", "published_at", "created_at", "updated_at"]

    def validate_blueprint(self, blueprint):
        if blueprint and not domain_weights(blueprint):
            raise serializers.ValidationError("Choose a certification whose domain weights are known.")
        return blueprint

    def validate(self, data):
        exam = self.instance
        get = lambda name: data.get(name, getattr(exam, name) if exam  # noqa: E731
                                    else Exam._meta.get_field(name).get_default())
        if get("opens_at") and get("closes_at") and get("opens_at") >= get("closes_at"):
            raise serializers.ValidationError({"closes_at": ["The exam must close after it opens."]})
        if get("feedback") == Feedback.CLOSE and not get("closes_at"):
            raise serializers.ValidationError(
                {"closes_at": ["Set when the exam closes, or show answers at another time."]})
        if not get("lock_copy") and not get("lock_tabs"):
            data["lock_limit"] = None       # nothing to count
        if exam is not None and exam.attempts.exists():
            changed = [f for f in FIXED_AFTER_START if f in data and data[f] != getattr(exam, f)]
            if changed:
                raise serializers.ValidationError({changed[0]: [
                    "Students have started this exam, so this can't change."]})
            if get("status") == ExamStatus.DRAFT:
                raise serializers.ValidationError({"status": [
                    "Students have started this exam, so it can't go back to draft."]})
        if get("status") == ExamStatus.PUBLISHED:
            count = exam.exam_questions.count() if exam else 0
            if not count:
                raise serializers.ValidationError(
                    {"status": ["Add at least one question before publishing the exam."]})
            if get("draw_count") and get("draw_count") > count:
                raise serializers.ValidationError({"draw_count": [
                    f"The exam has {count} question{'' if count == 1 else 's'}, "
                    f"so it can't draw {get('draw_count')}."]})
            if get("blueprint"):
                problem = engine.draw_problem(get("blueprint"), get("draw_count"), question_tags(exam))
                if problem:
                    raise serializers.ValidationError({"draw_count": [problem]})
            if exam.published_at is None:
                data["published_at"] = timezone.now()
        return data

    def to_representation(self, exam):
        data = super().to_representation(exam)
        manager = self.context["manager"]
        total = self.context["question_counts"].get(exam.pk, 0)
        data["can_manage"] = manager
        data["question_count"] = min(exam.draw_count or total, total)
        data["bank_count"] = total if manager else None
        data["counts"] = self.context["counts"].get(exam.pk) if manager else None
        data["mine"] = None if manager else self._mine(exam)
        return data

    def _mine(self, exam) -> dict:
        now = timezone.now()
        rules = engine.rules_for(exam, self.context["allowances"].get(exam.pk))
        attempts = self.context["attempts"].get(exam.pk, [])
        open_attempt = next((a for a in attempts if a.status == AttemptStatus.IN_PROGRESS), None)
        counting = engine.counting_attempt(exam, attempts)
        left = None if rules.max_attempts is None else max(0, rules.max_attempts - len(attempts))
        state = engine.exam_state(exam, rules, now)
        return {
            "state": state,
            "closes_at": rules.closes_at,
            "time_limit": rules.minutes,
            "max_attempts": rules.max_attempts,
            "attempts_left": left,
            "can_start": state == "open" and open_attempt is None and left != 0,
            "open_attempt_id": str(open_attempt.pk) if open_attempt else None,
            "attempts": [attempt_summary(exam, a) for a in attempts],
            "counting_id": str(counting.pk) if counting else None,
            "percent": counting.percent if counting else None,
            "grade": engine.grade(exam, counting),
            "passed": passed(exam, counting),
        }


class ExamQuestionInput(serializers.Serializer):
    question_id = serializers.UUIDField()
    points = serializers.IntegerField(min_value=1, max_value=100, default=1)
    # Ask the bank's newest version instead of the one the exam has.
    latest = serializers.BooleanField(default=False)


class ExamQuestionsInput(serializers.Serializer):
    questions = ExamQuestionInput(many=True, max_length=300)

    def validate_questions(self, rows):
        ids = [r["question_id"] for r in rows]
        if len(set(ids)) != len(ids):
            raise serializers.ValidationError("A question is in the list twice.")
        return rows


class AllowanceSerializer(serializers.ModelSerializer):
    class Meta:
        model = ExamAllowance
        fields = ["extra_minutes", "extra_attempts", "closes_at"]
        extra_kwargs = {
            "extra_minutes": {"max_value": 600},
            "extra_attempts": {"max_value": 100},
        }

    def validate(self, data):
        if not any(data.get(f) for f in self.Meta.fields):
            raise serializers.ValidationError("Give extra time, extra attempts or a later closing time.")
        return data
