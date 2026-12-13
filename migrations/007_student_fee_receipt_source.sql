-- PostgreSQL. Match the receipt currently displayed on each monthly fee row.
ALTER TABLE student_fees ADD COLUMN IF NOT EXISTS source VARCHAR(10);

UPDATE student_fees AS fee
SET source = COALESCE((
    SELECT CASE WHEN r.payment_mode = 'Cash' THEN 'cashier' ELSE r.source END
    FROM student_fee_receipts AS r
    WHERE r.school_id = fee.school_id
      AND r.session_id = fee.academic_session_id
      AND r.student_id = fee.student_id
      AND r.receipt_number = fee.receipt_number
    ORDER BY (r.payment_at = fee.payment_date) DESC NULLS LAST, r.id DESC
    LIMIT 1
), CASE WHEN fee.payment_mode IS NOT NULL AND fee.payment_mode <> 'Razorpay' THEN 'cashier' END)
WHERE fee.receipt_number IS NOT NULL AND fee.source IS NULL;
