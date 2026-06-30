import json

# We need 100 questions covering: Fees, Admissions, Students, Classes, Vacancies, Branches, Reports.
# We'll create templates for each category and generate permutations to get 100 unique questions.

dataset = []

def add_q(domain, q, sql, tables, mock_res, sum_contains):
    dataset.append({
        "domain": domain,
        "question": q,
        "expected_sql": sql,
        "expected_tables": tables,
        "mock_db_result": mock_res,
        "expected_summary_contains": sum_contains
    })

# --- 1. FEES (25 questions) ---
for i in range(1, 16):
    add_q("fees_and_payments", 
          f"What is the total amount of outstanding fees for school {i}?",
          f"SELECT SUM(sf.balance_amount) FROM student_fees sf JOIN fee_structures fs ON sf.fee_structure_id = fs.fee_structure_id WHERE fs.school_id = {i} AND sf.status IN ('Pending', 'Partial') LIMIT 100",
          ["student_fees", "fee_structures"],
          {"columns": ["total_outstanding"], "rows": [[50000.0 + i * 100]]},
          [str(50000.0 + i * 100)])

for i in range(1, 11):
    add_q("collection_report", 
          f"How much fee was collected by branch {i} this month?",
          f"SELECT SUM(fr.total_amount) FROM fee_receipts fr JOIN master_schools ms ON fr.school_id = ms.id WHERE ms.id = {i} LIMIT 100",
          ["fee_receipts", "master_schools"],
          {"columns": ["total_collected"], "rows": [[100000.0 + i * 100]]},
          [str(100000.0 + i * 100)])

# --- 2. ADMISSIONS (15 questions) ---
for status in ["Submitted", "Documents Verified", "Payment Pending", "Approved", "Rejected"]:
    for school_id in [1, 2, 3]:
        add_q("admissions",
              f"Show all {status} admissions for school {school_id}",
              f"SELECT a.admission_number, a.student_name FROM admissions a WHERE a.school_id = {school_id} AND a.status = '{status}' LIMIT 100",
              ["admissions"],
              {"columns": ["admission_number", "student_name"], "rows": [[f"ADM00{school_id}", "John Doe"]]},
              ["John Doe"])

# --- 3. STUDENTS (15 questions) ---
for i in range(1, 16):
    add_q("student_info",
          f"List all active students in class {i}",
          f"SELECT s.first_name, s.last_name FROM students s JOIN student_enrollments se ON s.student_id = se.student_id WHERE se.class_id = {i} AND se.status = 'Active' LIMIT 100",
          ["students", "student_enrollments"],
          {"columns": ["first_name", "last_name"], "rows": [["Alice", "Smith"], ["Bob", "Jones"]]},
          ["Alice", "Bob"])

# --- 4. CLASSES (15 questions) ---
for i in range(1, 16):
    add_q("classes_sections",
          f"What sections are available in Class {i}?",
          f"SELECT sec.section_name FROM sections sec WHERE sec.class_id = {i} AND sec.status = 1 LIMIT 100",
          ["sections"],
          {"columns": ["section_name"], "rows": [["Section A"], ["Section B"]]},
          ["Section A", "Section B"])

# --- 5. VACANCIES (10 questions) ---
for i in range(1, 11):
    add_q("vacancies",
          f"How many vacancies are left in class {i}?",
          f"SELECT c.seats - COUNT(se.enrollment_id) AS vacancies FROM classes c LEFT JOIN student_enrollments se ON c.class_id = se.class_id AND se.status = 'Active' WHERE c.class_id = {i} GROUP BY c.class_id, c.seats LIMIT 100",
          ["classes", "student_enrollments"],
          {"columns": ["vacancies"], "rows": [[10 + i]]},
          [str(10 + i)])

# --- 6. BRANCHES (10 questions) ---
for i in range(1, 11):
    add_q("school_branch",
          f"List all branches for school {i}",
          f"SELECT b.branch_name, b.city FROM branches b WHERE b.school_id = {i} AND b.status = 1 LIMIT 100",
          ["branches"],
          {"columns": ["branch_name", "city"], "rows": [[f"Branch {i}", "New York"]]},
          [f"Branch {i}", "New York"])

# --- 7. REPORTS (10 questions) ---
for i in range(1, 11):
    add_q("collection_report",
          f"Show the monthly collection report for year 202{i%10}",
          f"SELECT DATE_FORMAT(payment_date, '%Y-%m') AS month, SUM(total_amount) FROM fee_receipts WHERE YEAR(payment_date) = 202{i%10} GROUP BY month ORDER BY month LIMIT 100",
          ["fee_receipts"],
          {"columns": ["month", "total"], "rows": [[f"202{i%10}-01", 50000]]},
          ["50000"])

# Check total length
print(f"Generated {len(dataset)} questions.")

with open("tests/benchmark_dataset.json", "w") as f:
    json.dump(dataset, f, indent=4)
