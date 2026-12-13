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
