import hmac
import json
import unittest
from datetime import date, datetime, timedelta
from decimal import Decimal
from unittest.mock import patch

import catalog_setup
import test_sessions
import test_student_carry_forwards
from models.class_section import SchoolClass, Section
from models.fee_head import FeeHead
from models.generation_settings import FeeGenerationSettings
from models.student import Student
from models.student_carry_forward import StudentCarryForward
from models.student_fee import StudentFee, StudentFeeHead, StudentFeeReceipt, StudentFeeRazorpayOrder
from routers.razorpay_payments import RazorpayClient
from utils.dates import payment_timezone


class RazorpayPaymentTests(unittest.TestCase):
    setUp = catalog_setup.setUp
    tearDown = test_sessions.SessionTests.tearDown
    make_student = test_student_carry_forwards.StudentCarryForwardBulkTests.make_student

    def test_only_a_verified_capture_posts_the_stored_allocation_once(self):
        student_id = self.make_student(1, 1, '001')
        carry = self.db.query(StudentCarryForward).filter_by(student_id=student_id).one()
        carry.amount = Decimal('20')
        self.db.add(FeeGenerationSettings(
            school_id=1, session_id=1, generation_day=1, payment_due_day=9,
            late_fee_enabled=True, late_fee_type='monthly', late_fee_amount=Decimal('5.50'), min_due_amount=1,
        ))
        self.db.add(StudentFee(
            school_id=1, academic_session_id=1, student_id=student_id, fee_month='2025-01',
            total_amount=100, net_amount=100, paid_amount=0, status='UNPAID',
            fee_heads=[StudentFeeHead(
                fee_head=FeeHead(school_id=1, session_id=1, fee_head_name='Tuition', student_type='New'),
                amount=100, net_amount=100, paid_amount=0,
            )],
        ))
        self.db.commit()

        base = '/schools/student_fees'
        url = f'{base}/razorpay'
        scope = {'school_id': 1, 'session_id': 1}
        payload = {'student_id': student_id, 'source': 'app', 'months': [
            {'fee_month': '2025-01', 'payment_amount': '120.00', 'late_fee_payment_amount': '5.50'},
        ]}
        payment = {'id': 'pay_example', 'order_id': 'order_example', 'currency': 'INR', 'amount': 12550}
        signature = hmac.new(b'checkout-secret', b'order_example|pay_example', 'sha256').hexdigest()
        callback = {'razorpay_order_id': 'order_example', 'razorpay_payment_id': 'pay_example',
                    'razorpay_signature': signature}
        keys = {'RAZORPAY_KEY_ID': 'rzp_test_example', 'RAZORPAY_KEY_SECRET': 'checkout-secret',
                'RAZORPAY_WEBHOOK_SECRET': 'webhook-secret'}

        with patch.dict('os.environ', keys), patch.object(RazorpayClient, 'request') as gateway:
            gateway.return_value = {'id': 'order_web', 'currency': 'INR', 'amount': 12550}
            web = self.client.post(f'{url}/orders', params=scope, json={
                'student_id': student_id, 'months': payload['months'],
            })
            self.assertEqual(web.status_code, 201, web.text)
            self.assertEqual(self.db.query(StudentFeeRazorpayOrder).one().source, 'web')
            gateway.return_value = {'id': 'order_mobile', 'currency': 'INR', 'amount': 12550}
            mobile = self.client.post(f'{url}/orders', params=scope, json={
                'student_id': student_id, 'months': payload['months'], 'payment_source': 'App',
            })
            self.assertEqual(mobile.status_code, 201, mobile.text)
            stored = self.db.query(StudentFeeRazorpayOrder).filter_by(razorpay_order_id='order_mobile').one()
            self.assertEqual(stored.source, 'app')
            gateway.return_value = {'id': 'order_example', 'currency': 'INR', 'amount': 12550}
            order = self.client.post(f'{url}/orders', params=scope, json=payload)
            self.assertEqual(order.status_code, 201, order.text)
            self.assertEqual(order.json(), {'status': 'success', 'data': {
                'order_id': 'order_example', 'amount': 12550, 'currency': 'INR', 'key_id': 'rzp_test_example',
            }})
            self.assertEqual(gateway.call_args.args[2]['amount'], 12550)

            rejected = self.client.post(f'{url}/verify', params=scope, json=callback | {'razorpay_signature': '0' * 64})
            self.assertEqual(rejected.status_code, 400, rejected.text)
            gateway.return_value = payment | {'status': 'authorized'}
            pending = self.client.post(f'{url}/verify', params=scope, json=callback)
            self.assertEqual(pending.status_code, 409, pending.text)
            unpaid = self.client.get(base, params=scope | {'student_id': student_id}).json()['data'][0]
            self.assertEqual(unpaid['paid_amount'], '0.00')
            self.assertEqual(carry.paid_amount, Decimal('0'))

            for amount, expected_status in ((12560, 409), (12550, 204), (12550, 204)):
                body = json.dumps({
                    'event': 'payment.captured',
                    'payload': {'payment': {'entity': payment | {'amount': amount, 'status': 'captured'}}},
                }).encode()
                webhook_signature = hmac.new(b'webhook-secret', body, 'sha256').hexdigest()
                delivered = self.client.post(f'{url}/webhook', content=body, headers={
                    'X-Razorpay-Signature': webhook_signature, 'Content-Type': 'application/json',
                })
                self.assertEqual(delivered.status_code, expected_status, delivered.text)
            verified = self.client.post(f'{url}/verify', params=scope, json=callback)
            self.assertEqual(verified.status_code, 200, verified.text)
            self.assertEqual(verified.json(), {'status': 'success', 'data': {
                'payment_status': 'captured', 'razorpay_order_id': 'order_example',
                'razorpay_payment_id': 'pay_example',
                'receipt_number': 'First/00001',
            }})

        paid = self.client.get(base, params=scope | {'student_id': student_id}).json()['data'][0]
        self.assertEqual(carry.paid_amount, Decimal('20'))
        self.assertEqual((paid['paid_amount'], paid['due_amount'], paid['payment_mode']), ('125.50', '0.00', 'Razorpay'))
        self.assertEqual(paid['fee_head_paid_amount'], '100.00')
        self.assertEqual(paid['receipt_number'], 'First/00001')
        balance = self.client.get('/schools/fee_payments', params=scope | {'student_id': student_id}).json()['data'][0]
        self.assertEqual(balance['late_fee_paid_amount'], '5.50')

        receipt = self.db.query(StudentFeeReceipt).one()
        self.assertEqual(receipt.source, 'app')
        monthly = self.client.get(f'{base}/receipts', params=scope | {'student_id': student_id})
        self.assertEqual(monthly.json()['data'][0]['source'], 'app')
        receipt_date = receipt.payment_date.isoformat()
        payments = self.client.get(f'{base}/payment_list', params=scope | {
            'start_date': receipt_date, 'end_date': receipt_date, 'source': 'app',
        })
        self.assertEqual(payments.status_code, 200, payments.text)
        self.assertEqual(payments.json()['data'][0]['receipt_id'], receipt.id)
        self.assertEqual(payments.json()['data'][0]['source'], 'app')
        history = self.client.get(f'{base}/payment_history', params=scope | {'student_id': student_id})
        self.assertEqual(history.json()['data'][0]['source'], 'app')
        self.assertEqual(payments.json()['summary']['online']['amount'], '125.50')

    def test_payment_list_summarizes_all_matching_receipts_before_pagination(self):
        student_id = self.make_student(1, 1, '001')
        other_student_id = self.make_student(2, 2, '002')
        payment_day = date(2025, 1, 15)
        for number, school, session, student, day, mode, amount, source in (
            ('1', 1, 1, student_id, payment_day, 'Cash', 75, None),
            ('2', 1, 1, student_id, payment_day, 'Razorpay', 25, 'web'),
            ('3', 1, 1, student_id, date(2025, 1, 16), 'Cheque', 90, None),
            ('4', 2, 2, other_student_id, payment_day, 'Cash', 90, None),
        ):
            self.db.add(StudentFeeReceipt(
                school_id=school, session_id=session, student_id=student,
                receipt_number=number, payment_date=day, payment_mode=mode,
                payment_amount=amount, source=source, payment_details={'description': 'Paid'},
            ))
        self.db.commit()

        url = '/schools/student_fees/payment_list'
        params = {'school_id': 1, 'session_id': 1, 'start_date': payment_day.isoformat(),
                  'end_date': payment_day.isoformat(), 'limit': 1}
        response = self.client.get(url, params=params)
        self.assertEqual(response.status_code, 200, response.text)
        result = response.json()
        self.assertEqual(result['total'], 2)
        self.assertEqual(result['summary']['total_amount'], '100.00')
        self.assertNotIn('cheque_payment_list', result['summary'])
        self.assertEqual(result['summary']['cheque']['amount'], '0.00')
        combined = self.client.get(url, params=params | {'end_date': '2025-01-16', 'offset': 1}).json()
        self.assertEqual(combined['summary']['cheque']['amount'], '90.00')
        self.assertEqual(combined['data'][0]['receipt_number'], '2')
        self.assertEqual(result['summary']['cash'], {'amount': '75.00', 'percentage': '75.00'})
        self.assertEqual(result['summary']['online'], {'amount': '25.00', 'percentage': '25.00'})
        self.assertEqual(len(result['data']), 1)
        row = result['data'][0]
        self.assertEqual((row['receipt_number'], row['notes'], row['student_name'], row['class_name']),
                         ('2', 'Paid', 'Student', 'Test'))

        history = self.client.get('/schools/student_fees/payment_history', params={
            'school_id': 1, 'session_id': 1, 'student_id': student_id,
        })
        self.assertEqual([row['source'] for row in history.json()['data']], ['cashier', 'web', 'cashier'])
        cashier = self.client.get(url, params=params | {'source': 'cashier'}).json()
        self.assertEqual(cashier['total'], 1)
        self.assertEqual(cashier['data'][0]['receipt_number'], '1')
        self.assertEqual(cashier['summary']['total_amount'], '75.00')
        empty = self.client.get(url, params=params | {'source': 'app'}).json()
        self.assertEqual(empty['data'], [])
        self.assertEqual(empty['summary']['total_amount'], '0.00')
        self.assertEqual(self.client.get(url, params=params | {'end_date': '2025-01-14'}).status_code, 422)

    def test_payment_list_filters_receipts_and_summary_by_class_and_section(self):
        first_id = self.make_student(1, 1, '001')
        second_id = self.make_student(1, 1, '002')
        third_id = self.make_student(1, 1, '003')
        second_class = SchoolClass(school_id=1, session_id=1, name='Second', class_order=2)
        sections = [
            Section(school_id=1, session_id=1, name='A'),
            Section(school_id=1, session_id=1, name='B'),
        ]
        self.db.add_all([second_class, *sections])
        self.db.flush()
        first, second, third = [self.db.get(Student, student_id) for student_id in (first_id, second_id, third_id)]
        third.class_id = second_class.id
        first.section_id = third.section_id = sections[0].id
        second.section_id = sections[1].id
        day = date(2025, 1, 15)
        for student_id, amount in ((first_id, 10), (second_id, 20), (third_id, 40)):
            self.db.add(StudentFeeReceipt(
                school_id=1, session_id=1, student_id=student_id, receipt_number=str(student_id),
                payment_date=day, payment_mode='Cash', payment_amount=amount,
            ))
        self.db.commit()

        url = '/schools/student_fees/payment_list'
        params = {'school_id': 1, 'session_id': 1, 'start_date': day.isoformat(), 'end_date': day.isoformat()}
        for filters, student_ids, amount in (
            ({'class_id': first.class_id}, {first_id, second_id}, '30.00'),
            ({'section_id': first.section_id}, {first_id, third_id}, '50.00'),
            ({'class_id': first.class_id, 'section_id': first.section_id}, {first_id}, '10.00'),
        ):
            with self.subTest(filters=filters):
                response = self.client.get(url, params=params | filters)
                self.assertEqual(response.status_code, 200, response.text)
                result = response.json()
                self.assertEqual(result['total'], len(student_ids))
                self.assertEqual({row['student_id'] for row in result['data']}, student_ids)
                self.assertEqual(result['summary']['total_amount'], amount)
                for row in result['data']:
                    self.assertEqual(row['class_name'], 'Second' if row['student_id'] == third_id else 'Test')
                    self.assertEqual(row['section_name'], 'B' if row['student_id'] == second_id else 'A')

        second.section_id = None
        self.db.commit()
        result = self.client.get(url, params=params).json()
        self.assertEqual(result['total'], 3)
        self.assertIsNone(next(row['section_name'] for row in result['data'] if row['student_id'] == second_id))

    def test_payment_list_defaults_to_today_without_dates(self):
        student_id = self.make_student(1, 1, '001')
        today = datetime.now(payment_timezone()).date()
        yesterday = today - timedelta(days=1)
        for day, amount in ((today, 25), (yesterday, 75)):
            self.db.add(StudentFeeReceipt(
                school_id=1, session_id=1, student_id=student_id, receipt_number=day.isoformat(),
                payment_date=day, payment_mode='Cash', payment_amount=amount,
            ))
        self.db.commit()

        url = '/schools/student_fees/payment_list'
        scope = {'school_id': 1, 'session_id': 1}
        for dates, expected_day, expected_amount in (
            ({}, today, '25.00'),
            ({'start_date': yesterday.isoformat()}, yesterday, '75.00'),
            ({'end_date': yesterday.isoformat()}, yesterday, '75.00'),
        ):
            with self.subTest(dates=dates):
                response = self.client.get(url, params=scope | dates)
                self.assertEqual(response.status_code, 200, response.text)
                result = response.json()
                self.assertEqual(result['total'], 1)
                self.assertEqual(result['data'][0]['payment_date'], expected_day.isoformat())
                self.assertEqual(result['summary']['total_amount'], expected_amount)
