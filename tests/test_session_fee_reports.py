import unittest
from datetime import date

import catalog_setup
import test_sessions
from models.class_section import Section
from models.student import Student
from models.student_fee import StudentFee, StudentFeeReceipt
from models.user import UserRole
import test_student_carry_forwards


class SessionFeeReportTests(unittest.TestCase):
    setUp = catalog_setup.setUp
    tearDown = test_sessions.SessionTests.tearDown
    make_student = test_student_carry_forwards.StudentCarryForwardBulkTests.make_student

    def test_filters_monthly_balances_and_keeps_session_collections(self):
        active = self.make_student(1, 1, "ACTIVE-001")
        left = self.make_student(1, 1, "LEFT-001")
        other = self.make_student(1, 3, "OTHER-001")
        self.db.get(Student, left).status = "inactive"
        for student_id, month, paid in ((active, "2025-01", 40), (active, "2025-02", 100), (left, "2025-01", 0)):
            self.db.add(StudentFee(
                school_id=1, academic_session_id=1, student_id=student_id,
                fee_month=month, total_amount=100, net_amount=100, paid_amount=paid,
                status="PAID" if paid == 100 else "PARTIAL" if paid else "UNPAID",
            ))
        for student_id, session_id, mode, amount in (
            (active, 1, "Cash", 40), (left, 1, "UPI", 100), (other, 3, "Cash", 500),
        ):
            self.db.add(StudentFeeReceipt(
                school_id=1, session_id=session_id, student_id=student_id,
                receipt_number=str(student_id), payment_date=date(2025, 2, 1),
                payment_mode=mode, payment_amount=amount,
            ))
        self.db.commit()

        url = "/schools/student_fees/session_report"
        scope = {"school_id": 1, "session_id": 1}
        response = self.client.get(url, params=scope)
        self.assertEqual(response.status_code, 200, response.text)
        report = response.json()
        self.assertEqual(report["total"], 1)
        self.assertEqual(report["data"][0]["fee_month"], "2025-01")
        self.assertEqual(report["data"][0]["amount_payable"], "60.00")
        self.assertEqual(report["summary"]["total_dues_amount"], "60.00")
        self.assertEqual(report["summary"]["total_collected_amount"], "140.00")
        self.assertEqual(report["summary"]["online_payments"], "100.00")

        response = self.client.get(url, params=scope | {
            "student_type": "left", "fee_status": "minimum_due", "minimum_due_amount": "100",
            "fee_month": "2025-01", "search": "Test",
        })
        self.assertEqual(response.status_code, 200, response.text)
        report = response.json()
        self.assertEqual(report["total"], 1)
        self.assertEqual(report["data"][0]["student_id"], left)
        self.assertEqual(report["summary"]["total_dues_amount"], "100.00")
        self.assertEqual(report["summary"]["total_collected_amount"], "140.00")

        response = self.client.get(url, params=scope | {"fee_status": "fully_paid", "student": "ACTIVE-001"})
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual([row["fee_month"] for row in response.json()["data"]], ["2025-02"])
        self.assertEqual(self.client.get(url, params=scope | {"fee_month": "2026-01"}).status_code, 422)
        self.assertEqual(self.client.get(url, params=scope | {"fee_status": "minimum_due"}).status_code, 422)

        self.user.role = UserRole.ADMIN
        self.user.login_user_id = -1
        self.assertEqual(self.client.get(url, params=scope).status_code, 403)

    def test_suggestions_and_exact_selection_respect_the_session(self):
        selected = self.make_student(1, 1, "ADM-5422")
        self.make_student(1, 1, "ADM-5423")
        self.make_student(1, 3, "ADM-5422")
        section = Section(school_id=1, session_id=1, name="A")
        self.db.add(section)
        self.db.flush()
        self.db.get(Student, selected).section_id = section.id
        self.db.add(StudentFee(
            school_id=1, academic_session_id=1, student_id=selected,
            fee_month="2025-01", total_amount=100, net_amount=100, paid_amount=0, status="UNPAID",
        ))
        self.db.commit()

        url = "/schools/student_fees/session_report"
        scope = {"school_id": 1, "session_id": 1}
        response = self.client.get(f"{url}/student_suggestions", params=scope | {"search": "5422"})
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(response.json()["data"], [{
            "student_id": selected, "student_name": "Student", "admission_number": "ADM-5422",
            "class_name": "Test", "section_name": "A",
        }])
        response = self.client.get(f"{url}/student_suggestions", params=scope | {"search": "stud", "limit": 1})
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(len(response.json()["data"]), 1)
        response = self.client.get(url, params=scope | {"student_id": selected})
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual([row["student_id"] for row in response.json()["data"]], [selected])

    def test_discount_report_filters_and_totals_before_pagination(self):
        from models.student_fee_adjustment import StudentFeeAdjustment

        scope = {"school_id": 1, "session_id": 1}
        active = self.make_student(1, 1, "ADM-4016")
        left = self.make_student(1, 1, "ADM-4017")
        other = self.make_student(1, 3, "ADM-4018")
        section = Section(**scope, name="A")
        self.db.add(section)
        self.db.flush()
        student = self.db.get(Student, active)
        student.first_name, student.last_name = "Asha", "Rai"
        student.student_type, student.section_id = "New", section.id
        former = self.db.get(Student, left)
        former.student_type, former.status = "Old", "inactive"
        for sid, session, kind, day, amount in (
            (active, 1, "Discount", 1, 100), (active, 1, "Discount", 2, 25),
            (active, 1, "Discount", 6, 10),
            (active, 1, "Penalty", 3, 80), (left, 1, "Discount", 4, 50),
            (other, 3, "Discount", 5, 900),
        ):
            self.db.add(StudentFeeAdjustment(
                school_id=1, session_id=session, student_id=sid, type=kind, frequency="One Time",
                date=date(2025, 3 if day == 1 else 1, day), amount=amount, description=f"Entry {day}",
            ))
        self.db.commit()
        url = "/schools/student_fees/discount_report"

        def report(**params):
            response = self.client.get(url, params=scope | params)
            self.assertEqual(response.status_code, 200, response.text)
            return response.json()

        from sqlalchemy import event
        statements = []

        def capture(conn, cursor, statement, parameters, context, executemany):
            statements.append(statement.lower())

        event.listen(self.engine, "before_cursor_execute", capture)
        try:
            default = report()
        finally:
            event.remove(self.engine, "before_cursor_execute", capture)
        self.assertFalse(any("from students" in sql or "join students" in sql for sql in statements))
        self.assertEqual(default["data"], [])
        self.assertEqual(report(student_type="all", admission_type="all", search=" ", limit=1)["data"], [])
        self.assertEqual(default["total"], 2)
        self.assertEqual(default["summary"]["total_discount_amount"], "185.00")
        self.assertEqual(len(report(p="filter")["data"]), 2)
        page = report(p="filter", limit=1, offset=1)
        self.assertEqual(page["summary"], default["summary"])
        self.assertEqual(page["total"], 2)
        second, = page["data"]
        self.assertEqual((second["serial_number"], second["student_id"], second["months"]), (2, left, "January (50)"))
        active_page = report(student_type="active")
        self.assertEqual(active_page["total"], 1)
        self.assertEqual(active_page["summary"]["total_discount_amount"], "135.00")
        row, = active_page["data"]
        self.assertEqual((row["months"], row["discount_amount"]), ("January (35), March (100)", "135.00"))
        self.assertEqual((row["student_name"], row["section_name"]), ("Asha Rai", "A"))
        self.assertEqual(report(student_type="left", admission_type="old")["data"][0]["student_id"], left)
        self.assertEqual(report(student_type="all", admission_type="new", student="4016", search="test",
                                class_id=student.class_id, section_id=section.id)["total"], 1)
        self.assertEqual(report(search="asha rai", student_id=active)["total"], 1)
        for filters in ({"search": "%"}, {"student_id": other}, {"admission_type": "old", "student_type": "active"},
                        {"class_id": 999}, {"section_id": 999}):
            empty = report(**filters)
            self.assertEqual(empty["summary"]["total_discount_amount"], "0.00")
            self.assertEqual(empty["data"], [])

    def test_discount_filter_choices_and_student_suggestions(self):
        from models.class_section import ClassSectionMapping

        scope = {"school_id": 1, "session_id": 1}
        student_id = self.make_student(1, 1, "ADM-4016")
        student = self.db.get(Student, student_id)
        student.student_type = "New"
        a, b, c = [Section(**scope, name=name) for name in "ABC"]
        self.db.add_all([a, b, c, Section(school_id=1, session_id=3, name="Other")])
        self.db.flush()
        student.section_id = a.id
        self.db.add(ClassSectionMapping(**scope, class_id=student.class_id, section_id=b.id))
        self.db.commit()
        url = "/schools/student_fees/discount_report"
        options = self.client.get(f"{url}/filters", params=scope).json()
        self.assertEqual([item["name"] for item in options["sections"]], ["A", "B", "C"])
        self.assertEqual([item["value"] for item in options["student_statuses"]], ["active", "all", "left"])
        self.assertEqual([item["value"] for item in options["admission_types"]], ["all", "old", "new"])
        params = scope | {"class_id": student.class_id}
        filtered = self.client.get(f"{url}/filters", params=params).json()
        self.assertEqual([item["id"] for item in filtered["sections"]], [a.id, b.id])
        self.assertEqual(self.client.get(f"{url}/filters", params=scope | {"class_id": 999}).status_code, 404)
        for admission_type, expected in (("new", [student_id]), ("old", [])):
            result = self.client.get(f"{url}/student_suggestions", params=params | {
                "section_id": a.id, "admission_type": admission_type, "search": "4016",
            })
            self.assertEqual([item["student_id"] for item in result.json()["data"]], expected)

    def test_outstanding_cumulative_month_and_minimum(self):
        student = self.make_student(1, 1, "OUT-1")
        for month, paid in (("2025-01", 40), ("2025-02", 0), ("2025-03", 0)):
            self.db.add(StudentFee(
                school_id=1, academic_session_id=1, student_id=student, fee_month=month,
                total_amount=100, net_amount=100, paid_amount=paid, status="PARTIAL" if paid else "UNPAID",
            ))
        self.db.commit()
        url = "/schools/student_fees/outstanding_report"
        params = dict(school_id=1, session_id=1, fee_month="2025-02", fee_status="minimum_due")
        self.assertEqual(self.client.get(url, params=params).status_code, 422)
        params["minimum_due_amount"] = 160
        response = self.client.get(url, params=params)
        self.assertEqual(response.status_code, 200, response.text)
        report = response.json()
        self.assertEqual(report["total"], 1)
        self.assertEqual(report["summary"]["total_dues_amount"], "160.00")
        self.assertEqual(report["data"][0]["months"], ["2025-01", "2025-02"])
        self.assertEqual(report["data"][0]["amount_payable"], "160.00")
        self.assertEqual(self.client.get(url, params=params | {"fee_month": "2025-01"}).json()["total"], 0)
        self.assertEqual(self.client.get(url, params=params | {"fee_month": "2026-01"}).status_code, 422)

    def test_outstanding_by_head_across_calendar_years(self):
        from models.fee_head import FeeHead
        from models.session import Session
        from models.student_fee import StudentFeeHead

        student = self.make_student(1, 1, "OUT-2")
        session = self.db.get(Session, 1)
        session.start_date = date(2024, 4, 1)
        session.end_date = date(2025, 3, 31)
        heads = [FeeHead(school_id=1, session_id=1, student_type="all", fee_head_name=name)
                 for name in ("Tuition", "Transport")]
        self.db.add_all(heads)
        self.db.flush()
        for month in ("2024-04", "2024-12", "2025-01", "2025-02"):
            self.db.add(StudentFee(
                school_id=1, academic_session_id=1, student_id=student, fee_month=month,
                total_amount=150, net_amount=150, paid_amount=0, status="UNPAID",
                fee_heads=[StudentFeeHead(fee_head_id=head.id, amount=value, net_amount=value)
                           for head, value in zip(heads, (100, 50))],
            ))
        self.db.commit()
        url = "/schools/student_fees/outstanding_report"
        params = dict(school_id=1, session_id=1, fee_head_id=heads[0].id)
        result = self.client.get(url, params=params | {"fee_month": "2025-01"}).json()
        self.assertEqual(result["data"][0]["months"], ["2024-04", "2024-12", "2025-01"])
        self.assertEqual(result["summary"]["total_dues_amount"], "300.00")
        result = self.client.get(url, params=params | {"offset": 1}).json()
        self.assertEqual(result["data"], [])
        self.assertEqual(result["summary"]["total_dues_amount"], "400.00")
        self.assertEqual(result["summary"]["fee_heads"], [
            {"fee_head_id": heads[0].id, "fee_head_name": "Tuition", "due_amount": "400.00"},
        ])
        result = self.client.get(url, params={"school_id": 1, "session_id": 1, "fee_month": "Dec"}).json()
        self.assertEqual(result["data"][0]["fee_heads"], [
            {"fee_head_id": heads[1].id, "fee_head_name": "Transport", "due_amount": "100.00"},
            {"fee_head_id": heads[0].id, "fee_head_name": "Tuition", "due_amount": "200.00"},
        ])
        self.assertEqual(result["summary"]["fee_heads"], result["data"][0]["fee_heads"])
        self.assertEqual(result["data"][0]["amount_payable"], "300.00")
        for cutoff in ("Dec", "December", "dec", "2024-12"):
            with self.subTest(cutoff=cutoff):
                result = self.client.get(url, params=params | {"fee_month": cutoff}).json()
                self.assertEqual(result["data"][0]["fee_month"], "2024-12")
                self.assertEqual(result["data"][0]["months"], ["2024-04", "2024-12"])
                self.assertEqual(result["summary"]["total_dues_amount"], "200.00")

    def test_outstanding_minimum_due_december_form(self):
        student = self.make_student(1, 1, "OUT-3")
        for month in ("2025-04", "2025-12"):
            self.db.add(StudentFee(
                school_id=1, academic_session_id=1, student_id=student, fee_month=month,
                total_amount=2500, net_amount=2500, paid_amount=0, status="UNPAID",
            ))
        self.db.commit()
        url = "/schools/student_fees/outstanding_report"
        params = dict(school_id=1, session_id=1, fee_month="Dec")
        for status in ({"fee_status": "minimum_due"}, {"fee_status": "minimum_due_amount"}, {}):
            with self.subTest(status=status):
                response = self.client.get(url, params=params | status | {"minimum_due_amount": "5000"})
                self.assertEqual(response.status_code, 200, response.text)
                self.assertEqual(response.json()["data"][0]["amount_payable"], "5000.00")
                above = self.client.get(url, params=params | status | {"minimum_due_amount": "5000.01"})
                self.assertEqual(above.json()["total"], 0)

    def test_outstanding_minimum_without_month(self):
        student = self.make_student(1, 1, "OUT-4")
        for month in ("2025-01", "2025-12"):
            self.db.add(StudentFee(
                school_id=1, academic_session_id=1, student_id=student, fee_month=month,
                total_amount=250, net_amount=250, paid_amount=0, status="UNPAID",
            ))
        self.db.commit()
        url = (
            "/schools/student_fees/outstanding_report?school_id=1&session_id=1"
            "&admission_type=all&fee_status=minimum&student_type=active&offset=0&limit=50"
        )
        response = self.client.get(url + "&minimum_due_amount=500")
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(response.json()["data"][0]["amount_payable"], "500.00")
        self.assertEqual(self.client.get(url + "&minimum_due_amount=501").json()["total"], 0)
        self.assertEqual(self.client.get(url).status_code, 422)

    def test_outstanding_heads_include_unallocated_adjustments_and_carry_forward(self):
        from datetime import datetime
        from models.student_carry_forward import StudentCarryForward
        from models.student_fee_adjustment import StudentFeeAdjustment

        student = self.make_student(1, 1, "OUT-5")
        scope = dict(school_id=1, session_id=1, student_id=student)
        self.db.add(StudentFee(
            school_id=1, academic_session_id=1, student_id=student, fee_month="2025-01",
            total_amount=100, net_amount=100, paid_amount=0, status="UNPAID",
        ))
        carry = self.db.query(StudentCarryForward).filter_by(**scope).one()
        carry.amount, carry.paid_amount = 50, 20
        self.db.add(StudentFeeAdjustment(
            **scope, type="Discount", frequency="One Time", amount=15,
            date=date(2025, 1, 1), applied_at=datetime(2025, 1, 2), description="Monthly discount",
        ))
        self.db.commit()
        report = self.client.get("/schools/student_fees/outstanding_report", params=scope).json()
        row = report["data"][0]
        self.assertEqual({h["fee_head_name"]: h["due_amount"] for h in row["fee_heads"]}, {
            "Fee principal": "100.00", "Monthly discount": "-15.00", "Carry Forward": "30.00",
        })
        self.assertEqual(row["amount_payable"], "115.00")

    def test_outstanding_multiple_heads_and_section(self):
        from models.fee_head import FeeHead
        from models.student_fee import StudentFeeHead

        scope = dict(school_id=1, session_id=1)
        student = self.make_student(1, 1, "OUT-6")
        section = Section(**scope, name="B")
        heads = [FeeHead(**scope, student_type="all", fee_head_name=name)
                 for name in ("Tuition", "Transport", "Library")]
        self.db.add_all([section, *heads])
        self.db.flush()
        self.db.get(Student, student).section_id = section.id
        self.db.add(StudentFee(
            school_id=1, academic_session_id=1, student_id=student, fee_month="2025-01",
            total_amount=600, net_amount=600, paid_amount=0, status="UNPAID",
            fee_heads=[StudentFeeHead(fee_head_id=h.id, amount=v, net_amount=v)
                       for h, v in zip(heads, (300, 200, 100))],
        ))
        self.db.commit()
        url = "/schools/student_fees/outstanding_report"
        first, second = heads[0].id, heads[1].id
        for selection in ({"fee_head_id": [first, second]}, {"fee_head_ids": f"{first},{second},{first}"}):
            params = scope | selection | {"fee_status": "minimum", "minimum_due_amount": 500}
            response = self.client.get(url, params=params)
            self.assertEqual(response.status_code, 200, response.text)
            report = response.json()
            row = report["data"][0]
            self.assertEqual((row["class_name"], row["section_name"]), ("Test", "B"))
            self.assertEqual(row["amount_payable"], "500.00")
            self.assertEqual({h["fee_head_id"] for h in row["fee_heads"]}, {first, second})
            self.assertEqual(report["summary"]["fee_heads"], row["fee_heads"])
            self.assertEqual(report["summary"]["total_dues_amount"], "500.00")
            self.assertEqual(self.client.get(url, params=params | {"minimum_due_amount": 501}).json()["total"], 0)
        self.assertEqual(self.client.get(url, params=scope | {"fee_head_ids": "1,0"}).status_code, 422)

        payload = scope | {
            "fee_head_ids": [first, second], "fee_status": "minimum", "minimum_due_amount": 500,
            "fee_month": "Dec", "class_id": row["class_id"], "section_id": section.id,
            "student_id": student, "admission_type": "all", "student_type": "active", "offset": 0, "limit": 50,
        }
        response = self.client.post(url, json=payload)
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(response.json(), report)
        self.assertEqual(self.client.post(url, json=scope).json()["summary"]["total_dues_amount"], "600.00")
        self.assertEqual(self.client.post(url, json=payload | {"fee_head_ids": [0]}).status_code, 422)
        self.assertEqual(self.client.post(url, json=payload | {"session_id": 2}).status_code, 404)
        self.user.role = UserRole.ADMIN
        self.user.login_user_id = -1
        self.assertEqual(self.client.post(url, json=payload).status_code, 403)

    def test_dashboard_full_session_and_class_totals(self):
        from models.session import Session

        session = self.db.get(Session, 1)
        session.start_date = date(2025, 4, 1)
        session.end_date = date(2026, 3, 31)
        first = self.make_student(1, 1, "D-1")
        second = self.make_student(1, 1, "D-2")
        section = Section(school_id=1, session_id=1, name="B")
        self.db.add(section)
        self.db.flush()
        self.db.get(Student, first).section_id = section.id
        for student, month, amount, paid in (
            (first, "2025-04", 100, 40), (second, "2026-01", 300, 300),
            (first, "2026-02", 500, 0),
        ):
            self.db.add(StudentFee(
                school_id=1, academic_session_id=1, student_id=student, fee_month=month,
                total_amount=amount, net_amount=amount, paid_amount=paid + (10 if paid == 40 else 0),
                late_fee_amount=10 if paid == 40 else 0,
                status="PAID" if paid == amount else "PARTIAL" if paid else "UNPAID",
            ))
        for student, day, mode, status, amount in (
            (first, date(2025, 5, 1), "Cash", "PAID", 40),
            (second, date(2026, 1, 10), "Cheque", "PAID", 300),
            (first, date(2025, 5, 2), "Cheque", "PENDING", 70),
            (first, date(2025, 5, 3), "Cheque", "BOUNCED", 80),
            (first, date(2026, 3, 31), "Cash", "PAID", 90),
        ):
            self.db.add(StudentFeeReceipt(
                school_id=1, session_id=1, student_id=student, payment_date=day,
                payment_mode=mode, status=status, payment_amount=amount + (10 if amount == 40 else 0),
                payment_details={"late_fee_paid_amount": "10.00"} if amount == 40 else None,
            ))
        self.db.commit()

        def dashboard(endpoint):
            response = self.client.get(f"/schools/student_fees/{endpoint}", params={"school_id": 1, "session_id": 1})
            self.assertEqual(response.status_code, 200, response.text)
            return response.json()

        from unittest.mock import patch
        with patch("routers.session_fee_reports.datetime") as clock:
            clock.now.return_value.date.return_value = date(2025, 3, 31)
            future = dashboard("dashboard")
            self.assertEqual(future["summary"]["due_through_current_month"], "0.00")
            self.assertEqual(future["summary"]["upcoming_due_amount"], "560.00")
            self.assertEqual(future["summary"]["due_amount"], "0.00")
            self.assertEqual(future["months"], future["upcoming_months"])
            self.assertEqual(future["through_month"], "2026-03")
            self.assertEqual(len(future["upcoming_months"]), 12)
            clock.now.return_value.date.return_value = date(2025, 4, 1)
            self.assertEqual(dashboard("dashboard")["summary"]["due_through_current_month"], "0.00")
            from models.generation_settings import FeeGenerationSettings
            self.db.add(FeeGenerationSettings(
                school_id=1, session_id=1, generation_day=7, payment_due_day=10, late_fee_enabled=False,
            ))
            self.db.commit()
            clock.now.return_value.date.return_value = date(2025, 4, 10)
            deadline = dashboard("dashboard")
            self.assertEqual(deadline["summary"]["due_through_current_month"], "0.00")
            self.assertEqual(deadline["summary"]["due_amount"], "60.00")
            self.assertEqual(deadline["summary"]["upcoming_due_amount"], "560.00")
            self.assertEqual(deadline["upcoming_months"][0]["fee_month"], "2025-04")
            clock.now.return_value.date.return_value = date(2025, 4, 11)
            current = dashboard("dashboard")
            group = current["classes"][0]
            section_b = next(row for row in group["sections"] if row["section_name"] == "B")
            for totals in (current["summary"], group, section_b):
                self.assertEqual(totals["upcoming_due_amount"], "500.00")
                self.assertEqual(totals["due_through_current_month"], "60.00")
            self.assertEqual(current["summary"]["due_amount"], "60.00")
            self.assertEqual(group["due_amount"], "560.00")
            self.assertEqual(section_b["due_amount"], "560.00")
            self.assertEqual(section_b["collection_amount"], "40.00")
            self.assertEqual(group["collection_amount"], "340.00")
            self.assertEqual(current["summary"]["invoice_amount"], "900.00")
            self.assertEqual(current["through_month"], "2026-03")
            for row in (current, group, section_b):
                self.assertEqual(len(row["months"]), 12)
                self.assertEqual(row["months"][1:], row["upcoming_months"])
            clock.now.return_value.date.return_value = date(2025, 5, 5)
            may = dashboard("dashboard")
            self.assertEqual(may["through_month"], "2026-03")
            self.assertEqual(may["summary"]["collection_amount"], "340.00")
            self.assertEqual(may["upcoming_months"][0]["collection_amount"], "0.00")
            clock.now.return_value.date.return_value = date(2025, 12, 18)
            december = dashboard("dashboard")
            self.assertEqual([(m["fee_month"], m["due_amount"]) for m in december["upcoming_months"]],
                             [("2026-01", "0.00"), ("2026-02", "500.00"), ("2026-03", "0.00")])
            self.assertEqual(december["summary"]["upcoming_due_amount"], "500.00")
            self.assertEqual(december["summary"]["due_through_current_month"], "60.00")
            self.assertEqual(december["summary"]["due_amount"], "60.00")
            self.assertEqual(december["months"][-1]["fee_month"], "2026-03")
            clock.now.return_value.date.return_value = date(2026, 1, 15)
            january = dashboard("dashboard")
            self.assertEqual(january["through_month"], "2026-03")
            january_class = january["classes"][0]
            january_section = next(s for s in january_class["sections"] if s["section_name"] == "B")
            for row in (january, january_class, january_section):
                self.assertEqual([(m["fee_month"], m["due_amount"]) for m in row["upcoming_months"]],
                                 [("2026-02", "500.00"), ("2026-03", "0.00")])
            self.assertEqual(len(january["months"]), 12)
            self.assertEqual(january["summary"]["due_amount"], "60.00")
            self.assertEqual(january["summary"]["collection_amount"], "340.00")
            clock.now.return_value.date.return_value = date(2026, 2, 1)
            february = dashboard("dashboard")
            self.assertEqual(february["summary"]["due_amount"], "560.00")
            self.assertEqual(february["months"], december["months"])
            self.assertEqual(february["upcoming_months"], january["upcoming_months"])
            clock.now.return_value.date.return_value = date(2026, 4, 1)
            data = dashboard("dashboard")
            self.assertEqual(dashboard("overview"), data)
        self.assertEqual(data["summary"], {
            "fee_head_due_amount": "560.00", "carry_forward_due_amount": "0.00", "penalty_due_amount": "0.00",
            "due_through_current_month": "560.00", "upcoming_due_amount": "0.00",
            "student_count": 2, "invoice_amount": "900.00", "collection_amount": "340.00",
            "applied_amount": "340.00", "due_amount": "560.00", "collection_percentage": "37.78", "due_percentage": "62.22",
        })
        self.assertEqual(data["upcoming_months"], [])
        self.assertEqual(len(data["months"]), 12)
        self.assertEqual(data["months"][0]["due_percentage"], "60.00")
        self.assertEqual(data["months"][1]["due_percentage"], "0.00")
        self.assertEqual(data["through_month"], "2026-03")
        self.assertEqual(data["months"][-1]["fee_month"], "2026-03")
        self.assertEqual(data["months"][-2]["due_amount"], "500.00")
        self.assertEqual(data["months"][-2]["collection_amount"], "0.00")
        self.assertEqual(data["classes"][0]["class_name"], "Test")
        self.assertEqual(data["classes"][0]["collection_amount"], "340.00")
        self.assertEqual({s["section_name"]: s["due_amount"] for s in data["classes"][0]["sections"]},
                         {"B": "560.00", None: "0.00"})
        self.assertEqual(data["months"][-1]["collection_amount"], "0.00")
        school_class = data["classes"][0]
        self.assertEqual(school_class["months"], data["months"])
        sections = {s["section_name"]: s["months"] for s in school_class["sections"]}
        self.assertEqual(sections["B"][0]["collection_percentage"], "40.00")
        self.assertEqual(sections["B"][0]["applied_amount"], "40.00")
        self.assertEqual(sections["B"][0]["collection_amount"], "40.00")
        self.assertEqual(sections["B"][1]["collection_percentage"], "0.00")
        self.assertEqual(sections["B"][1]["collection_amount"], "0.00")
        self.assertEqual(sections["B"][-1]["collection_amount"], "0.00")
        self.assertEqual(sections["B"][-1]["invoice_amount"], "0.00")
        self.assertEqual(sections[None][9]["collection_amount"], "300.00")
        from decimal import Decimal
        for index, month in enumerate(school_class["months"]):
            for rows in sections.values():
                self.assertEqual(rows[index]["fee_month"], month["fee_month"])
            for field in ("invoice_amount", "collection_amount", "due_amount"):
                self.assertEqual(sum(Decimal(rows[index][field]) for rows in sections.values()), Decimal(month[field]))

    def test_overdue_day_clamps_to_february_end(self):
        from types import SimpleNamespace
        from routers.session_fee_reports import overdue_months

        session = SimpleNamespace(start_date=date(2026, 1, 1))
        settings = SimpleNamespace(payment_due_day=31, generation_day=7)
        months = ["2026-02"]
        self.assertEqual(overdue_months(months, session, settings, date(2026, 2, 28)), set())
        self.assertEqual(overdue_months(months, session, settings, date(2026, 3, 1)), {"2026-02"})

    def test_dashboard_due_breakdown(self):
        from decimal import Decimal
        from types import SimpleNamespace
        from routers.session_fee_reports import DashboardGroup

        group = DashboardGroup(["2026-04", "2026-05"])
        group.add(SimpleNamespace(
            fee_month="2026-04", late_fee_paid_amount=Decimal("0"), payable_amount=Decimal("200"), due_amount=Decimal("140"), paid_amount=Decimal("60"),
            carry_forward=SimpleNamespace(due_amount=Decimal("30")), penalty_due_amount=Decimal("10"),
        ))
        group.add(SimpleNamespace(
            fee_month="2026-05", late_fee_paid_amount=Decimal("0"), payable_amount=Decimal("100"), due_amount=Decimal("55"), paid_amount=Decimal("45"),
            carry_forward=None, penalty_due_amount=Decimal("5"),
        ))
        april, may = group.month_lists()["months"]
        for row, principal, carry, penalty in ((april, 100, 30, 10), (may, 50, 0, 5), (group.summary(), 150, 30, 15)):
            self.assertEqual(row["fee_head_due_amount"], principal)
            self.assertEqual(row["carry_forward_due_amount"], carry)
            self.assertEqual(row["penalty_due_amount"], penalty)
            self.assertEqual(row["due_amount"], principal + carry + penalty)

    def test_dashboard_half_paid_month_without_same_month_receipt(self):
        student = self.make_student(1, 1, "HALF-PAID")
        self.db.add(StudentFee(
            school_id=1, academic_session_id=1, student_id=student, fee_month="2025-02",
            total_amount=5200, net_amount=5200, paid_amount=2600, status="PARTIAL",
        ))
        self.db.commit()
        response = self.client.get("/schools/student_fees/dashboard", params={"school_id": 1, "session_id": 1})
        self.assertEqual(response.status_code, 200, response.text)
        data = response.json()
        for group in (data, data["classes"][0], data["classes"][0]["sections"][0]):
            row = next(month for month in group["months"] if month["fee_month"] == "2025-02")
            self.assertEqual(row["collection_percentage"], "50.00")
            for key in ("paid_amount", "collection_amount", "applied_amount"):
                self.assertEqual(row[key], "2600.00")

    def test_dashboard_percentage_by_paid_fee_month(self):
        from decimal import Decimal
        from routers.session_fee_reports import DashboardTotals

        for invoice, paid in ((11200, 5600), (5200, 2600)):
            result = DashboardTotals(Decimal(invoice), Decimal(paid), Decimal(invoice - paid)).amounts()
            self.assertEqual(result["collection_amount"], paid)
            self.assertEqual(result["collection_percentage"], 50)
            self.assertEqual(result["due_percentage"], 50)
