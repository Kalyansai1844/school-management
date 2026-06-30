# AI School Assistant: Demo Scenarios

This document outlines 30 realistic business questions that the AI School Assistant is capable of answering, categorized by business domain. These scenarios demonstrate the system's ability to translate natural language into complex SQL queries to drive actionable business value.

## 1. Fees & Revenue

**Scenario 1: Total Outstanding Fees**
*   **Question**: What is the total amount of outstanding fees across all branches?
*   **Expected SQL**: `SELECT SUM(balance_amount) AS total_outstanding FROM student_fees WHERE status IN ('Pending', 'Partial')`
*   **Expected Output**: `{"total_outstanding": 1250000.00}`
*   **Business Value**: Instantly grasp the total cash flow deficit without running complex accounting reports.

**Scenario 2: Delinquent Students**
*   **Question**: List students who have an outstanding balance greater than $5,000.
*   **Expected SQL**: `SELECT s.first_name, s.last_name, sf.balance_amount FROM students s JOIN student_fees sf ON s.student_id = sf.student_id WHERE sf.balance_amount > 5000 AND sf.status IN ('Pending', 'Partial')`
*   **Expected Output**: `[{"first_name": "John", "last_name": "Doe", "balance_amount": 5500.00}, ...]`
*   **Business Value**: Identify high-risk accounts for targeted follow-up by the finance team.

**Scenario 3: Monthly Collections**
*   **Question**: Show the total fee collections for this month.
*   **Expected SQL**: `SELECT SUM(total_amount) AS monthly_collection FROM fee_receipts WHERE MONTH(payment_date) = MONTH(CURRENT_DATE()) AND YEAR(payment_date) = YEAR(CURRENT_DATE())`
*   **Expected Output**: `{"monthly_collection": 450000.00}`
*   **Business Value**: Track real-time revenue performance against monthly financial targets.

**Scenario 4: Top Paying Branches**
*   **Question**: Which branch collected the most fees this year?
*   **Expected SQL**: `SELECT ms.school_name, SUM(fr.total_amount) AS total_collected FROM fee_receipts fr JOIN master_schools ms ON fr.school_id = ms.id WHERE YEAR(fr.payment_date) = YEAR(CURRENT_DATE()) GROUP BY ms.id, ms.school_name ORDER BY total_collected DESC LIMIT 1`
*   **Expected Output**: `{"school_name": "Downtown Campus", "total_collected": 2100000.00}`
*   **Business Value**: Compare branch performance and allocate resources or bonuses accordingly.

**Scenario 5: Fee Structure Comparison**
*   **Question**: What is the annual tuition fee for Class 10?
*   **Expected SQL**: `SELECT fs.amount FROM fee_structures fs JOIN fee_heads fh ON fs.fee_head_id = fh.fee_head_id JOIN classes c ON fs.class_id = c.class_id WHERE c.class_name = 'Class 10' AND fh.head_name = 'Tuition Fee'`
*   **Expected Output**: `{"amount": 12000.00}`
*   **Business Value**: Quickly verify pricing models for parent inquiries.

## 2. Admissions Pipeline

**Scenario 6: Pending Admissions**
*   **Question**: How many admissions are currently in the 'Submitted' status?
*   **Expected SQL**: `SELECT COUNT(*) AS pending_admissions FROM admissions WHERE status = 'Submitted'`
*   **Expected Output**: `{"pending_admissions": 45}`
*   **Business Value**: Gauge the immediate backlog for the admissions team.

**Scenario 7: Admission Funnel**
*   **Question**: Breakdown the admission count by status.
*   **Expected SQL**: `SELECT status, COUNT(*) AS count FROM admissions GROUP BY status`
*   **Expected Output**: `[{"status": "Submitted", "count": 45}, {"status": "Approved", "count": 120}, ...]`
*   **Business Value**: Understand pipeline health and identify bottlenecks (e.g., too many in "Payment Pending").

**Scenario 8: Recent Approvals**
*   **Question**: Who are the latest 5 students to be approved for admission?
*   **Expected SQL**: `SELECT student_name, admission_date FROM admissions WHERE status = 'Approved' ORDER BY admission_date DESC LIMIT 5`
*   **Expected Output**: `[{"student_name": "Alice Smith", "admission_date": "2026-06-25"}, ...]`
*   **Business Value**: Monitor daily wins and trigger onboarding workflows.

**Scenario 9: Missing Documents**
*   **Question**: How many admissions are rejected due to missing documents?
*   **Expected SQL**: `SELECT COUNT(*) AS rejected_admissions FROM admissions WHERE status = 'Rejected' AND remarks LIKE '%document%'`
*   **Expected Output**: `{"rejected_admissions": 12}`
*   **Business Value**: Identify process improvements to help parents submit correct documentation.

**Scenario 10: School-Specific Admissions**
*   **Question**: Show the number of approved admissions for the Uptown branch.
*   **Expected SQL**: `SELECT COUNT(*) FROM admissions a JOIN master_schools ms ON a.school_id = ms.id WHERE ms.school_name = 'Uptown' AND a.status = 'Approved'`
*   **Expected Output**: `{"COUNT(*)": 85}`
*   **Business Value**: Track growth metrics for specific physical locations.

## 3. Student Enrollment & Demographics

**Scenario 11: Total Active Enrollment**
*   **Question**: What is the total number of active students currently enrolled?
*   **Expected SQL**: `SELECT COUNT(*) AS active_students FROM student_enrollments WHERE status = 'Active'`
*   **Expected Output**: `{"active_students": 1450}`
*   **Business Value**: Provides the foundational metric for school operations and capacity planning.

**Scenario 12: Class Size**
*   **Question**: How many students are in Class 5?
*   **Expected SQL**: `SELECT COUNT(*) AS student_count FROM student_enrollments se JOIN classes c ON se.class_id = c.class_id WHERE c.class_name = 'Class 5' AND se.status = 'Active'`
*   **Expected Output**: `{"student_count": 110}`
*   **Business Value**: Assess grade-level distributions to plan teacher assignments.

**Scenario 13: Section Breakdown**
*   **Question**: Show the student count for each section in Class 10.
*   **Expected SQL**: `SELECT sec.section_name, COUNT(se.enrollment_id) AS student_count FROM student_enrollments se JOIN classes c ON se.class_id = c.class_id JOIN sections sec ON se.section_id = sec.section_id WHERE c.class_name = 'Class 10' AND se.status = 'Active' GROUP BY sec.section_id, sec.section_name`
*   **Expected Output**: `[{"section_name": "A", "student_count": 30}, {"section_name": "B", "student_count": 28}]`
*   **Business Value**: Ensure balanced class sizes across different sections.

**Scenario 14: Gender Ratio**
*   **Question**: What is the gender breakdown of active students?
*   **Expected SQL**: `SELECT gender, COUNT(*) AS count FROM students s JOIN student_enrollments se ON s.student_id = se.student_id WHERE se.status = 'Active' GROUP BY gender`
*   **Expected Output**: `[{"gender": "Male", "count": 700}, {"gender": "Female", "count": 750}]`
*   **Business Value**: Monitor diversity metrics and fulfill compliance reporting.

**Scenario 15: Dropped Students**
*   **Question**: How many students dropped out this year?
*   **Expected SQL**: `SELECT COUNT(*) AS dropouts FROM student_enrollments se JOIN academic_years ay ON se.academic_year_id = ay.academic_year_id WHERE se.status = 'Dropped' AND ay.is_active = 1`
*   **Expected Output**: `{"dropouts": 15}`
*   **Business Value**: Track retention rates and investigate reasons for attrition.

## 4. Vacancies & Capacity

**Scenario 16: Total Vacancies**
*   **Question**: How many open seats do we have across the entire school?
*   **Expected SQL**: `SELECT SUM(c.seats) - (SELECT COUNT(*) FROM student_enrollments WHERE status = 'Active') AS total_vacancies FROM classes c`
*   **Expected Output**: `{"total_vacancies": 150}`
*   **Business Value**: Understand overall capacity utilization and revenue potential.

**Scenario 17: Class-Specific Vacancies**
*   **Question**: How many vacancies are left in Class 1?
*   **Expected SQL**: `SELECT c.seats - COUNT(se.enrollment_id) AS vacancies FROM classes c LEFT JOIN student_enrollments se ON c.class_id = se.class_id AND se.status = 'Active' WHERE c.class_name = 'Class 1' GROUP BY c.class_id, c.seats`
*   **Expected Output**: `{"vacancies": 12}`
*   **Business Value**: Direct marketing efforts towards grades with low enrollment.

**Scenario 18: Full Classes**
*   **Question**: Which classes have no vacancies?
*   **Expected SQL**: `SELECT c.class_name FROM classes c LEFT JOIN student_enrollments se ON c.class_id = se.class_id AND se.status = 'Active' GROUP BY c.class_id, c.class_name, c.seats HAVING COUNT(se.enrollment_id) >= c.seats`
*   **Expected Output**: `[{"class_name": "Class 3"}, {"class_name": "Class 8"}]`
*   **Business Value**: Close admissions for at-capacity grades to prevent over-enrollment.

**Scenario 19: Highest Availability**
*   **Question**: Which class has the most available seats?
*   **Expected SQL**: `SELECT c.class_name, c.seats - COUNT(se.enrollment_id) AS vacancies FROM classes c LEFT JOIN student_enrollments se ON c.class_id = se.class_id AND se.status = 'Active' GROUP BY c.class_id, c.class_name, c.seats ORDER BY vacancies DESC LIMIT 1`
*   **Expected Output**: `{"class_name": "Class 11", "vacancies": 45}`
*   **Business Value**: Strategize discounting or targeted campaigns for empty classes.

**Scenario 20: Section Capacity**
*   **Question**: Are there any seats left in Class 10 Section A?
*   **Expected SQL**: `SELECT sec.capacity - COUNT(se.enrollment_id) AS vacancies FROM sections sec JOIN classes c ON sec.class_id = c.class_id LEFT JOIN student_enrollments se ON sec.section_id = se.section_id AND se.status = 'Active' WHERE c.class_name = 'Class 10' AND sec.section_name = 'A' GROUP BY sec.section_id, sec.capacity`
*   **Expected Output**: `{"vacancies": 2}`
*   **Business Value**: Manage section-level balancing and classroom assignments.

## 5. Operations & Staff

**Scenario 21: Active Branches**
*   **Question**: How many active school branches do we have?
*   **Expected SQL**: `SELECT COUNT(*) AS active_branches FROM branches WHERE status = 1`
*   **Expected Output**: `{"active_branches": 4}`
*   **Business Value**: Quick operational overview for multi-campus management.

**Scenario 22: Active Academic Year**
*   **Question**: What is the current active academic year?
*   **Expected SQL**: `SELECT year_name FROM academic_years WHERE is_active = 1`
*   **Expected Output**: `{"year_name": "2025-2026"}`
*   **Business Value**: Confirm system state and data boundaries.

**Scenario 23: User Roles**
*   **Question**: How many admin users are registered in the system?
*   **Expected SQL**: `SELECT COUNT(*) AS admin_count FROM users u JOIN roles r ON u.role_id = r.id WHERE r.name = 'Admin' AND u.status = 1`
*   **Expected Output**: `{"admin_count": 5}`
*   **Business Value**: Audit access controls and privileged accounts.

**Scenario 24: Unassigned Enquiries**
*   **Question**: How many new enquiries have not been assigned to a representative?
*   **Expected SQL**: `SELECT COUNT(*) AS unassigned FROM enquiries WHERE assigned_to IS NULL AND status = 'New'`
*   **Expected Output**: `{"unassigned": 23}`
*   **Business Value**: Ensure leads are not falling through the cracks.

**Scenario 25: Parent Directory**
*   **Question**: Find the phone number for Alice Smith's parents.
*   **Expected SQL**: `SELECT p.father_mobile, p.mother_mobile FROM parents p JOIN student_parents sp ON p.parent_id = sp.parent_id JOIN students s ON sp.student_id = s.student_id WHERE s.first_name = 'Alice' AND s.last_name = 'Smith'`
*   **Expected Output**: `[{"father_mobile": "555-0100", "mother_mobile": "555-0101"}]`
*   **Business Value**: Rapid access to emergency or administrative contact info.

## 6. Advanced Analytics

**Scenario 26: Fee Collection Percentage**
*   **Question**: What percentage of total fees has been collected this year?
*   **Expected SQL**: `SELECT (SUM(paid_amount) / SUM(amount)) * 100 AS collection_percentage FROM student_fees`
*   **Expected Output**: `{"collection_percentage": 82.5}`
*   **Business Value**: High-level KPI for the CFO to measure collection efficiency.

**Scenario 27: Average Discount**
*   **Question**: What is the average fee discount given to students?
*   **Expected SQL**: `SELECT AVG(discount_amount) AS avg_discount FROM student_fees WHERE discount_amount > 0`
*   **Expected Output**: `{"avg_discount": 500.00}`
*   **Business Value**: Evaluate the impact of scholarship and discount programs on margins.

**Scenario 28: Enquiry Conversion Rate**
*   **Question**: How many enquiries successfully converted to admissions?
*   **Expected SQL**: `SELECT COUNT(a.admission_id) * 100.0 / COUNT(e.id) AS conversion_rate FROM enquiries e LEFT JOIN admissions a ON e.id = a.enquiry_id`
*   **Expected Output**: `{"conversion_rate": 35.2}`
*   **Business Value**: Measure the effectiveness of the admissions team and marketing campaigns.

**Scenario 29: Revenue by Fee Type**
*   **Question**: Break down collected revenue by fee head type.
*   **Expected SQL**: `SELECT fh.head_name, SUM(sf.paid_amount) AS collected FROM student_fees sf JOIN fee_structures fs ON sf.fee_structure_id = fs.fee_structure_id JOIN fee_heads fh ON fs.fee_head_id = fh.fee_head_id GROUP BY fh.head_name`
*   **Expected Output**: `[{"head_name": "Tuition Fee", "collected": 800000.00}, {"head_name": "Transport Fee", "collected": 150000.00}]`
*   **Business Value**: Understand which services (transport, hostel, tuition) drive the most revenue.

**Scenario 30: Chronic Debtors**
*   **Question**: List the top 3 students with the longest overdue fee payments.
*   **Expected SQL**: `SELECT s.first_name, s.last_name, sf.due_date, sf.balance_amount FROM student_fees sf JOIN students s ON sf.student_id = s.student_id WHERE sf.status IN ('Pending', 'Partial') AND sf.due_date < CURRENT_DATE() ORDER BY sf.due_date ASC LIMIT 3`
*   **Expected Output**: `[{"first_name": "Tim", "last_name": "Burton", "due_date": "2025-01-15", "balance_amount": 12000.00}, ...]`
*   **Business Value**: Target the oldest debts for collections or write-offs.
