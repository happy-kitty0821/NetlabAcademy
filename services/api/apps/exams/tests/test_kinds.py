"""
apps.exams.tests.test_kinds
---------------------------
Drag and drop, ordering, typed and subnetting questions; and the Cisco-style
exam: one way through, a draw by domain weight and a score per domain.
"""

from __future__ import annotations

import ipaddress
import json
import random

from apps.exams import engine, kinds
from apps.exams.models import AttemptItem, Exam, ExamAttempt, Question, QuestionVersion

from .base import ExamTestCase, multiple, single


def match(**extra):
    return {
        "kind": "match", "prompt": "Match each protocol with its port.", "status": "published",
        "targets": [{"text": "Port 22"}, {"text": "Port 53"}, {"text": "Port 443"}],
        "options": [{"text": "SSH", "target": 0}, {"text": "DNS", "target": 1},
                    {"text": "HTTPS", "target": 2}, {"text": "Telnet", "target": None}],
        "explanation": "SECRET ports", **extra,
    }


def groups(**extra):
    return {
        "kind": "match", "prompt": "Sort the protocols.", "status": "published",
        "targets": [{"text": "TCP"}, {"text": "UDP"}],
        "options": [{"text": "SSH", "target": 0}, {"text": "BGP", "target": 0}, {"text": "TFTP", "target": 1}], **extra,
    }


def order(**extra):
    return {
        "kind": "order", "prompt": "Put the DHCP messages in order.", "status": "published",
        "options": [{"text": t} for t in ("Discover", "Offer", "Request", "Acknowledge")], **extra,
    }


def blank(**extra):
    return {
        "kind": "blank", "prompt": "Complete the table.", "status": "published",
        "options": [
            {"text": "Command", "accept": ["show ip route", "sh ip ro"]},
            {"text": "Speed", "type": "number", "accept": ["100"], "tolerance": 0.5, "unit": "Mbps"},
            {"text": "Mask", "type": "ip", "accept": ["255.255.255.0", "/24"]},
            {"text": "Address", "type": "ip", "accept": ["2001:db8::1"]},
        ], **extra,
    }


def subnet(**extra):
    return {
        "kind": "subnet", "status": "published",
        "prompt": "A host has the address {address}/{prefix}. Work out its subnet.",
        "subnet": {"ask": ["network", "broadcast", "first", "last", "hosts", "wildcard"], "min": 20, "max": 30},
        "explanation": "The prefix was {prefix}.", **extra,
    }


class KindTestCase(ExamTestCase):
    def right(self, item: dict) -> list[str]:
        """The right answer to a question of a running attempt."""
        row = AttemptItem.objects.select_related("exam_question__version").get(
            exam_question__version__kind=item["kind"], position=item["position"], attempt_id=self.attempt["id"])
        return kinds.right_answer(row.exam_question.version, row.params)

    def begin(self, exam, **kw) -> dict:
        self.attempt = self.start(exam, **kw)
        return self.attempt

    def reply(self, item, answer, expect=200):
        return self.call(self.sam, "patch", f"attempts/{self.attempt['id']}/items/{item['position']}/",
                         {"answer": answer}, expect)

    def credit(self, payload, change, partial=True) -> float:
        """What an answer is worth: ``change`` gets the right one as {item text: value} and edits it."""
        exam = self.exam([payload], partial_credit=partial)
        item = self.begin(exam)["items"][0]
        ids = {o["text"]: o["id"] for o in item["options"]}
        names = {v: k for k, v in ids.items()}
        answer = {names[a.split(">", 1)[0]]: a.split(">", 1)[1] for a in self.right(item)}
        places = {t["text"]: t["id"] for t in item["targets"]}
        change(answer, places)
        self.reply(item, [f"{ids[k]}>{v}" for k, v in answer.items()])
        return round(self.submit(self.attempt)["items"][0]["result"]["credit"], 3)


class WritingTests(KindTestCase):
    def test_read_back_as_written_and_unchanged_saves_add_no_version(self):
        for payload in (match(), groups(), order(), blank(), subnet()):
            with self.subTest(payload["prompt"]):
                q = self.question(**payload)
                again = self.call(self.teacher, "patch", f"questions/{q['id']}/", {
                    f: q[f] for f in ("kind", "prompt", "exhibit", "options", "targets", "subnet", "explanation")})
                self.assertEqual((again["version"], again["options"]), (1, q["options"]))
                changed = self.call(self.teacher, "patch", f"questions/{q['id']}/", {
                    "prompt": payload["prompt"] + " {address}/{prefix}"})
                self.assertEqual((changed["version"], changed["options"]), (2, q["options"]))
        self.assertEqual([o["target"] for o in self.question(**match())["options"]], [0, 1, 2, None])

    def test_changing_the_kind(self):
        q = self.question(**match())
        changed = self.call(self.teacher, "patch", f"questions/{q['id']}/", {
            "kind": "single", "options": single()["options"]})
        self.assertEqual((changed["kind"], changed["targets"], changed["version"]), ("single", [], 2))
        self.assertEqual(Question.objects.get(pk=q["id"]).current.config, {})

    def test_duplicate_keeps_everything(self):
        q = self.question(**match())
        copy = self.call(self.teacher, "post", f"questions/{q['id']}/duplicate/", expect=201)
        self.assertEqual((copy["targets"], copy["options"]), (q["targets"], q["options"]))

    def test_mistakes_are_named(self):
        field = {"text": "", "type": "number", "accept": ["100"]}
        for payload, where, text in (
            (match(targets=[{"text": "One"}]), "targets", "between 2 and 8"),
            (match(options=[{"text": "SSH", "target": 0}, {"text": "DNS", "target": 1}]), "targets", "Port 443"),
            (match(options=[{"text": "SSH", "target": 9}, {"text": "DNS", "target": 1}]), "options", "doesn't exist"),
            (groups(targets=[{"text": "TCP"}, {"text": "TCP"}]), "targets", "same"),
            (order(options=[{"text": "One"}]), "options", "between 2 and 10"),
            (order(options=[{"text": "One"}, {"text": " "}]), "options", "needs text"),
            (blank(options=[{**field, "accept": [" "]}]), "options", "accepted answer"),
            (blank(options=[{**field, "accept": ["fast"]}]), "options", "isn't a number"),
            (blank(options=[{**field, "tolerance": "nan"}]), "options", "tolerance isn't a number"),
            (blank(options=[{**field, "type": "ip", "accept": ["10.0.0.300"]}]), "options", "isn't an IP address"),
            (blank(options=[{**field}, {**field}]), "options", "needs text"),
            (subnet(prompt="Which network?"), "prompt", "{address}"),
            (subnet(subnet={"ask": []}), "subnet", "at least one"),
            (subnet(subnet={"ask": ["mask"], "min": 30, "max": 24}), "subnet", "shortest"),
            (subnet(prompt="{address} {mask}", subnet={"ask": ["mask"]}), "prompt", "gives away"),
            ({"kind": "single", "prompt": "No options"}, "options", "required"),
        ):
            with self.subTest(text=text):
                error = self.call(self.teacher, "post", "questions/", payload, 400)
                self.assertIn(text, json.dumps(error, ensure_ascii=False))
                self.assertIn(where, json.dumps(error))


class AnsweringTests(KindTestCase):
    def test_nothing_gives_the_answer_away(self):
        exam = self.exam([match(), groups(), order(shuffle=False), blank(), subnet()],
                         shuffle_options=False, shuffle_questions=False)
        attempt = self.begin(exam)
        text = json.dumps(attempt, default=str)
        for secret in ("SECRET", "accept", "sh ip ro", "tolerance", "{address}"):
            self.assertNotIn(secret, text)
        items = {i["prompt"]: i for i in attempt["items"]}
        dhcp = [o["text"] for o in items["Put the DHCP messages in order."]["options"]]
        self.assertNotEqual(dhcp, ["Discover", "Offer", "Request", "Acknowledge"])
        self.assertEqual([i["choose"] for i in attempt["items"]], [3, 3, 4, 4, 6])
        for item in attempt["items"]:
            self.assertIsNone(item["result"])

    def test_right_answers_score_in_full(self):
        exam = self.exam([match(), groups(), order(), blank(), subnet()])
        for item in self.begin(exam)["items"]:
            self.reply(item, self.right(item))
        done = self.submit(self.attempt)
        self.assertEqual(done["percent"], 100)
        for item in done["items"]:
            self.assertEqual(len(item["result"]["right"]), item["choose"])
        shown = next(i for i in done["items"] if i["kind"] == "subnet")
        self.assertNotIn("{prefix}", shown["result"]["explanation"])

    def test_bad_answers_are_refused(self):
        exam = self.exam([match(), groups(), blank()], shuffle_questions=False)
        one, many, typed = self.begin(exam)["items"]
        a, b = (o["id"] for o in one["options"][:2])
        place = one["targets"][0]["id"]
        for answer in ([a], [f"{a}>nowhere"], [f"{a}>{place}", f"{b}>{place}"], [f"{a}>{place}"] * 2, ["zz>" + place]):
            self.reply(one, answer, 400)
        place = many["targets"][0]["id"]
        self.reply(many, [f"{o['id']}>{place}" for o in many["options"]])
        self.reply(typed, [f"{typed['options'][0]['id']}>{'x' * 201}"], 400)
        # What was typed may hold the separator; empty fields are left out.
        kept = self.reply(typed, [f"{typed['options'][0]['id']}> a > b ", f"{typed['options'][1]['id']}>  "])
        self.assertEqual(kept["answer"], [f"{typed['options'][0]['id']}>a > b"])

    def test_partial_credit(self):
        def swap(a, places):
            a["SSH"], a["DNS"] = a["DNS"], a["SSH"]

        def stray(a, places):
            del a["HTTPS"]
            a["Telnet"] = places["Port 443"]

        self.assertEqual(self.credit(match(), swap), 0.333)
        self.assertEqual(self.credit(match(), stray), 0.333)        # two right, one that belongs nowhere
        self.assertEqual(self.credit(match(), swap, partial=False), 0)
        self.assertEqual(self.credit(order(), lambda a, p: a.update(Discover="2", Offer="1")), 0.5)
        self.assertEqual(self.credit(blank(), lambda a, p: a.pop("Mask")), 0.75)

    def test_typed_answers_are_read_like_a_person_would(self):
        good = [("Command", "  SH  ip RO "), ("Speed", "100.4"), ("Speed", "100 mbps"), ("Mask", "/24"),
                ("Address", "2001:0DB8:0:0::1")]
        bad = [("Command", "show ip"), ("Speed", "101"), ("Speed", "fast"), ("Mask", "255.255.0.0"), ("Mask", "24"),
               ("Address", "2001:db8::2")]
        for rows, worth in ((good, 1), (bad, 0.75)):
            for name, value in rows:
                with self.subTest(value=value):
                    self.assertEqual(self.credit(blank(), lambda a, p: a.update({name: value})), worth)

    def test_subnetting_numbers_differ_and_are_worked_out(self):
        version = Question.objects.get(pk=self.question(**subnet())["id"]).current
        seen = set()
        for seed in range(200):
            params = kinds.make_params(version, random.Random(seed))
            seen.add((params["address"], params["prefix"]))
            net = ipaddress.ip_network(f"{params['address']}/{params['prefix']}", strict=False)
            right = dict(a.split(">") for a in kinds.right_answer(version, params))
            self.assertTrue(net.is_private and 20 <= net.prefixlen <= 30)
            self.assertIn(ipaddress.ip_address(params["address"]), list(net.hosts()))
            self.assertEqual((right["network"], right["broadcast"]),
                             (str(net.network_address), str(net.broadcast_address)))
            self.assertEqual((right["first"], right["last"], right["hosts"]),
                             (str(next(net.hosts())), str(net.broadcast_address - 1), str(net.num_addresses - 2)))
        self.assertGreater(len(seen), 190)
        # A student's own numbers stay the same when they come back.
        exam = self.exam([subnet()])
        first = self.begin(exam)["items"][0]["prompt"]
        self.assertEqual(self.call(self.sam, "get", f"attempts/{self.attempt['id']}/")["items"][0]["prompt"], first)
        self.assertNotEqual(self.start(exam, self.kit)["items"][0]["prompt"], first)

    def test_results_show_the_usual_mistakes(self):
        exam = self.exam([match()])
        item = self.begin(exam)["items"][0]
        ids = {o["text"]: o["id"] for o in item["options"]}
        places = {t["text"]: t["id"] for t in item["targets"]}
        self.reply(item, [f"{ids['SSH']}>{places['Port 22']}", f"{ids['Telnet']}>{places['Port 53']}"])
        self.submit(self.attempt)
        row = self.call(self.teacher, "get", f"{exam.pk}/results/")["questions"][0]
        parts = {p["text"]: p for p in row["parts"]}
        self.assertEqual((parts["SSH"]["right"], parts["SSH"]["correct"]), (1, "Port 22"))
        self.assertEqual((parts["DNS"]["right"], parts["DNS"]["mistakes"]), (0, []))
        self.assertEqual((parts["Telnet"]["correct"], parts["Telnet"]["right"]), (None, 0))
        self.assertEqual(parts["Telnet"]["mistakes"], [{"text": "Port 53", "count": 1}])

    def test_every_kind_shows_in_the_results(self):
        exam = self.exam([single(), multiple(), match(), groups(), order(), blank(), subnet()])
        self.begin(exam)
        self.submit(self.attempt)
        rows = self.call(self.teacher, "get", f"{exam.pk}/results/")["questions"]
        self.assertEqual([len(r["parts"]) for r in rows], [0, 0, 4, 3, 4, 4, 6])


    def test_a_prefix_is_not_a_mask(self):
        payload = subnet(subnet={"ask": ["mask", "network"], "min": 26, "max": 26})
        self.assertEqual(self.credit(payload, lambda a, p: a.update({"Subnet mask": "/26"})), 0.5)


class OneWayTests(KindTestCase):
    def one_way(self, **settings) -> Exam:
        return self.exam([single(prompt="One?"), single(prompt="Two?"), multiple(prompt="Three?")],
                         one_way=True, **settings)

    def next(self, position, answer=None, expect=200):
        data = {"position": position, **({} if answer is None else {"answer": answer})}
        return self.call(self.sam, "post", f"attempts/{self.attempt['id']}/next/", data, expect)

    def answer_to(self, item):
        version = Question.objects.get(current__prompt=item["prompt"]).current
        return list(version.answer)

    def test_one_question_at_a_time_and_no_way_back(self):
        state = self.begin(self.one_way())
        seen = []
        for position in (1, 2, 3):
            self.assertEqual((len(state["items"]), state["position"], state["question_count"]), (1, position, 3))
            item = state["items"][0]
            seen.append(item["prompt"])
            self.call(self.sam, "patch", f"attempts/{self.attempt['id']}/items/{position + 1}/", {"answer": []}, 400)
            state = self.next(position, self.answer_to(item))
            if position < 3:
                self.call(self.sam, "patch", f"attempts/{self.attempt['id']}/items/{position}/", {"answer": []}, 400)
        self.assertEqual((state["status"], state["percent"], len(set(seen))), ("submitted", 100, 3))

    def test_a_retry_moves_on_once_and_keeps_the_answer(self):
        state = self.begin(self.one_way())
        right = self.answer_to(state["items"][0])
        self.next(1, right)
        self.assertEqual(self.next(1, [])["position"], 2)
        self.assertEqual(self.call(self.sam, "get", f"attempts/{self.attempt['id']}/")["position"], 2)
        self.next(3, expect=400)
        self.assertEqual(AttemptItem.objects.get(attempt=self.attempt["id"], position=1).answer, right)

    def test_handing_in_early_and_running_out_of_time(self):
        state = self.begin(self.one_way(time_limit=10, max_attempts=2))
        self.next(1, self.answer_to(state["items"][0]))
        self.assertEqual(self.submit(self.attempt)["earned"], 1)
        self.begin(Exam.objects.get())
        self.run_out(self.attempt)
        self.next(1, expect=400)
        self.assertTrue(self.call(self.sam, "get", f"attempts/{self.attempt['id']}/")["timed_out"])

    def test_checked_answers_stay_as_they_are(self):
        state = self.begin(self.one_way(feedback="each"))
        item = state["items"][0]
        right = self.answer_to(item)
        self.call(self.sam, "patch", f"attempts/{self.attempt['id']}/items/1/", {"answer": right})
        self.call(self.sam, "post", f"attempts/{self.attempt['id']}/items/1/check/")
        self.assertEqual(self.next(1, [])["position"], 2)
        self.assertEqual(AttemptItem.objects.get(attempt=self.attempt["id"], position=1).answer, right)

    def test_only_for_one_way_exams_and_fixed_once_started(self):
        exam = self.exam()
        self.begin(exam)
        self.next(1, expect=400)
        self.call(self.teacher, "patch", f"{exam.pk}/", {"one_way": True}, 400)


class BlueprintTests(KindTestCase):
    def bank(self, each=5) -> list[dict]:
        return [single(prompt=f"Domain {d}, question {n}?", track="ccna-2.0", domain=str(d))
                for d in range(1, 6) for n in range(each)] + [single(prompt="No domain?")]

    def test_shares_follow_the_weights(self):
        self.assertEqual(engine.domain_shares("ccna-2.0", 100), {"1": 25, "2": 25, "3": 20, "4": 20, "5": 10})
        for count in range(1, 120):
            self.assertEqual(sum(engine.domain_shares("ccna-2.0", count).values()), count)

    def test_draw_and_score_by_domain(self):
        exam = self.exam(self.bank(), blueprint="ccna-2.0", draw_count=20, feedback="score")
        attempt = self.begin(exam)
        tags = [Question.objects.get(current__prompt=i["prompt"]).domain for i in attempt["items"]]
        self.assertEqual([tags.count(d) for d in "12345"], [5, 5, 4, 4, 2])
        for item in attempt["items"]:
            if "Domain 3" in item["prompt"]:
                self.choose(attempt, item, "OSPF")
        done = self.submit(attempt)
        self.assertEqual([d["percent"] for d in done["domains"]], [0, 0, 100, 0, 0])
        self.assertEqual(done["domains"][2]["topic"], "IP Routing")
        self.assertEqual(done["items"], [])
        results = self.call(self.teacher, "get", f"{exam.pk}/results/")
        self.assertEqual([d["questions"] for d in results["domains"]], [5, 5, 4, 4, 2])

    def test_publishing_needs_enough_questions_in_every_domain(self):
        exam = self.exam(self.bank(4), publish=False, blueprint="ccna-2.0", draw_count=20)
        error = self.call(self.teacher, "patch", f"{exam.pk}/", {"status": "published"}, 400)
        self.assertIn("5 from “Switching and Network Access” (the exam has 4)", json.dumps(error, ensure_ascii=False))
        self.call(self.teacher, "patch", f"{exam.pk}/", {"status": "published", "draw_count": None}, 400)
        self.call(self.teacher, "patch", f"{exam.pk}/", {"status": "published", "draw_count": 8})
        kept = [{"question_id": str(q.pk)} for q in Question.objects.exclude(domain="4")]
        self.call(self.teacher, "put", f"{exam.pk}/questions/", {"questions": kept}, 400)

    def test_an_excluded_question_is_replaced(self):
        exam = self.exam(self.bank(), blueprint="ccna-2.0", draw_count=20)
        eq = exam.exam_questions.filter(question__domain="1").first()
        self.call(self.teacher, "post", f"{exam.pk}/questions/{eq.pk}/exclude/", {"excluded": True})
        self.assertEqual(len(self.begin(exam)["items"]), 20)

    def test_only_known_weights_and_kept_by_a_copy(self):
        self.exam(publish=False)
        exam = Exam.objects.get()
        self.call(self.teacher, "patch", f"{exam.pk}/", {"blueprint": "ccna-9.9"}, 400)
        self.call(self.teacher, "patch", f"{exam.pk}/", {"blueprint": "spcor"})
        self.call(self.teacher, "patch", f"{exam.pk}/", {"blueprint": "ccna-2.0", "one_way": True})
        copy = self.call(self.teacher, "post", f"{exam.pk}/duplicate/", {}, 201)
        self.assertEqual((copy["blueprint"], copy["one_way"]), ("ccna-2.0", True))
