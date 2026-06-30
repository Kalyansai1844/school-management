"""
models.py — SQLAlchemy ORM model definitions.

Maps all 21 tables from school_fee_management.sql to Python classes.

Design notes:
  - This project executes raw SQL via text() and does NOT use ORM for query
    generation. Models exist for:
      1. Alembic migration tracking (Base.metadata is populated)
      2. schema_loader.py fallback accuracy
      3. IDE type safety and future CRUD endpoint readiness
      4. Static analysis / mypy compatibility

  - All relationships use lazy="select" (default) to avoid implicit JOINs
    when the AI layer only needs scalar IDs.
  - Cascade rules mirror ON DELETE CASCADE constraints from the SQL schema.
  - Composite indexes added for the highest-frequency query patterns
    identified in database_reference.md.
"""

from datetime import date, datetime
from decimal import Decimal
from typing import List, Optional

from sqlalchemy import (
    BigInteger,
    Boolean,
    Column,
    Date,
    DateTime,
    Enum,
    ForeignKey,
    Index,
    Integer,
    Numeric,
    String,
    Text,
    UniqueConstraint,
    func,
)
from sqlalchemy.orm import relationship

from backend.app.db.session import Base


# ── master_schools ────────────────────────────────────────────────────────────

class MasterSchool(Base):
    """Top-level school organization record. Parent of branches, users, classes."""

    __tablename__ = "master_schools"

    id: int = Column(Integer, primary_key=True, autoincrement=True)
    name: str = Column(String(255), nullable=False)
    email: str = Column(String(255), nullable=False, unique=True)
    phone: Optional[str] = Column(String(20))
    school_name: Optional[str] = Column(Text)
    created_at: Optional[datetime] = Column(DateTime, server_default=func.now())
    updated_at: Optional[datetime] = Column(
        DateTime, server_default=func.now(), onupdate=func.now()
    )

    # Relationships
    branches: List["Branch"] = relationship(
        "Branch", back_populates="school", cascade="all, delete-orphan", lazy="select"
    )
    academic_years: List["AcademicYear"] = relationship(
        "AcademicYear", back_populates="school", cascade="all, delete-orphan", lazy="select"
    )
    classes: List["Class"] = relationship(
        "Class", back_populates="school", cascade="all, delete-orphan", lazy="select"
    )
    fee_heads: List["FeeHead"] = relationship(
        "FeeHead", back_populates="school", cascade="all, delete-orphan", lazy="select"
    )
    fee_receipts: List["FeeReceipt"] = relationship(
        "FeeReceipt", back_populates="school", cascade="all, delete-orphan", lazy="select"
    )
    fee_structures: List["FeeStructure"] = relationship(
        "FeeStructure", back_populates="school", cascade="all, delete-orphan", lazy="select"
    )
    users: List["User"] = relationship(
        "User", back_populates="school", cascade="all, delete-orphan", lazy="select"
    )

    def __repr__(self) -> str:
        return f"<MasterSchool id={self.id} school_name={self.school_name!r}>"


# ── branches ─────────────────────────────────────────────────────────────────

class Branch(Base):
    """Physical branch/campus belonging to a MasterSchool."""

    __tablename__ = "branches"
    __table_args__ = (
        UniqueConstraint("branch_code", name="uq_branch_code"),
    )

    branch_id: int = Column(Integer, primary_key=True, autoincrement=True)
    school_id: int = Column(
        Integer, ForeignKey("master_schools.id", ondelete="CASCADE"), nullable=False, index=True
    )
    branch_name: str = Column(String(255), nullable=False)
    branch_code: Optional[str] = Column(String(50))
    address: Optional[str] = Column(Text)
    city: Optional[str] = Column(String(100))
    state: Optional[str] = Column(String(100))
    pincode: Optional[str] = Column(String(20))
    contact_number: Optional[str] = Column(String(20))
    email: Optional[str] = Column(String(255))
    principal_name: Optional[str] = Column(String(255))
    upi_id: Optional[str] = Column(String(200))
    created_by: Optional[int] = Column(Integer)
    created_at: Optional[datetime] = Column(DateTime, server_default=func.now())
    updated_at: Optional[datetime] = Column(
        DateTime, server_default=func.now(), onupdate=func.now()
    )
    status: int = Column(Integer, nullable=False, default=1)

    school: "MasterSchool" = relationship("MasterSchool", back_populates="branches")

    def __repr__(self) -> str:
        return f"<Branch branch_id={self.branch_id} name={self.branch_name!r}>"


# ── academic_years ────────────────────────────────────────────────────────────

class AcademicYear(Base):
    """School/branch-level academic calendar with active year flag."""

    __tablename__ = "academic_years"

    academic_year_id: int = Column(Integer, primary_key=True, autoincrement=True)
    school_id: int = Column(
        Integer, ForeignKey("master_schools.id", ondelete="CASCADE"), nullable=False, index=True
    )
    branch_id: int = Column(Integer, nullable=False, index=True)
    year_name: str = Column(String(50), nullable=False)
    start_date: str = Column(String(100), nullable=False)
    end_date: str = Column(String(100), nullable=False)
    is_active: int = Column(Boolean, default=0)
    created_at: Optional[datetime] = Column(DateTime, server_default=func.now())
    created_by: Optional[int] = Column(Integer)

    school: "MasterSchool" = relationship("MasterSchool", back_populates="academic_years")
    fee_structures: List["FeeStructure"] = relationship(
        "FeeStructure", back_populates="academic_year", cascade="all, delete-orphan", lazy="select"
    )
    student_enrollments: List["StudentEnrollment"] = relationship(
        "StudentEnrollment", back_populates="academic_year", cascade="all, delete-orphan", lazy="select"
    )

    def __repr__(self) -> str:
        return f"<AcademicYear id={self.academic_year_id} year={self.year_name!r} active={self.is_active}>"


# ── classes ───────────────────────────────────────────────────────────────────

class Class(Base):
    """Grade level within a school branch with seat capacity."""

    __tablename__ = "classes"

    class_id: int = Column(Integer, primary_key=True, autoincrement=True)
    school_id: int = Column(
        Integer, ForeignKey("master_schools.id", ondelete="CASCADE"), nullable=False, index=True
    )
    branch_id: int = Column(Integer, nullable=False, index=True)
    class_name: str = Column(String(100), nullable=False)
    seats: Optional[int] = Column(Integer)
    description: Optional[str] = Column(Text)
    created_at: Optional[datetime] = Column(DateTime, server_default=func.now())
    created_by: int = Column(Integer, nullable=False)
    status: int = Column(Integer, nullable=False, default=1)

    school: "MasterSchool" = relationship("MasterSchool", back_populates="classes")
    sections: List["Section"] = relationship(
        "Section", back_populates="class_", cascade="all, delete-orphan", lazy="select"
    )
    fee_structures: List["FeeStructure"] = relationship(
        "FeeStructure", back_populates="class_", cascade="all, delete-orphan", lazy="select"
    )
    student_enrollments: List["StudentEnrollment"] = relationship(
        "StudentEnrollment", back_populates="class_", cascade="all, delete-orphan", lazy="select"
    )

    def __repr__(self) -> str:
        return f"<Class class_id={self.class_id} name={self.class_name!r} seats={self.seats}>"


# ── sections ──────────────────────────────────────────────────────────────────

class Section(Base):
    """Classroom division (e.g., Section A) within a Class."""

    __tablename__ = "sections"

    section_id: int = Column(Integer, primary_key=True, autoincrement=True)
    class_id: int = Column(
        Integer, ForeignKey("classes.class_id", ondelete="CASCADE"), nullable=False, index=True
    )
    school_id: int = Column(Integer, nullable=False)
    section_name: str = Column(String(50), nullable=False)
    created_at: Optional[datetime] = Column(DateTime, server_default=func.now())
    branch_id: int = Column(Integer, nullable=False)
    created_by: int = Column(Integer, nullable=False)
    status: int = Column(Integer, nullable=False, default=1)

    class_: "Class" = relationship("Class", back_populates="sections")
    student_enrollments: List["StudentEnrollment"] = relationship(
        "StudentEnrollment", back_populates="section", cascade="all, delete-orphan", lazy="select"
    )

    def __repr__(self) -> str:
        return f"<Section section_id={self.section_id} name={self.section_name!r}>"


# ── admissions ────────────────────────────────────────────────────────────────

class Admission(Base):
    """Student application before conversion to an active Student record."""

    __tablename__ = "admissions"
    __table_args__ = (
        UniqueConstraint("admission_number", name="uq_admission_number"),
        # Composite index: most common filter pair in pending-admission queries
        Index("ix_admissions_school_status", "school_id", "status"),
    )

    admission_id: int = Column(Integer, primary_key=True, autoincrement=True)
    school_id: int = Column(Integer, nullable=False)
    branch_id: int = Column(Integer, nullable=False)
    class_id: int = Column(Integer, nullable=False)
    academic_year_id: int = Column(Integer, nullable=False)
    admission_number: str = Column(String(50), nullable=False)
    student_name: str = Column(String(255), nullable=False)
    dob: date = Column(Date, nullable=False)
    gender: str = Column(Enum("Male", "Female", "Other"), nullable=False)
    blood_group: Optional[str] = Column(String(10))
    father_name: Optional[str] = Column(String(255))
    mother_name: Optional[str] = Column(String(255))
    mobile_number: str = Column(String(20), nullable=False)
    email: Optional[str] = Column(String(255))
    status: str = Column(
        Enum("Submitted", "Documents Verified", "Payment Pending", "Approved", "Rejected", "Converted"),
        default="Submitted",
    )
    remarks: Optional[str] = Column(Text)
    created_by: int = Column(Integer, nullable=False)
    updated_by: Optional[int] = Column(Integer)
    created_at: Optional[datetime] = Column(DateTime, server_default=func.now())
    updated_at: Optional[datetime] = Column(
        DateTime, server_default=func.now(), onupdate=func.now()
    )
    source: Optional[str] = Column(String(100), default="inside")

    documents: Optional["AdmissionDocument"] = relationship(
        "AdmissionDocument", back_populates="admission", uselist=False, lazy="select"
    )

    def __repr__(self) -> str:
        return f"<Admission id={self.admission_id} number={self.admission_number!r} status={self.status!r}>"


# ── admission_documents ───────────────────────────────────────────────────────

class AdmissionDocument(Base):
    """File URL references attached to an Admission application."""

    __tablename__ = "admission_documents"

    document_id: int = Column(Integer, primary_key=True, autoincrement=True)
    admission_id: int = Column(Integer, nullable=False, index=True)
    photograph: Optional[str] = Column(String(500))
    birth_certificate: Optional[str] = Column(String(500))
    previous_school_certificate: Optional[str] = Column(String(500))
    created_at: Optional[datetime] = Column(DateTime, server_default=func.now())

    admission: "Admission" = relationship("Admission", back_populates="documents")

    def __repr__(self) -> str:
        return f"<AdmissionDocument document_id={self.document_id} admission_id={self.admission_id}>"


# ── enquiries ─────────────────────────────────────────────────────────────────

class Enquiry(Base):
    """Lead/interest contact log before a formal Admission application."""

    __tablename__ = "enquiries"
    __table_args__ = (
        Index("ix_enquiries_school_status", "school_id", "status"),
    )

    enquiry_id: int = Column(Integer, primary_key=True, autoincrement=True)
    school_id: int = Column(Integer, nullable=False)
    branch_id: int = Column(Integer, nullable=False)
    enquiry_date: str = Column(String(20), nullable=False)
    lead_source: str = Column(
        Enum("Walk-In", "Phone Call", "Website", "Social Media", "Reference", "Advertisement"),
        nullable=False,
    )
    status: str = Column(
        Enum("New", "Contacted", "Interested", "Admission Confirmed", "Closed"), default="New"
    )
    class_interested: Optional[str] = Column(String(100))
    student_name: str = Column(String(255), nullable=False)
    dob: Optional[date] = Column(Date)
    gender: Optional[str] = Column(Enum("Male", "Female", "Other"))
    parent_name: str = Column(String(255), nullable=False)
    mobile: str = Column(String(20), nullable=False)
    email: Optional[str] = Column(String(255))
    next_followup_date: Optional[str] = Column(String(200))
    discussion: Optional[str] = Column(Text)
    closing_reason: Optional[str] = Column(Text)
    remarks: Optional[str] = Column(Text)
    created_by: Optional[int] = Column(Integer)
    updated_by: Optional[int] = Column(Integer)
    created_at: Optional[datetime] = Column(DateTime, server_default=func.now())
    updated_at: Optional[datetime] = Column(
        DateTime, server_default=func.now(), onupdate=func.now()
    )

    def __repr__(self) -> str:
        return f"<Enquiry enquiry_id={self.enquiry_id} student={self.student_name!r} status={self.status!r}>"


# ── fee_heads ─────────────────────────────────────────────────────────────────

class FeeHead(Base):
    """Fee category definition (e.g., Tuition Fee, Admission Fee)."""

    __tablename__ = "fee_heads"

    fee_head_id: int = Column(Integer, primary_key=True, autoincrement=True)
    school_id: int = Column(
        Integer, ForeignKey("master_schools.id", ondelete="CASCADE"), nullable=False, index=True
    )
    branch_id: int = Column(Integer, nullable=False)
    fee_name: str = Column(String(100), nullable=False)
    description: Optional[str] = Column(Text)
    status: int = Column(Boolean, default=1)
    created_at: Optional[datetime] = Column(DateTime, server_default=func.now())
    created_by: Optional[int] = Column(Integer)

    school: "MasterSchool" = relationship("MasterSchool", back_populates="fee_heads")
    fee_structures: List["FeeStructure"] = relationship(
        "FeeStructure", back_populates="fee_head", cascade="all, delete-orphan", lazy="select"
    )

    def __repr__(self) -> str:
        return f"<FeeHead fee_head_id={self.fee_head_id} fee_name={self.fee_name!r}>"


# ── fee_structures ────────────────────────────────────────────────────────────

class FeeStructure(Base):
    """Pricing configuration: fee amount per class, head, and academic year."""

    __tablename__ = "fee_structures"

    fee_structure_id: int = Column(Integer, primary_key=True, autoincrement=True)
    school_id: int = Column(
        Integer, ForeignKey("master_schools.id", ondelete="CASCADE"), nullable=False, index=True
    )
    branch_id: int = Column(Integer, nullable=False)
    academic_year_id: int = Column(
        Integer,
        ForeignKey("academic_years.academic_year_id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    class_id: int = Column(
        Integer, ForeignKey("classes.class_id", ondelete="CASCADE"), nullable=False, index=True
    )
    fee_head_id: int = Column(
        Integer, ForeignKey("fee_heads.fee_head_id", ondelete="CASCADE"), nullable=False, index=True
    )
    amount: Decimal = Column(Numeric(10, 2), nullable=False)
    frequency: str = Column(
        Enum("Monthly", "Quarterly", "Half-Yearly", "Yearly", "One-Time"), nullable=False
    )
    is_active: int = Column(Boolean, default=1)
    created_at: Optional[datetime] = Column(DateTime, server_default=func.now())
    created_by: Optional[int] = Column(Integer)

    school: "MasterSchool" = relationship("MasterSchool", back_populates="fee_structures")
    academic_year: "AcademicYear" = relationship("AcademicYear", back_populates="fee_structures")
    class_: "Class" = relationship("Class", back_populates="fee_structures")
    fee_head: "FeeHead" = relationship("FeeHead", back_populates="fee_structures")
    student_fees: List["StudentFee"] = relationship(
        "StudentFee", back_populates="fee_structure", cascade="all, delete-orphan", lazy="select"
    )

    def __repr__(self) -> str:
        return (
            f"<FeeStructure id={self.fee_structure_id} amount={self.amount} "
            f"frequency={self.frequency!r} active={self.is_active}>"
        )


# ── students ──────────────────────────────────────────────────────────────────

class Student(Base):
    """Enrolled student profile, created upon Admission conversion."""

    __tablename__ = "students"
    __table_args__ = (
        UniqueConstraint("admission_id", name="uq_student_admission_id"),
    )

    student_id: int = Column(Integer, primary_key=True, autoincrement=True)
    # admission_id references admissions.admission_number (string FK — no DB constraint defined)
    admission_id: str = Column(String(50), nullable=False)
    first_name: str = Column(String(100), nullable=False)
    last_name: Optional[str] = Column(String(100))
    dob: Optional[date] = Column(Date)
    gender: Optional[str] = Column(Enum("Male", "Female", "Other"))
    blood_group: Optional[str] = Column(String(10))
    photo: Optional[str] = Column(String(255))
    status: str = Column(
        Enum("Active", "Inactive", "Transferred"), default="Active"
    )
    created_at: Optional[datetime] = Column(DateTime, server_default=func.now())
    created_by: Optional[int] = Column(Integer)
    updated_by: Optional[int] = Column(Integer)
    updated_at: datetime = Column(DateTime, nullable=False, server_default=func.now())

    student_fees: List["StudentFee"] = relationship(
        "StudentFee", back_populates="student", cascade="all, delete-orphan", lazy="select"
    )
    fee_receipts: List["FeeReceipt"] = relationship(
        "FeeReceipt", back_populates="student", cascade="all, delete-orphan", lazy="select"
    )
    student_enrollments: List["StudentEnrollment"] = relationship(
        "StudentEnrollment", back_populates="student", cascade="all, delete-orphan", lazy="select"
    )
    student_parents: List["StudentParent"] = relationship(
        "StudentParent", back_populates="student", cascade="all, delete-orphan", lazy="select"
    )

    def __repr__(self) -> str:
        return (
            f"<Student student_id={self.student_id} "
            f"name={self.first_name!r} {self.last_name!r} status={self.status!r}>"
        )


# ── student_enrollments ───────────────────────────────────────────────────────

class StudentEnrollment(Base):
    """Links a Student to a Class, Section, and AcademicYear."""

    __tablename__ = "student_enrollments"
    __table_args__ = (
        # High-frequency: vacancy count queries filter on class + status
        Index("ix_enrollment_class_status", "class_id", "status"),
    )

    enrollment_id: int = Column(Integer, primary_key=True, autoincrement=True)
    student_id: int = Column(
        Integer, ForeignKey("students.student_id", ondelete="CASCADE"), nullable=False, index=True
    )
    academic_year_id: int = Column(
        Integer,
        ForeignKey("academic_years.academic_year_id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    class_id: int = Column(
        Integer, ForeignKey("classes.class_id", ondelete="CASCADE"), nullable=False, index=True
    )
    section_id: int = Column(
        Integer, ForeignKey("sections.section_id", ondelete="CASCADE"), nullable=False, index=True
    )
    roll_number: Optional[str] = Column(String(50))
    status: str = Column(
        Enum("Active", "Completed", "Transferred"), default="Active"
    )
    created_at: Optional[datetime] = Column(DateTime, server_default=func.now())

    student: "Student" = relationship("Student", back_populates="student_enrollments")
    academic_year: "AcademicYear" = relationship("AcademicYear", back_populates="student_enrollments")
    class_: "Class" = relationship("Class", back_populates="student_enrollments")
    section: "Section" = relationship("Section", back_populates="student_enrollments")

    def __repr__(self) -> str:
        return (
            f"<StudentEnrollment enrollment_id={self.enrollment_id} "
            f"student_id={self.student_id} status={self.status!r}>"
        )


# ── student_fees ──────────────────────────────────────────────────────────────

class StudentFee(Base):
    """
    One billed fee record for a student against a FeeStructure.
    Tracks amount due, paid, balance, and payment status.
    """

    __tablename__ = "student_fees"
    __table_args__ = (
        # Critical composite indexes for the two most expensive business queries:
        # 1. "students unpaid for 3+ months" — filters status + due_date
        Index("ix_student_fees_status_due", "status", "due_date"),
        # 2. "outstanding fees per student" — aggregates by student_id where status != Paid
        Index("ix_student_fees_student_status", "student_id", "status"),
    )

    student_fee_id: int = Column(Integer, primary_key=True, autoincrement=True)
    student_id: int = Column(
        Integer, ForeignKey("students.student_id", ondelete="CASCADE"), nullable=False, index=True
    )
    fee_structure_id: int = Column(
        Integer,
        ForeignKey("fee_structures.fee_structure_id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    due_date: date = Column(Date, nullable=False)
    amount: Decimal = Column(Numeric(10, 2), nullable=False)
    paid_amount: Decimal = Column(Numeric(10, 2), default=Decimal("0.00"))
    balance_amount: Decimal = Column(Numeric(10, 2), nullable=False)
    status: str = Column(Enum("Pending", "Partial", "Paid"), default="Pending")
    remarks: Optional[str] = Column(Text)
    created_at: Optional[datetime] = Column(DateTime, server_default=func.now())

    student: "Student" = relationship("Student", back_populates="student_fees")
    fee_structure: "FeeStructure" = relationship("FeeStructure", back_populates="student_fees")

    def __repr__(self) -> str:
        return (
            f"<StudentFee student_fee_id={self.student_fee_id} "
            f"student_id={self.student_id} amount={self.amount} "
            f"balance={self.balance_amount} status={self.status!r}>"
        )


# ── fee_receipts ──────────────────────────────────────────────────────────────

class FeeReceipt(Base):
    """Payment transaction log — one row per payment event."""

    __tablename__ = "fee_receipts"
    __table_args__ = (
        UniqueConstraint("receipt_number", name="uq_receipt_number"),
        # Monthly collection report queries group/filter on payment_date
        Index("ix_fee_receipts_payment_date", "payment_date"),
        Index("ix_fee_receipts_school_date", "school_id", "payment_date"),
    )

    receipt_id: int = Column(Integer, primary_key=True, autoincrement=True)
    school_id: int = Column(
        Integer, ForeignKey("master_schools.id", ondelete="CASCADE"), nullable=False, index=True
    )
    student_id: int = Column(
        Integer, ForeignKey("students.student_id", ondelete="CASCADE"), nullable=False, index=True
    )
    receipt_number: str = Column(String(100), nullable=False)
    total_amount: Decimal = Column(Numeric(10, 2), nullable=False)
    payment_mode: str = Column(
        Enum("Cash", "UPI", "Card", "Bank Transfer", "Cheque"), nullable=False
    )
    transaction_reference: Optional[str] = Column(String(150))
    payment_date: datetime = Column(DateTime, nullable=False)
    remarks: Optional[str] = Column(Text)
    created_at: Optional[datetime] = Column(DateTime, server_default=func.now())

    school: "MasterSchool" = relationship("MasterSchool", back_populates="fee_receipts")
    student: "Student" = relationship("Student", back_populates="fee_receipts")

    def __repr__(self) -> str:
        return (
            f"<FeeReceipt receipt_id={self.receipt_id} "
            f"total_amount={self.total_amount} mode={self.payment_mode!r}>"
        )


# ── parents ───────────────────────────────────────────────────────────────────

class Parent(Base):
    """Guardian/parent profile, linked to students via StudentParent."""

    __tablename__ = "parents"

    parent_id: int = Column(Integer, primary_key=True, autoincrement=True)
    father_name: Optional[str] = Column(String(150))
    mother_name: Optional[str] = Column(String(150))
    mobile: str = Column(String(20), nullable=False)
    email: Optional[str] = Column(String(150))
    address: Optional[str] = Column(Text)
    created_at: Optional[datetime] = Column(DateTime, server_default=func.now())
    created_by: Optional[str] = Column(String(100))
    updated_by: Optional[int] = Column(Integer)
    updated_at: datetime = Column(DateTime, nullable=False, server_default=func.now())

    student_parents: List["StudentParent"] = relationship(
        "StudentParent", back_populates="parent", cascade="all, delete-orphan", lazy="select"
    )

    def __repr__(self) -> str:
        return f"<Parent parent_id={self.parent_id} mobile={self.mobile!r}>"


# ── student_parents ───────────────────────────────────────────────────────────

class StudentParent(Base):
    """
    Junction: links a Student to a Parent with relationship type.
    Unique on (student_id, parent_id) — a parent can be linked once per student.
    """

    __tablename__ = "student_parents"
    __table_args__ = (
        UniqueConstraint("student_id", "parent_id", name="uq_student_parent"),
    )

    id: int = Column(Integer, primary_key=True, autoincrement=True)
    student_id: int = Column(
        Integer, ForeignKey("students.student_id", ondelete="CASCADE"), nullable=False, index=True
    )
    parent_id: int = Column(
        Integer, ForeignKey("parents.parent_id", ondelete="CASCADE"), nullable=False, index=True
    )
    # Stored as VARCHAR in SQL — kept as string to avoid FK type mismatch
    school_id: str = Column(String(100), nullable=False)
    branch_id: str = Column(String(100), nullable=False)
    relationship: str = Column(Enum("Father", "Mother", "Guardian"), nullable=False)
    created_at: Optional[datetime] = Column(DateTime, server_default=func.now())
    created_by: Optional[int] = Column(Integer)

    student: "Student" = relationship("Student", back_populates="student_parents")
    parent: "Parent" = relationship("Parent", back_populates="student_parents")

    def __repr__(self) -> str:
        return (
            f"<StudentParent id={self.id} student_id={self.student_id} "
            f"parent_id={self.parent_id} relationship={self.relationship!r}>"
        )


# ── parent_student_mapping ────────────────────────────────────────────────────

class ParentStudentMapping(Base):
    """
    Legacy cross-reference mapping between parents and students.
    Uses BigInteger for IDs to match the SQL schema.
    """

    __tablename__ = "parent_student_mapping"

    id: int = Column(Integer, primary_key=True, autoincrement=True)
    parent_id: int = Column(BigInteger, nullable=False, index=True)
    student_id: int = Column(BigInteger, nullable=False, index=True)
    created_at: Optional[datetime] = Column(DateTime, server_default=func.now())
    updated_at: Optional[datetime] = Column(DateTime, server_default=func.now())

    def __repr__(self) -> str:
        return f"<ParentStudentMapping id={self.id} parent_id={self.parent_id} student_id={self.student_id}>"


# ── roles ─────────────────────────────────────────────────────────────────────

class Role(Base):
    """Authorization role (super_admin, branch_admin, student, parent)."""

    __tablename__ = "roles"
    __table_args__ = (
        UniqueConstraint("name", name="uq_role_name"),
    )

    id: int = Column(Integer, primary_key=True, autoincrement=True)
    name: str = Column(String(100), nullable=False)
    description: Optional[str] = Column(String(255))
    created_at: Optional[datetime] = Column(DateTime, server_default=func.now())

    role_permissions: List["RolePermission"] = relationship(
        "RolePermission", back_populates="role", cascade="all, delete-orphan", lazy="select"
    )
    users: List["User"] = relationship(
        "User", back_populates="role", lazy="select"
    )

    def __repr__(self) -> str:
        return f"<Role id={self.id} name={self.name!r}>"


# ── permissions ───────────────────────────────────────────────────────────────

class Permission(Base):
    """Discrete action a role may be granted (module + action)."""

    __tablename__ = "permissions"
    __table_args__ = (
        UniqueConstraint("module_name", "action_name", name="uq_permission_module_action"),
    )

    permission_id: int = Column(Integer, primary_key=True, autoincrement=True)
    module_name: str = Column(String(100), nullable=False)
    action_name: str = Column(String(100), nullable=False)
    created_at: Optional[datetime] = Column(DateTime, server_default=func.now())

    role_permissions: List["RolePermission"] = relationship(
        "RolePermission", back_populates="permission", cascade="all, delete-orphan", lazy="select"
    )

    def __repr__(self) -> str:
        return f"<Permission permission_id={self.permission_id} {self.module_name!r}.{self.action_name!r}>"


# ── role_permissions ──────────────────────────────────────────────────────────

class RolePermission(Base):
    """Junction: assigns a Permission to a Role."""

    __tablename__ = "role_permissions"
    __table_args__ = (
        UniqueConstraint("role_id", "permission_id", name="uq_role_permission"),
    )

    role_permission_id: int = Column(Integer, primary_key=True, autoincrement=True)
    role_id: int = Column(
        Integer, ForeignKey("roles.id", ondelete="CASCADE"), nullable=False, index=True
    )
    permission_id: int = Column(
        Integer, ForeignKey("permissions.permission_id", ondelete="CASCADE"), nullable=False, index=True
    )
    created_at: Optional[datetime] = Column(DateTime, server_default=func.now())

    role: "Role" = relationship("Role", back_populates="role_permissions")
    permission: "Permission" = relationship("Permission", back_populates="role_permissions")

    def __repr__(self) -> str:
        return f"<RolePermission id={self.role_permission_id} role_id={self.role_id} permission_id={self.permission_id}>"


# ── users ─────────────────────────────────────────────────────────────────────

class User(Base):
    """
    System user account.
    Roles: super_admin (1), branch_admin (2), student (3), parent (4).
    """

    __tablename__ = "users"
    __table_args__ = (
        UniqueConstraint("email", name="uq_user_email"),
    )

    user_id: int = Column(Integer, primary_key=True, autoincrement=True)
    school_id: int = Column(
        Integer, ForeignKey("master_schools.id", ondelete="CASCADE"), nullable=False, index=True
    )
    branch_id: Optional[int] = Column(Integer)
    role_id: int = Column(
        Integer, ForeignKey("roles.id"), nullable=False, index=True
    )
    full_name: str = Column(String(150), nullable=False)
    email: Optional[str] = Column(String(150))
    mobile: Optional[str] = Column(String(20))
    # NOTE: password_hash is stored but NOT exposed to the AI layer or API responses
    password_hash: str = Column(String(255), nullable=False)
    status: int = Column(Boolean, default=1)
    last_login: Optional[datetime] = Column(DateTime)
    created_at: Optional[datetime] = Column(DateTime, server_default=func.now())
    # Optional links to parent/student profiles
    parent_id: Optional[int] = Column(Integer)
    student_id: Optional[int] = Column(Integer)

    school: "MasterSchool" = relationship("MasterSchool", back_populates="users")
    role: "Role" = relationship("Role", back_populates="users")

    def __repr__(self) -> str:
        return f"<User user_id={self.user_id} full_name={self.full_name!r} role_id={self.role_id}>"
