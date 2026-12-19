"""
apps.exams.downloads
~~~~~~~~~~~~~~~~~~~~
Questions as a file to print or keep: PDF or Excel, for instructors.

    POST  questions/download/          questions of the bank: ``ids``, or every one
                                       that matches the list's filters (the query)
    POST  <exam>/questions/download/   the questions of an exam, in its order

    {"format": "pdf" | "xlsx", "answers": true | false, "ids": [...]}

With ``answers`` each question has its right answer, explanation and checks;
without, it is a paper to hand out, and whatever would give the answer away
(the order of items to put in order, for example) is mixed up.

The Excel file has one row per question with the column names the CSV import
reads, so the types a CSV row can hold can be changed in Excel, saved as CSV
and imported again.

A lab is only named: its configurations aren't in the file.  The PDF uses the
fonts every reader has, which know Western European characters only; what they
can't show is replaced and the first page says so.
"""

from __future__ import annotations

import io
import random
import re
import unicodedata
from dataclasses import dataclass, field
from xml.sax.saxutils import escape

from django.http import HttpResponse
from django.utils import timezone
from rest_framework import serializers
from rest_framework.exceptions import ValidationError
from rest_framework.permissions import IsAuthenticated
from rest_framework.views import APIView

from apps.accounts.permissions import IsInstructorOrAdmin
from apps.courses.checks import describe

from . import kinds
from .blueprints import BLUEPRINTS, domain_name
from .exam_views import managed_exam
from .models import QuestionKind
from .question_views import filtered, visible_questions

MAX_QUESTIONS = 500
#: Packets of a capture printed in the PDF.
MAX_PACKETS = 60
LETTERS = "ABCDEFGHIJ"
TRACKS = {b["id"]: b["name"] for b in BLUEPRINTS}
TYPES = {"pdf": "application/pdf",
         "xlsx": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"}


# ── What both files say about a question ──────────────────────────────────────

@dataclass
class Row:
    number: int
    question: object
    version: object
    points: int | None
    excluded: bool
    prompt: str
    explanation: str
    # What the student chooses from, places, fills in or judges.
    options: list[str] = field(default_factory=list)
    targets: list[str] = field(default_factory=list)
    # The letters of the right options, or the whole answer in words.
    right: list[str] = field(default_factory=list)
    # As the CSV import writes them.
    cells: list[str] = field(default_factory=list)
    correct: str = ""


def _mixed(texts: list[str], seed) -> list[str]:
    """The texts in another order, the same one every time."""
    out = list(texts)
    rng = random.Random(str(seed))
    while len(set(texts)) > 1 and out == texts:
        rng.shuffle(out)
    return out


def row_of(number: int, question, version, answers: bool, points=None, excluded=False) -> Row:
    kind = version.kind
    texts = [o["text"] for o in version.options]
    row = Row(number, question, version, points, excluded, version.prompt, version.explanation,
              options=texts, cells=texts)
    if kind == QuestionKind.LAB:
        names = {d["id"]: d["hostname"] for d in version.config["devices"]}
        row.right = [f"{c.get('label') or describe(c, names)} ({c['points']} point{'' if c['points'] == 1 else 's'})"
                     for c in version.config["checks"]]
        row.correct = "\n".join(row.right)
    elif kind not in kinds.PAIR_KINDS:
        row.right = [LETTERS[n] for n, o in enumerate(version.options) if o["id"] in version.answer]
        row.correct = " ".join(row.right)
        if kind == QuestionKind.TRUE_FALSE:
            row.correct, row.cells = next(o["text"] for o in version.options if o["id"] in version.answer), []
    elif kind == QuestionKind.MATCH:
        row.targets = [t["text"] for t in version.config["targets"]]
        place = {t["id"]: t["text"] for t in version.config["targets"]}
        goes = dict(a.split(">", 1) for a in version.answer)
        pairs = [(o["text"], place.get(goes.get(o["id"]))) for o in version.options]
        row.right = [f"{item} → {target}" if target else f"{item}: belongs nowhere" for item, target in pairs]
        if answers:
            row.cells = [f"{item} => {target}" if target else item for item, target in pairs]
        else:
            row.options = row.cells = _mixed(texts, version.pk)
    elif kind == QuestionKind.ORDER:
        row.right = [f"{n}. {t}" for n, t in enumerate(texts, start=1)]
        if not answers:
            row.options = row.cells = _mixed(texts, version.pk)
    elif kind == QuestionKind.AI_ANSWER:
        verdict = dict(a.split(">", 1) for a in version.answer)
        words = {v["id"]: v["text"] for v in kinds.VERDICTS}
        notes = version.config["notes"]
        row.right = [f"{LETTERS[n]}: {words[verdict[o['id']]]}" + (f". {notes[o['id']]}" if notes.get(o["id"]) else "")
                     for n, o in enumerate(version.options)]
        row.correct = "\n".join(row.right)
    elif kind == QuestionKind.BLANK:
        row.right = [f"{o['text'] or 'Answer'}: {' or '.join(a['accept'])}"
                     + (f" (give or take {a['tolerance']})" if a["tolerance"] else "")
                     for o, a in zip(version.options, version.answer)]
        row.options = [o["text"] or "Answer" for o in version.options]
        one = len(version.answer) == 1
        row.correct = " || ".join(version.answer[0]["accept"]) if one else "\n".join(row.right)
        row.cells = [] if one else row.options
    else:       # a subnetting problem: other numbers for every student, so one example
        params = kinds.make_params(version, random.Random(version.pk))
        row.prompt, row.explanation = (kinds.fill_in(t, params) for t in (version.prompt, version.explanation))
        right = dict(a.split(">", 1) for a in kinds.right_answer(version, params))
        row.right = [f"{o['text']}: {right[o['id']]}" for o in version.options]
        row.correct = "\n".join(row.right)
    return row


# ── Excel ─────────────────────────────────────────────────────────────────────

# What a worksheet can't hold (openpyxl refuses it).
_CONTROL = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f]")


def to_xlsx(title: str, rows: list[Row], answers: bool) -> bytes:
    from openpyxl import Workbook
    from openpyxl.styles import Alignment, Font, PatternFill
    from openpyxl.utils import get_column_letter

    n_options = max([2, *(len(r.cells) for r in rows)])
    scored = any(r.points is not None for r in rows)
    columns: list[tuple[str, int]] = [("No.", 6), ("Question", 60), ("Type", 18)]
    columns += [(f"Option {LETTERS[n]}", 28) for n in range(n_options)]
    if not answers:
        columns.append(("Places", 28))      # what items are dragged to
    else:
        columns += [("Correct", 24), ("Explanation", 50)]
    columns += [("Exhibit", 40), ("Topic", 18), ("Difficulty", 11), ("Certification", 18), ("Domain", 26)]
    columns += [("Points", 8)] if scored else []
    columns += [("Status", 12), ("Author", 22)]

    book = Workbook()
    sheet = book.active
    sheet.title = "Questions"
    book.properties.title = title
    sheet.append([name for name, _ in columns])
    for cell in sheet[1]:
        cell.font = Font(bold=True)
        cell.fill = PatternFill("solid", fgColor="E7EDF5")
        cell.alignment = Alignment(vertical="center")
    for at, r in enumerate(rows, start=2):
        q, v = r.question, r.version
        author = q.author
        values = [r.number, r.prompt, v.get_kind_display()]
        values += [*r.cells, *[""] * (n_options - len(r.cells))]
        values += [r.correct, r.explanation] if answers else ["\n".join(r.targets)]
        values += [v.exhibit, q.topic, q.difficulty, TRACKS.get(q.track, q.track), domain_name(q.track, q.domain)]
        values += [0 if r.excluded else r.points] if scored else []
        values += [q.get_status_display(), (author.full_name or author.email) if author else ""]
        for col, value in enumerate(values, start=1):
            if isinstance(value, str):
                value = _CONTROL.sub("", value)
            cell = sheet.cell(at, col, value)
            if isinstance(value, str) and value:
                # Text stays text: "=1+1" in a question must not become a formula.
                cell.data_type = "s"
            cell.alignment = Alignment(vertical="top", wrap_text=True)
    for n, (_, width) in enumerate(columns, start=1):
        sheet.column_dimensions[get_column_letter(n)].width = width
    sheet.freeze_panes = "C2"
    sheet.auto_filter.ref = f"A1:{get_column_letter(len(columns))}{len(rows) + 1}"
    sheet.page_setup.orientation = "landscape"
    sheet.page_setup.fitToWidth, sheet.page_setup.fitToHeight = 1, 0
    sheet.sheet_properties.pageSetUpPr.fitToPage = True
    out = io.BytesIO()
    book.save(out)
    return out.getvalue()


# ── PDF ───────────────────────────────────────────────────────────────────────

_INSTEAD = str.maketrans({
    "→": "->", "←": "<-", "↔": "<->", "⇒": "=>", "≥": ">=", "≤": "<=", "≠": "!=", "≈": "~", "−": "-", "‑": "-",
    "✓": "v", "✔": "v", "✗": "x", "✘": "x", "\u00a0": " ", "\u202f": " ", "\u200b": "", "\ufeff": "",
    "─": "-", "│": "|", "┌": "+", "┐": "+", "└": "+", "┘": "+", "├": "+", "┤": "+", "┬": "+", "┴": "+", "┼": "+",
})


class _Pdf:
    """Builds the document; ``lost`` says whether a character couldn't be shown."""

    def __init__(self, title: str, answers: bool, paper: bool):
        from reportlab.lib import colors
        from reportlab.lib.styles import ParagraphStyle
        self.title, self.answers, self.paper = title, answers, paper
        self.lost = False
        self.ink, self.soft = colors.HexColor("#1b2430"), colors.HexColor("#5b6675")
        self.line, self.fill = colors.HexColor("#c9d1db"), colors.HexColor("#f3f5f8")
        base = ParagraphStyle("body", fontName="Helvetica", fontSize=10, leading=14, textColor=self.ink)
        make = lambda name, **kw: ParagraphStyle(name, parent=base, **kw)  # noqa: E731
        self.body = make("text", spaceAfter=4)
        self.h1 = make("h1", fontName="Helvetica-Bold", fontSize=16, leading=20, spaceAfter=2)
        self.head = make("head", fontName="Helvetica-Bold", spaceBefore=12, spaceAfter=3)
        self.small = make("small", fontSize=8, leading=11, textColor=self.soft, spaceAfter=4)
        self.option = make("option", leftIndent=18, firstLineIndent=-14, spaceAfter=2)
        self.bullet = make("bullet", leftIndent=14, firstLineIndent=-10, spaceAfter=2)
        self.answer = make("answer", leftIndent=6, spaceBefore=9, spaceAfter=9, backColor=self.fill, borderPadding=4)
        self.code = make("code", fontName="Courier", fontSize=8, leading=10, backColor=self.fill, borderPadding=5,
                         leftIndent=6, rightIndent=6, spaceBefore=6, spaceAfter=8)
        self.cell = make("cell", fontSize=7, leading=9)

    # ── Text ──────────────────────────────────────────────────────────────────

    def plain(self, text: str) -> str:
        """The text with only the characters the standard fonts have."""
        out = []
        for ch in text.translate(_INSTEAD):
            if ch in "\n\t" or (ch >= " " and ch != "\x7f" and _western(ch)):
                out.append(ch)
                continue
            simple = "".join(c for c in unicodedata.normalize("NFKD", ch) if _western(c) and c >= " ")
            self.lost = self.lost or (not simple and not unicodedata.category(ch).startswith("C"))
            out.append(simple or ("" if unicodedata.category(ch).startswith("C") else "?"))
        return "".join(out)

    def inline(self, text: str) -> str:
        """Markdown inside a line: code, bold, italic and links' texts."""
        parts = re.split(r"(`[^`]+`)", self.plain(text))
        for n, part in enumerate(parts):
            if n % 2:
                parts[n] = f'<font face="Courier">{escape(part[1:-1])}</font>'
                continue
            part = escape(re.sub(r"!?\[([^\]]*)\]\([^)]*\)", r"\1", part))
            part = re.sub(r"\*\*(\S(?:.*?\S)?)\*\*", r"<b>\1</b>", part)
            parts[n] = re.sub(r"(?<![\w*])\*(\S(?:[^*]*?\S)?)\*(?![\w*])", r"<i>\1</i>", part)
        return "".join(parts)

    def para(self, text: str, style, before: str = ""):
        """One paragraph; ``before`` is markup put in front of it."""
        from reportlab.platypus import Paragraph
        try:
            return Paragraph(before + self.inline(text), style)
        except ValueError:      # "**a *b** c*": markup that doesn't nest
            return Paragraph(before + escape(self.plain(text)), style)

    def mono(self, text: str) -> list:
        """Command output: kept as it is, long lines folded."""
        from reportlab.platypus import Preformatted
        lines = []
        for line in self.plain(text).expandtabs(8).rstrip().split("\n"):
            lines += [line[n:n + 98] for n in range(0, max(1, len(line)), 98)]
        # In pieces, so a long one can go on over the page.
        return [Preformatted("\n".join(lines[n:n + 50]), self.code) for n in range(0, len(lines), 50)]

    def markdown(self, text: str) -> list:
        out, lines = [], []

        def flush():
            if lines:
                out.append(self.para(" ".join(lines), self.body))
                lines.clear()

        pieces = re.split(r"```[^\n]*\n(.*?)(?:\n```|\Z)", text.replace("\r\n", "\n"), flags=re.S)
        for n, piece in enumerate(pieces):
            if n % 2:
                out += self.mono(piece)
                continue
            table: list[str] = []
            for line in [*piece.split("\n"), ""]:
                if line.lstrip().startswith("|"):
                    flush()
                    table.append(line.strip())
                    continue
                if table:
                    out += self.mono("\n".join(table))
                    table = []
                if mark := re.match(r"\s*(?:[-*+]|(\d+)[.)])\s+(.*)", line):
                    flush()
                    out.append(self.para(mark[2], self.bullet, f"{mark[1]}. " if mark[1] else "• "))
                elif not line.strip():
                    flush()
                else:
                    lines.append(re.sub(r"^\s*(#{1,6}|>)\s+", "", line.strip()))
            flush()
        return out

    # ── Pictures and packets ──────────────────────────────────────────────────

    def diagram(self, diagram: dict):
        from reportlab.graphics.shapes import Drawing, Line, Rect, String
        nodes, margin = diagram["nodes"], 50
        left, top = min(n["x"] for n in nodes), min(n["y"] for n in nodes)
        wide = max(n["x"] for n in nodes) - left
        tall = max(n["y"] for n in nodes) - top
        scale = min(1.0, (480 - 2 * margin) / max(1, wide), 260 / max(1, tall))
        height = tall * scale + 60
        # A drawing's y goes up, the canvas' goes down.
        at = {n["id"]: (margin + (n["x"] - left) * scale, height - 24 - (n["y"] - top) * scale) for n in nodes}
        art = Drawing(wide * scale + 2 * margin, height)
        say = lambda x, y, text, size, bold=False, color=None: art.add(String(  # noqa: E731
            x, y, self.plain(text), fontSize=size, textAnchor="middle", fillColor=color or self.ink,
            fontName="Helvetica-Bold" if bold else "Helvetica"))
        for link in diagram["links"]:
            (x1, y1), (x2, y2) = at[link["a"]], at[link["b"]]
            art.add(Line(x1, y1, x2, y2, strokeColor=self.soft, strokeWidth=1))
        for n in nodes:
            x, y = at[n["id"]]
            art.add(Rect(x - 30, y - 10, 60, 20, rx=4, ry=4, fillColor=self.fill, strokeColor=self.soft))
            say(x, y - 3, n["label"][:14], 8, bold=True)
            if n["note"]:
                say(x, y - 20, n["note"], 7, color=self.soft)
        for link in diagram["links"]:
            (x1, y1), (x2, y2) = at[link["a"]], at[link["b"]]
            length = max(1.0, ((x2 - x1) ** 2 + (y2 - y1) ** 2) ** 0.5)
            if diagram["ports"]:
                near = min(0.4, 46 / length)
                for port, part in ((link["port_a"], near), (link["port_b"], 1 - near)):
                    if port:
                        say(x1 + (x2 - x1) * part, y1 + (y2 - y1) * part + 4, port, 6, color=self.soft)
            if link["note"]:
                say((x1 + x2) / 2, (y1 + y2) / 2 - 9, link["note"], 7, color=self.soft)
        return art

    def packets(self, capture) -> list:
        from reportlab.platypus import LongTable, Spacer, TableStyle
        shown = capture.packets[:MAX_PACKETS]
        data = [[self.para(t, self.cell) for t in ("No.", "Time", "Source", "Destination", "Protocol", "Length", "Info")]]
        for p in shown:
            info = p["info"] + (f" (dropped: {p['dropped']})" if p.get("dropped") else "")
            data.append([self.para(str(t), self.cell) for t in (
                p["no"], f"{p['time']:.3f}", p["src"], p["dst"], p["protocol"], p["length"], info)])
        table = LongTable(data, colWidths=[24, 38, 84, 84, 48, 36, 166], repeatRows=1)
        table.setStyle(TableStyle([
            ("GRID", (0, 0), (-1, -1), 0.4, self.line), ("BACKGROUND", (0, 0), (-1, 0), self.fill),
            ("VALIGN", (0, 0), (-1, -1), "TOP"), ("TOPPADDING", (0, 0), (-1, -1), 2), ("BOTTOMPADDING", (0, 0), (-1, -1), 2)]))
        left = len(capture.packets) - len(shown)
        return [self.para("Packet capture", self.small), table, Spacer(1, 6),
                *([self.para(f"{left} more packets are in the app.", self.small)] if left else [])]

    # ── A question ────────────────────────────────────────────────────────────

    def question(self, r: Row) -> list:
        from reportlab.platypus import KeepTogether, Spacer
        v, q, kind = r.version, r.question, r.version.kind
        facts = [v.get_kind_display()]
        if r.points is not None:
            facts.append("doesn't count" if r.excluded else f"{r.points} point{'' if r.points == 1 else 's'}")
        if not self.paper:
            facts += [x for x in (q.topic, q.get_difficulty_display(), TRACKS.get(q.track, q.track),
                                  domain_name(q.track, q.domain)) if x]
        out = [self.para(f"Question {r.number}", self.head), self.para(" · ".join(facts), self.small)]
        out += self.markdown(r.prompt)
        if v.diagram:
            out.append(self.diagram(v.diagram))
        if v.capture_id:
            out += self.packets(v.capture)
        if v.exhibit:
            out += self.mono(v.exhibit)
        if kind == QuestionKind.LAB:
            devices = ", ".join(d["hostname"] for d in v.config["devices"])
            out.append(self.para(f"This question is a lab, done in the app. Devices: {devices}.", self.small))
        elif kind in kinds.TYPED_KINDS:
            if kind == QuestionKind.SUBNET:
                out.append(self.para("An example: every student gets other numbers.", self.small))
            out += [self.para(f"{text}: ______________________", self.option) for text in r.options]
        else:
            if kind == QuestionKind.AI_ANSWER:
                if v.config["request"]:
                    out.append(self.para(f"Asked: {v.config['request']}", self.body))
                out.append(self.para("Say for each part whether it is correct, risky or wrong.", self.small))
            elif kind == QuestionKind.MULTIPLE:
                out.append(self.para(f"Choose {len(v.answer)}.", self.small))
            elif kind == QuestionKind.ORDER:
                out.append(self.para("Number these in the right order.", self.small))
            blank = "____ " if kind == QuestionKind.ORDER else ""
            options = []
            for n, text in enumerate(r.options):
                mark = "" if kind == QuestionKind.ORDER else f"{LETTERS[n]}. "
                right = self.answers and mark[:1] in r.right and mark
                options.append(self.para(f"**{text}**" if right and "*" not in text else text, self.option, blank + mark))
            out.append(KeepTogether(options))
            if r.targets:
                out.append(self.para("Put them with: " + "; ".join(r.targets), self.body))
        if self.answers:
            title = "Checks" if kind == QuestionKind.LAB else "Answer"
            if kind not in kinds.PAIR_KINDS and kind != QuestionKind.LAB:
                words = r.correct if kind == QuestionKind.TRUE_FALSE else ", ".join(r.right)
                out.append(self.para(words, self.answer, f"<b>{title}:</b> "))
            else:
                out.append(self.para(f"**{title}**", self.body))
                out += [self.para(text, self.bullet, "• " if kind != QuestionKind.ORDER else "") for text in r.right]
            if r.explanation:
                out += self.markdown(r.explanation)
        return [*out, Spacer(1, 4)]

    def build(self, rows: list[Row], about: str) -> bytes:
        from reportlab.lib.pagesizes import A4
        from reportlab.platypus import CondPageBreak, HRFlowable, SimpleDocTemplate

        story = []
        for r in rows:
            # A question starts where its first lines fit, not at the foot of a page.
            story += [CondPageBreak(110), *self.question(r)]
        head = [self.para(self.title, self.h1), self.para(about, self.small)]
        if self.paper:
            head.append(self.para("Name: ______________________________     Date: ________________", self.body))
        if self.lost:
            head.append(self.para("Characters a PDF's standard fonts don't have are shown as “?”. "
                                  "The Excel file has them all.", self.small))
        out = io.BytesIO()
        title = self.plain(self.title)

        def foot(canvas, doc):
            canvas.saveState()
            canvas.setFont("Helvetica", 8)
            canvas.setFillColor(self.soft)
            canvas.drawString(57, 30, title[:90])
            canvas.drawRightString(A4[0] - 57, 30, f"Page {doc.page}")
            canvas.restoreState()

        SimpleDocTemplate(out, pagesize=A4, leftMargin=57, rightMargin=57, topMargin=50, bottomMargin=54,
                          title=title, author="NetLab Academy").build(
            [*head, HRFlowable(width="100%", color=self.line), *story], onFirstPage=foot, onLaterPages=foot)
        return out.getvalue()


def _western(ch: str) -> bool:
    try:
        ch.encode("cp1252")
    except UnicodeEncodeError:
        return False
    return True


# ── The requests ──────────────────────────────────────────────────────────────

class DownloadInput(serializers.Serializer):
    format = serializers.ChoiceField(choices=list(TYPES))
    answers = serializers.BooleanField(default=True)
    # The bank: only these.  Empty takes everything the filters match.
    ids = serializers.ListField(child=serializers.UUIDField(), required=False, max_length=MAX_QUESTIONS)


def _file(title: str, rows: list[Row], given: dict, *, paper: bool) -> HttpResponse:
    if not rows:
        raise ValidationError({"detail": ["There are no questions to download."]})
    kind, answers = given["format"], given["answers"]
    if kind == "xlsx":
        content = to_xlsx(title, rows, answers)
    else:
        about = (f"{len(rows)} question{'' if len(rows) == 1 else 's'} · "
                 f"{'with answers, for instructors' if answers else 'without answers'} · "
                 f"{timezone.localdate():%d %B %Y}")
        content = _Pdf(title, answers, paper and not answers).build(rows, about)
    response = HttpResponse(content, content_type=TYPES[kind])
    response["Content-Disposition"] = f'attachment; filename="questions.{kind}"'
    response["Cache-Control"] = "no-store"
    return response


def _input(request) -> dict:
    data = DownloadInput(data=request.data)
    data.is_valid(raise_exception=True)
    return data.validated_data


class BankDownloadView(APIView):
    """Questions the user may see in the bank."""

    permission_classes = [IsInstructorOrAdmin]

    def post(self, request):
        given = _input(request)
        qs = visible_questions(request.user)
        # Chosen questions as they are; otherwise what the list shows.
        qs = (qs.filter(pk__in=given["ids"]) if given.get("ids")
              else filtered(qs, request.query_params, request.user))
        if qs.count() > MAX_QUESTIONS:
            raise ValidationError({"detail": [
                f"Download at most {MAX_QUESTIONS} questions at a time: choose some, or use the filters."]})
        rows = [row_of(n, q, q.current, given["answers"]) for n, q in enumerate(
            qs.select_related("author", "current__capture").order_by("-created_at", "-id"), start=1)]
        return _file("Question bank", rows, given, paper=False)


class ExamDownloadView(APIView):
    """Every question of an exam, in its order, in the version it asks."""

    permission_classes = [IsAuthenticated]

    def post(self, request, exam_id):
        exam = managed_exam(request.user, exam_id)
        given = _input(request)
        rows = [row_of(n, eq.question, eq.version, given["answers"], eq.points, eq.excluded)
                for n, eq in enumerate(exam.exam_questions.select_related(
                    "question__author", "version__capture"), start=1)]
        return _file(exam.title, rows, given, paper=True)
