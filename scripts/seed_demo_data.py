"""Idempotent presentation demo dataset seed script for CampusDesk (Phase 7.0).

Usage (PowerShell):
    $env:CAMPUSDESK_DEMO_PASSWORD = "<strong-demo-password>"
    python scripts/seed_demo_data.py

Safety guarantees:
- Never deletes, truncates, or modifies existing non-demo records.
- Uses deterministic codes, emails (@campusdesk-demo.edu), ticket numbers,
  and idempotency keys so repeated executions create zero duplicates.
- Uses the application's existing SQLAlchemy models and scrypt password hashing.
- Does not insert fake pgvector embeddings; preserves existing indexed documents.
"""

from __future__ import annotations

import os
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from sqlalchemy import select  # noqa: E402

# Import all ORM models so SQLAlchemy metadata is complete
from app.core.database import SessionLocal  # noqa: E402
from app.core.outbox import models as _outbox_models  # noqa: E402, F401
from app.modules.notifications import models as _notif_models  # noqa: E402, F401
from app.core.security import hash_password  # noqa: E402
from app.modules.ai_conversations.models import (  # noqa: E402
    AIConversation,
    AIMessage,
    ConversationStatus,
    MessageSenderType,
    ProcessingStatus,
    TicketDraft,
    TicketDraftStatus,
)
from app.modules.auth.models import User, UserRole  # noqa: E402
from app.modules.departments.models import (  # noqa: E402
    Department,
    StaffAvailability,
    StaffProfile,
    TicketCategory,
)
from app.modules.knowledge.models import (  # noqa: E402
    DocumentApprovalStatus,
    DocumentChunk,
    IngestionStatus,
    KnowledgeDocument,
)
from app.modules.tickets.models import (  # noqa: E402
    SensitivityLevel,
    Ticket,
    TicketAssignmentHistory,
    TicketMessage,
    TicketPriority,
    TicketStatus,
    TicketStatusHistory,
)

DEMO_DOMAIN = "campusdesk-demo.edu"

DEMO_DEPARTMENTS = [
    ("ADMIN", "Administration", "General campus administration, scholarships, and certificates"),
    ("HOSTEL", "Hostel Affairs", "Hostel accommodation, water supply, and residential facilities"),
    ("LIBRARY", "Library Services", "Central library access, borrowing, and study room bookings"),
    ("EXAM", "Examination Cell", "Exam registration, hall tickets, grades, and revaluation"),
    ("IT", "IT Support", "Campus Wi-Fi, LMS portal, email accounts, and AV equipment"),
    ("MAINT", "Campus Maintenance", "HVAC, electrical, plumbing, transport, and classroom repairs"),
]

DEMO_CATEGORIES = [
    ("ADMIN_SCHOLARSHIP", "Scholarship & Financial Aid", "ADMIN", "MEDIUM"),
    ("ADMIN_CERTIFICATES", "Bonafide & Certificates", "ADMIN", "LOW"),
    ("HOSTEL_WATER", "Water & Plumbing", "HOSTEL", "HIGH"),
    ("HOSTEL_ROOM", "Room & Amenities", "HOSTEL", "MEDIUM"),
    ("LIB_ACCESS", "Library Card & Access", "LIBRARY", "LOW"),
    ("LIB_RESOURCES", "Books & Study Rooms", "LIBRARY", "LOW"),
    ("EXAM_REG", "Exam Registration & Hall Ticket", "EXAM", "HIGH"),
    ("EXAM_RESULTS", "Grades & Revaluation", "EXAM", "MEDIUM"),
    ("IT_WIFI", "Campus Wi-Fi & Network", "IT", "HIGH"),
    ("IT_AV", "Classroom Projector & AV", "IT", "HIGH"),
    ("MAINT_AC", "AC & HVAC Repair", "MAINT", "MEDIUM"),
    ("MAINT_TRANSPORT", "Campus Transport & Shuttle", "MAINT", "MEDIUM"),
]

DEMO_STUDENTS = [
    ("student1", "Aarav Sharma", "STU-DEMO-101"),
    ("student2", "Ananya Reddy", "STU-DEMO-102"),
    ("student3", "Rohan Kulkarni", "STU-DEMO-103"),
    ("student4", "Priya Nair", "STU-DEMO-104"),
    ("student5", "Karthik Verma", "STU-DEMO-105"),
    ("student6", "Sneha Iyer", "STU-DEMO-106"),
    ("student7", "Vikram Patel", "STU-DEMO-107"),
    ("student8", "Meera Joshi", "STU-DEMO-108"),
    ("student9", "Arjun Mehta", "STU-DEMO-109"),
    ("student10", "Divya Menon", "STU-DEMO-110"),
    ("student11", "Siddharth Rao", "STU-DEMO-111"),
    ("student12", "Kavya Gupta", "STU-DEMO-112"),
]

DEMO_FACULTY = [
    ("faculty1", "Dr. Rajeshwar Rao", "FAC-DEMO-201"),
    ("faculty2", "Prof. Lakshmi Narayanan", "FAC-DEMO-202"),
    ("faculty3", "Dr. Sunita Deshmukh", "FAC-DEMO-203"),
    ("faculty4", "Prof. Arvind Subramanian", "FAC-DEMO-204"),
]

DEMO_STAFF = [
    ("staff.admin", "Neha Kapoor", "STF-DEMO-301", "ADMIN"),
    ("staff.hostel", "Suresh Babu", "STF-DEMO-302", "HOSTEL"),
    ("staff.library", "Padma Krishnan", "STF-DEMO-303", "LIBRARY"),
    ("staff.exam", "Manoj Tiwari", "STF-DEMO-304", "EXAM"),
    ("staff.it", "Raghavendra Prasad", "STF-DEMO-305", "IT"),
    ("staff.maint", "Deepak Chavan", "STF-DEMO-306", "MAINT"),
]

DEMO_ADMIN = ("admin", "Dr. Harishankar Mishra", "ADM-DEMO-001")

# (key, title, description, cat_code, priority, status, requester_local, days_ago, staff_note)
DEMO_TICKETS = [
    ("demo-t-01", "Low water pressure in Hostel Block C 3rd floor", "Since yesterday morning there is very low water supply on the 3rd floor washrooms of Hostel Block C.", "HOSTEL_WATER", TicketPriority.URGENT, TicketStatus.IN_PROGRESS, "student1", 1, "Plumber inspected overhead tank valve; replacement ordered."),
    ("demo-t-02", "Scholarship renewal document verification pending", "Submitted income certificate and bonafide for merit scholarship renewal two weeks ago; portal still shows pending.", "ADMIN_SCHOLARSHIP", TicketPriority.MEDIUM, TicketStatus.WAITING_FOR_REQUESTER, "student2", 6, "Requested attested semester marksheet copy from student."),
    ("demo-t-03", "Wi-Fi disconnects frequently in Seminar Hall 2", "Campus Wi-Fi drops every 10 minutes during afternoon lectures in Seminar Hall 2.", "IT_WIFI", TicketPriority.HIGH, TicketStatus.OPEN, "faculty1", 0, None),
    ("demo-t-04", "Projector HDMI port not working in Lecture Hall 4", "Connecting laptop via HDMI in Lecture Hall 4 shows 'No Signal' on both ceiling projector and podium.", "IT_AV", TicketPriority.HIGH, TicketStatus.ASSIGNED, "faculty2", 1, "Checked with AV desk; spare HDMI splitter reserved."),
    ("demo-t-05", "Examination portal showing wrong elective subject", "My hall ticket draft lists Compiler Design instead of Cloud Computing for Semester 6.", "EXAM_REG", TicketPriority.URGENT, TicketStatus.OPEN, "student3", 0, None),
    ("demo-t-06", "Library RFID card fails at entrance turnstile", "My student ID card fails to beep at the Central Library gate although borrowing works at desk.", "LIB_ACCESS", TicketPriority.LOW, TicketStatus.RESOLVED, "student4", 8, "Re-encoded RFID sector at circulation counter."),
    ("demo-t-07", "AC cooling issue in Room 214 (Academic Block B)", "Air conditioner runs fan-only mode and room temperature exceeds 31°C during labs.", "MAINT_AC", TicketPriority.MEDIUM, TicketStatus.IN_PROGRESS, "faculty3", 2, "Technician checked refrigerant pressure; refill scheduled."),
    ("demo-t-08", "Evening shuttle bus delayed on Route 4", "The 5:45 PM shuttle from Main Gate to North Hostel arrived 35 minutes late three days in a row.", "MAINT_TRANSPORT", TicketPriority.MEDIUM, TicketStatus.OPEN, "student5", 1, None),
    ("demo-t-09", "Bonafide certificate required for bank education loan", "Need signed bonafide certificate mentioning annual tuition fee breakup.", "ADMIN_CERTIFICATES", TicketPriority.LOW, TicketStatus.CLOSED, "student6", 14, "Certificate handed over at window 2."),
    ("demo-t-10", "Broken ceiling fan regulator in Hostel Block A 108", "Fan runs only at full speed; regulator knob is jammed.", "HOSTEL_ROOM", TicketPriority.MEDIUM, TicketStatus.ASSIGNED, "student7", 3, "Electrical team queued for afternoon round."),
    ("demo-t-11", "Request to reserve group study room for capstone team", "Need Group Study Room 2B on Friday from 2 PM to 4 PM for 5 students.", "LIB_RESOURCES", TicketPriority.LOW, TicketStatus.RESOLVED, "student8", 5, "Booking confirmed in library register."),
    ("demo-t-12", "Revaluation fee receipt not reflected in portal", "Paid INR 500 via UPI for Data Structures revaluation; transaction succeeded but status still unpaid.", "EXAM_RESULTS", TicketPriority.HIGH, TicketStatus.IN_PROGRESS, "student9", 2, "Cross-checking UTR with finance office."),
    ("demo-t-13", "No internet connectivity on Ethernet ports in Lab 302", "Five workstations in the back row of Lab 302 show unplugged network cable error.", "IT_WIFI", TicketPriority.HIGH, TicketStatus.RESOLVED, "faculty4", 7, "Replaced faulty patch panel port on switch S-302."),
    ("demo-t-14", "Water seepage near window in Hostel Block B 205", "Rainwater is leaking along the window frame during evening showers.", "HOSTEL_WATER", TicketPriority.HIGH, TicketStatus.OPEN, "student10", 1, None),
    ("demo-t-15", "Hall ticket download returns 500 error", "Clicking 'Download Hall Ticket' on the student portal gives an internal error.", "EXAM_REG", TicketPriority.URGENT, TicketStatus.IN_PROGRESS, "student11", 0, "DevOps checking PDF renderer memory limit."),
    ("demo-t-16", "Microphone battery replacement in Auditorium A", "Wireless lapel mic drops out mid-sentence during guest lectures.", "IT_AV", TicketPriority.MEDIUM, TicketStatus.CLOSED, "faculty1", 12, "Replaced rechargeable pack and tested range."),
    ("demo-t-17", "AC water dripping onto desk in Faculty Cabin 109", "Condensation drain pipe appears blocked causing water to drip inside Cabin 109.", "MAINT_AC", TicketPriority.HIGH, TicketStatus.ASSIGNED, "faculty2", 2, "Maintenance helper assigned to flush drain line."),
    ("demo-t-18", "Library late fine waiver request for medical leave", "Was hospitalized last week; attached medical certificate to waive overdue book fine.", "LIB_RESOURCES", TicketPriority.LOW, TicketStatus.WAITING_FOR_REQUESTER, "student12", 4, "Awaiting HOD endorsement stamp on medical leave form."),
    ("demo-t-19", "Extra shuttle bus request during exam week", "Morning 8:00 AM shuttle gets overcrowded during end-semester exams.", "MAINT_TRANSPORT", TicketPriority.LOW, TicketStatus.OPEN, "student1", 3, None),
    ("demo-t-20", "Transcript attestation appointment inquiry", "Need to confirm office hours and stamp fee for transcript attestation.", "ADMIN_CERTIFICATES", TicketPriority.LOW, TicketStatus.RESOLVED, "student2", 9, "Shared counter timings (10 AM–4 PM) and fee challan details."),
    ("demo-t-21", "Hostel corridor tube lights flickering on Block D floor 2", "Three tube lights outside rooms 201–206 flicker constantly at night.", "HOSTEL_ROOM", TicketPriority.MEDIUM, TicketStatus.CLOSED, "student3", 11, "All three LED battens replaced."),
    ("demo-t-22", "Wrong internal marks uploaded for Operating Systems", "Lab internal marks display 14/25 instead of 22/25 signed on the evaluation sheet.", "EXAM_RESULTS", TicketPriority.HIGH, TicketStatus.WAITING_FOR_REQUESTER, "student4", 3, "Requested scanned copy of signed lab sheet."),
    ("demo-t-23", "Campus LMS login locked after password reset", "Receiving 'Account temporarily locked' when accessing course assignments.", "IT_WIFI", TicketPriority.MEDIUM, TicketStatus.RESOLVED, "student5", 6, "Cleared stale SSO lock in identity console."),
    ("demo-t-24", "Classroom smartboard calibration offset in Room 105", "Touch input registers about 4 inches left of stylus tip.", "IT_AV", TicketPriority.LOW, TicketStatus.CLOSED, "faculty3", 15, "Recalibrated projector alignment and touch firmware."),
    ("demo-t-25", "Drinking water cooler dispensing warm water near Block E", "Cooler on ground floor of Block E is not chilling water.", "HOSTEL_WATER", TicketPriority.MEDIUM, TicketStatus.ASSIGNED, "student6", 2, "Compressor relay inspection scheduled."),
    ("demo-t-26", "Scholarship portal bank account IFSC update", "My bank branch merged; need to update IFSC code on active scholarship record.", "ADMIN_SCHOLARSHIP", TicketPriority.MEDIUM, TicketStatus.IN_PROGRESS, "student7", 4, "Forwarded cancelled cheque to accounts verifier."),
    ("demo-t-27", "Broken study desk hinge in Central Library Reading Room", "Second desk from the east window wobbles and hinge screw is missing.", "LIB_RESOURCES", TicketPriority.LOW, TicketStatus.OPEN, "student8", 1, None),
    ("demo-t-28", "Corridor AC unit making loud rattling noise in Block C", "Rattling starts whenever compressor kicks in outside Lab C-12.", "MAINT_AC", TicketPriority.MEDIUM, TicketStatus.RESOLVED, "faculty4", 10, "Tightened blower housing mount."),
]


def get_or_create_dept(db, code: str, name: str, description: str) -> tuple[Department, bool]:
    existing = db.execute(select(Department).where(Department.code == code)).scalar_one_or_none()
    if existing:
        return existing, False
    dept = Department(code=code, name=name, description=description, is_confidential_handler=False, is_active=True)
    db.add(dept)
    db.flush()
    return dept, True


def get_or_create_cat(db, code: str, name: str, dept_id: str, default_priority: str) -> tuple[TicketCategory, bool]:
    existing = db.execute(select(TicketCategory).where(TicketCategory.code == code)).scalar_one_or_none()
    if existing:
        return existing, False
    cat = TicketCategory(
        code=code,
        name=name,
        department_id=dept_id,
        default_priority=default_priority,
        requires_confidential_handling=False,
        is_active=True,
    )
    db.add(cat)
    db.flush()
    return cat, True


def get_or_create_user(db, local: str, full_name: str, uni_id: str, role: UserRole, pwd_hash: str) -> tuple[User, bool]:
    email = f"{local}@{DEMO_DOMAIN}"
    existing = db.execute(select(User).where(User.email == email)).scalar_one_or_none()
    if existing:
        return existing, False
    user = User(
        email=email,
        university_id=uni_id,
        full_name=full_name,
        password_hash=pwd_hash,
        role=role,
        is_active=True,
    )
    db.add(user)
    db.flush()
    return user, True


def seed_all(password: str) -> dict[str, int]:
    created = {
        "departments": 0,
        "categories": 0,
        "users": 0,
        "staff_profiles": 0,
        "tickets": 0,
        "ticket_messages": 0,
        "status_history": 0,
        "assignment_history": 0,
        "ai_conversations": 0,
        "ai_messages": 0,
        "ticket_drafts": 0,
    }
    now = datetime.now(timezone.utc)
    pwd_hash = hash_password(password)

    with SessionLocal() as db:
        # 1. Departments & Categories
        depts: dict[str, Department] = {}
        for code, name, desc in DEMO_DEPARTMENTS:
            d, is_new = get_or_create_dept(db, code, name, desc)
            depts[code] = d
            created["departments"] += int(is_new)

        cats: dict[str, TicketCategory] = {}
        for code, name, dept_code, prio in DEMO_CATEGORIES:
            c, is_new = get_or_create_cat(db, code, name, depts[dept_code].id, prio)
            cats[code] = c
            created["categories"] += int(is_new)

        # 2. Users & Staff profiles
        users: dict[str, User] = {}
        for local, name, uid in DEMO_STUDENTS:
            u, is_new = get_or_create_user(db, local, name, uid, UserRole.STUDENT, pwd_hash)
            users[local] = u
            created["users"] += int(is_new)

        for local, name, uid in DEMO_FACULTY:
            u, is_new = get_or_create_user(db, local, name, uid, UserRole.FACULTY, pwd_hash)
            users[local] = u
            created["users"] += int(is_new)

        staff_by_dept: dict[str, User] = {}
        for local, name, uid, dept_code in DEMO_STAFF:
            u, is_new = get_or_create_user(db, local, name, uid, UserRole.STAFF, pwd_hash)
            users[local] = u
            staff_by_dept[dept_code] = u
            created["users"] += int(is_new)

            prof = db.execute(select(StaffProfile).where(StaffProfile.user_id == u.id)).scalar_one_or_none()
            if not prof:
                db.add(
                    StaffProfile(
                        user_id=u.id,
                        department_id=depts[dept_code].id,
                        availability_status=StaffAvailability.AVAILABLE,
                        can_handle_sensitive=False,
                    )
                )
                db.flush()
                created["staff_profiles"] += 1

        adm_local, adm_name, adm_uid = DEMO_ADMIN
        admin_user, is_new = get_or_create_user(db, adm_local, adm_name, adm_uid, UserRole.ADMIN, pwd_hash)
        users[adm_local] = admin_user
        created["users"] += int(is_new)

        # 3. Tickets + lifecycle history + public/internal messages
        tickets_by_key: dict[str, Ticket] = {}
        for idx, (key, title, desc, cat_code, prio, status, req_local, days_ago, staff_note) in enumerate(DEMO_TICKETS, start=1):
            existing = db.execute(select(Ticket).where(Ticket.idempotency_key == key)).scalar_one_or_none()
            if existing:
                tickets_by_key[key] = existing
                continue

            cat = cats[cat_code]
            dept = next(d for d in depts.values() if d.id == cat.department_id)
            requester = users[req_local]
            assigned_staff = staff_by_dept[dept.code] if status != TicketStatus.OPEN else None
            created_at = now - timedelta(days=days_ago, hours=(idx % 7))
            resolved_at = created_at + timedelta(hours=18) if status in (TicketStatus.RESOLVED, TicketStatus.CLOSED) else None
            closed_at = created_at + timedelta(hours=36) if status == TicketStatus.CLOSED else None

            t = Ticket(
                ticket_number=f"CD-DEMO-{idx:04d}",
                title=title,
                description=desc,
                status=status,
                priority=prio,
                category_id=cat.id,
                department_id=dept.id,
                requester_id=requester.id,
                created_by=requester.id,
                assigned_staff_id=assigned_staff.id if assigned_staff else None,
                is_sensitive=False,
                sensitivity_level=SensitivityLevel.STANDARD,
                version=1,
                idempotency_key=key,
                created_at=created_at,
                updated_at=closed_at or resolved_at or (created_at + timedelta(hours=2)),
                resolved_at=resolved_at,
                closed_at=closed_at,
            )
            db.add(t)
            db.flush()
            tickets_by_key[key] = t
            created["tickets"] += 1

            # Initial OPEN history
            db.add(TicketStatusHistory(ticket_id=t.id, from_status=None, to_status=TicketStatus.OPEN.value, changed_by=requester.id, reason="Ticket submitted", created_at=created_at))
            created["status_history"] += 1

            if assigned_staff:
                claim_at = created_at + timedelta(minutes=30)
                db.add(TicketAssignmentHistory(ticket_id=t.id, previous_staff_id=None, new_staff_id=assigned_staff.id, assigned_by=assigned_staff.id, action="CLAIMED", created_at=claim_at))
                created["assignment_history"] += 1
                db.add(TicketStatusHistory(ticket_id=t.id, from_status=TicketStatus.OPEN.value, to_status=TicketStatus.ASSIGNED.value, changed_by=assigned_staff.id, reason="Claimed by department staff", created_at=claim_at))
                created["status_history"] += 1

                if status in (TicketStatus.IN_PROGRESS, TicketStatus.WAITING_FOR_REQUESTER, TicketStatus.RESOLVED, TicketStatus.CLOSED):
                    prog_at = claim_at + timedelta(hours=1)
                    db.add(TicketStatusHistory(ticket_id=t.id, from_status=TicketStatus.ASSIGNED.value, to_status=TicketStatus.IN_PROGRESS.value, changed_by=assigned_staff.id, reason="Work started", created_at=prog_at))
                    created["status_history"] += 1

                    if status == TicketStatus.WAITING_FOR_REQUESTER:
                        db.add(TicketStatusHistory(ticket_id=t.id, from_status=TicketStatus.IN_PROGRESS.value, to_status=TicketStatus.WAITING_FOR_REQUESTER.value, changed_by=assigned_staff.id, reason="Awaiting supporting details", created_at=prog_at + timedelta(hours=1)))
                        created["status_history"] += 1
                    elif status in (TicketStatus.RESOLVED, TicketStatus.CLOSED):
                        db.add(TicketStatusHistory(ticket_id=t.id, from_status=TicketStatus.IN_PROGRESS.value, to_status=TicketStatus.RESOLVED.value, changed_by=assigned_staff.id, reason="Issue resolved", created_at=resolved_at))
                        created["status_history"] += 1
                        if status == TicketStatus.CLOSED:
                            db.add(TicketStatusHistory(ticket_id=t.id, from_status=TicketStatus.RESOLVED.value, to_status=TicketStatus.CLOSED.value, changed_by=assigned_staff.id, reason="Confirmed and closed", created_at=closed_at))
                            created["status_history"] += 1

                # Public staff reply
                pub_body = (
                    "Thank you for reporting this. Our team has reviewed your request and resolved the issue."
                    if status in (TicketStatus.RESOLVED, TicketStatus.CLOSED)
                    else "We have picked up your request and are actively working on it. We will update you shortly."
                )
                db.add(TicketMessage(ticket_id=t.id, sender_id=assigned_staff.id, sender_role=UserRole.STAFF.value, body=pub_body, is_internal_note=False, created_at=claim_at + timedelta(minutes=20)))
                created["ticket_messages"] += 1

                # Requester public reply on active tickets
                if status in (TicketStatus.IN_PROGRESS, TicketStatus.WAITING_FOR_REQUESTER):
                    db.add(TicketMessage(ticket_id=t.id, sender_id=requester.id, sender_role=requester.role.value, body="Thanks for the quick update! Please let me know if you need any more details.", is_internal_note=False, created_at=claim_at + timedelta(hours=2)))
                    created["ticket_messages"] += 1

                # Internal staff-only note
                if staff_note:
                    db.add(TicketMessage(ticket_id=t.id, sender_id=assigned_staff.id, sender_role=UserRole.STAFF.value, body=staff_note, is_internal_note=True, created_at=claim_at + timedelta(minutes=10)))
                    created["ticket_messages"] += 1

        # 4. AI Conversations referencing real indexed knowledge document chunks (never fake citations!)
        lib_doc = db.execute(
            select(KnowledgeDocument).where(
                KnowledgeDocument.source_uri == "phase55c://library-hours",
                KnowledgeDocument.approval_status == DocumentApprovalStatus.APPROVED,
                KnowledgeDocument.ingestion_status == IngestionStatus.INDEXED,
            )
        ).scalar_one_or_none()
        lib_chunk = (
            db.execute(select(DocumentChunk).where(DocumentChunk.document_id == lib_doc.id).limit(1)).scalar_one_or_none()
            if lib_doc
            else None
        )

        demo_student = users["student1"]

        def ensure_conv(title: str, status: ConversationStatus) -> tuple[AIConversation, bool]:
            existing = db.execute(
                select(AIConversation).where(AIConversation.user_id == demo_student.id, AIConversation.title == title)
            ).scalar_one_or_none()
            if existing:
                return existing, False
            c = AIConversation(user_id=demo_student.id, title=title, status=status)
            db.add(c)
            db.flush()
            created["ai_conversations"] += 1
            return c, True

        # Conv 1: Grounded library answer with real citation
        c1, is_new = ensure_conv("[Demo] Library Hours & Citations", ConversationStatus.ACTIVE)
        if is_new:
            u1 = AIMessage(conversation_id=c1.id, sender_type=MessageSenderType.USER, content="What are the Campus Central Library operating hours on weekdays?", processing_status=ProcessingStatus.COMPLETED, requires_claim_lease=False)
            db.add(u1)
            db.flush()
            refs = (
                [{"chunk_id": lib_chunk.id, "document_id": lib_doc.id, "title": lib_doc.title, "chunk_index": lib_chunk.chunk_index, "source_uri": lib_doc.source_uri, "version": lib_doc.version, "excerpt": "Campus Central Library is open Monday through Friday from 8:00 AM to 10:00 PM."}]
                if (lib_doc and lib_chunk)
                else None
            )
            a1 = AIMessage(
                conversation_id=c1.id,
                sender_type=MessageSenderType.ASSISTANT,
                content="Campus Central Library is open Monday through Friday from 8:00 AM to 10:00 PM. Quiet group study rooms are located on the 2nd floor and can be booked at the front desk.",
                processing_status=ProcessingStatus.COMPLETED,
                parent_message_id=u1.id,
                source_references=refs,
                requires_claim_lease=False,
            )
            db.add(a1)
            created["ai_messages"] += 2

        # Conv 2: Clarification requested (no ticket created)
        c2, is_new = ensure_conv("[Demo] Request Needing Clarification", ConversationStatus.AWAITING_CLARIFICATION)
        if is_new:
            u2 = AIMessage(conversation_id=c2.id, sender_type=MessageSenderType.USER, content="I have an issue with my hostel, please help.", processing_status=ProcessingStatus.COMPLETED, requires_claim_lease=False)
            db.add(u2)
            db.flush()
            a2 = AIMessage(
                conversation_id=c2.id,
                sender_type=MessageSenderType.ASSISTANT,
                content="Could you tell me which hostel block and room number this affects, and what specific issue you are experiencing?",
                processing_status=ProcessingStatus.COMPLETED,
                parent_message_id=u2.id,
                analysis_metadata={"needs_clarification": True, "clarification_questions": ["Which hostel block and room number?", "What specific issue are you experiencing?"]},
                requires_claim_lease=False,
            )
            db.add(a2)
            created["ai_messages"] += 2

        # Conv 3: Confirmed ticket draft linked to seeded ticket demo-t-01
        c3, is_new = ensure_conv("[Demo] Hostel Water Issue (Ticket Confirmed)", ConversationStatus.ESCALATED_TO_TICKET)
        if is_new:
            linked_t = tickets_by_key["demo-t-01"]
            linked_t.source_conversation_id = c3.id
            u3 = AIMessage(conversation_id=c3.id, sender_type=MessageSenderType.USER, content="There is very low water pressure on the 3rd floor of Hostel Block C since yesterday.", processing_status=ProcessingStatus.COMPLETED, requires_claim_lease=False)
            db.add(u3)
            db.flush()
            a3 = AIMessage(
                conversation_id=c3.id,
                sender_type=MessageSenderType.ASSISTANT,
                content="I have prepared a Hostel Affairs support ticket draft for the water pressure issue. Please confirm to submit it.",
                processing_status=ProcessingStatus.COMPLETED,
                parent_message_id=u3.id,
                requires_claim_lease=False,
            )
            db.add(a3)
            db.add(
                TicketDraft(
                    conversation_id=c3.id,
                    source_message_id=u3.id,
                    user_id=demo_student.id,
                    proposed_title=linked_t.title,
                    proposed_description=linked_t.description,
                    recommended_category_id=linked_t.category_id,
                    recommended_department_id=linked_t.department_id,
                    is_sensitive=False,
                    status=TicketDraftStatus.CONFIRMED,
                    confirmed_ticket_id=linked_t.id,
                )
            )
            created["ai_messages"] += 2
            created["ticket_drafts"] += 1

        # Conv 4: Pending ticket draft ready to confirm live during demo!
        c4, is_new = ensure_conv("[Demo] Pending Ticket Draft (Ready to Confirm)", ConversationStatus.ACTIVE)
        if is_new:
            u4 = AIMessage(conversation_id=c4.id, sender_type=MessageSenderType.USER, content="The Wi-Fi access point outside Hostel Block C room 312 is blinking red and has no internet.", processing_status=ProcessingStatus.COMPLETED, requires_claim_lease=False)
            db.add(u4)
            db.flush()
            a4 = AIMessage(
                conversation_id=c4.id,
                sender_type=MessageSenderType.ASSISTANT,
                content="This requires IT Support inspection. I prepared a ticket draft below—click Confirm & Create Ticket when you are ready.",
                processing_status=ProcessingStatus.COMPLETED,
                parent_message_id=u4.id,
                requires_claim_lease=False,
            )
            db.add(a4)
            db.add(
                TicketDraft(
                    conversation_id=c4.id,
                    source_message_id=u4.id,
                    user_id=demo_student.id,
                    proposed_title="No Wi-Fi signal near Hostel Block C room 312",
                    proposed_description="Access point outside room 312 is blinking red with no internet access.",
                    recommended_category_id=cats["IT_WIFI"].id,
                    recommended_department_id=depts["IT"].id,
                    is_sensitive=False,
                    status=TicketDraftStatus.PENDING_CONFIRMATION,
                )
            )
            created["ai_messages"] += 2
            created["ticket_drafts"] += 1

        # Conv 5: Simple informational conversation requiring no ticket
        c5, is_new = ensure_conv("[Demo] Study Room Booking Info", ConversationStatus.ACTIVE)
        if is_new:
            u5 = AIMessage(conversation_id=c5.id, sender_type=MessageSenderType.USER, content="Where can I book a quiet group study room?", processing_status=ProcessingStatus.COMPLETED, requires_claim_lease=False)
            db.add(u5)
            db.flush()
            a5 = AIMessage(
                conversation_id=c5.id,
                sender_type=MessageSenderType.ASSISTANT,
                content="Quiet group study rooms are located on the 2nd floor of the Campus Central Library and can be booked at the front desk.",
                processing_status=ProcessingStatus.COMPLETED,
                parent_message_id=u5.id,
                requires_claim_lease=False,
            )
            db.add(a5)
            created["ai_messages"] += 2

        db.commit()
    return created


def main() -> None:
    password = os.environ.get("CAMPUSDESK_DEMO_PASSWORD", "").strip()
    if len(password) < 8:
        print(
            "ERROR: Set CAMPUSDESK_DEMO_PASSWORD (min 8 chars, upper/lower/digit/special) before running.",
            file=sys.stderr,
        )
        sys.exit(1)

    counts = seed_all(password)
    print("Demo seed complete (records newly created in this run):")
    for k, v in counts.items():
        print(f"  {k}: {v}")


if __name__ == "__main__":
    main()
