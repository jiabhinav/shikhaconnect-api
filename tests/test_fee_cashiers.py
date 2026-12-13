import unittest
from datetime import date

import test_student_carry_forwards
from models.student_fee import StudentFeeReceipt

import catalog_setup
import test_sessions
from models.school_mapping import SchoolMapping, SchoolMappingStatus
from models.staff import Staff
from models.user import LoginUser, UserRole, UserStatus


class CashierTests(unittest.TestCase):
    setUp = catalog_setup.setUp
    tearDown = test_sessions.SessionTests.tearDown
    path = "/schools/student_fees/cashier_list?school_id=1"

    make_student = test_student_carry_forwards.StudentCarryForwardBulkTests.make_student

    def test_all_cashiers_across_dates(self):
        student_id = self.make_student(1, 1, "001")
        for day, source in enumerate(("cashier", "web", "app", "cashier"), 1):
            self.db.add(StudentFeeReceipt(school_id=1, session_id=1, student_id=student_id,
                receipt_number=str(day), payment_date=date(2025, 2, day), payment_mode="Cash",
                payment_amount=day * 10, source=source, collected_by=f"Collector {day}"))
        self.db.commit()
        url = "/schools/student_fees/payment_list"
        params = dict(school_id=1, session_id=1, source="cashier")
        page = self.client.get(url, params=params).json()
        self.assertEqual([r["receipt_number"] for r in page["data"]], ["4", "1"])
        self.assertEqual(page["summary"]["total_amount"], "50.00")
        filtered = self.client.get(url, params={**params, "start_date": "2025-02-01"}).json()
        self.assertEqual(filtered["total"], 1)
        self.assertEqual(filtered["summary"]["total_amount"], "10.00")

    def test_cashier_totals_and_pagination(self):
        student_id = self.make_student(1, 1, "001")
        self.db.add(SchoolMapping(school_id=1, user_id=1, status=SchoolMappingStatus.ACTIVE))
        for i, (name, amount, source) in enumerate([
            ("Test Admin", 50, None), (" test ", 25, None), ("Another", 60, None), ("Test Admin", 10, "web"),
        ]):
            self.db.add(StudentFeeReceipt(school_id=1, session_id=1, student_id=student_id,
                receipt_number=str(i), payment_date=date(2025, 1, 15), payment_mode="Cash",
                payment_amount=amount, collected_by=name, source=source))
        self.db.commit()
        params = dict(school_id=1, session_id=1, source="cashier", start_date="2025-01-15", limit=1, cashier_id=1)
        url = "/schools/student_fees/payment_list"
        for offset in (0, 1):
            response = self.client.get(url, params={**params, "offset": offset})
            self.assertEqual(response.status_code, 200, response.text)
            page = response.json()
            self.assertEqual(page["total"], 2)
            self.assertEqual(page["summary"]["total_amount"], "75.00")
            self.assertEqual(page["summary"]["cash"]["amount"], "75.00")
            self.assertEqual([row["receipt_number"] for row in page["data"]], [str(1 - offset)])
        self.assertEqual(self.client.get(url, params={**params, "cashier_id": 999}).status_code, 422)

    def test_school_cashiers(self):
        for i, role in enumerate([UserRole.ADMIN, UserRole.SUB_ADMIN, "Office Staff", "Teacher",
                                  UserRole.ADMIN, UserRole.SUPER_ADMIN, UserRole.SUB_ADMIN], 2):
            self.db.add(LoginUser(id=i, role=role, first_name=f"Person{i}", last_name="Test",
                                  email=f"{i}@example.org", mobile=str(i),
                                  status=UserStatus.INACTIVE if i == 6 else UserStatus.ACTIVE))
        self.db.flush()
        for i in (2, 3, 4, 6, 7, 8):
            self.db.add(SchoolMapping(school_id=1, user_id=i, status=(
                SchoolMappingStatus.DEACTIVE if i == 8 else SchoolMappingStatus.ACTIVE)))
        self.db.add_all([Staff(school_id=1, login_user_id=4), Staff(school_id=2, login_user_id=5)])
        self.db.commit()
        self.user.role = UserRole.ADMIN
        self.user.login_user_id = 2
        result = self.client.get(self.path)
        self.assertEqual(result.status_code, 200, result.text)
        self.assertEqual(result.json(), {"status": "success", "data": [
            {"user_id": 2, "name": "Person2 Test", "role": "Admin"},
            {"user_id": 3, "name": "Person3 Test", "role": "Sub Admin"},
            {"user_id": 4, "name": "Person4 Test", "role": "Staff"},
        ]})

    def test_school_required_without_session(self):
        self.assertEqual(self.client.get("/schools/student_fees/cashier_list").status_code, 422)
        self.assertEqual(self.client.get("/schools/student_fees/cashier_list?school_id=999").status_code, 404)

    def test_unassigned_admin_denied(self):
        self.user.role = UserRole.ADMIN
        self.user.login_user_id = 1
        self.assertEqual(self.client.get(self.path).status_code, 403)
