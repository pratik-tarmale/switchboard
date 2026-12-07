"""Independent split='dev' task suite for Stage 4D empirical E/F calibration.

Every task belongs strictly to synthetic ``split='dev'`` document families, is
disjoint from the 4 ``switchboard_dev_v1`` Stage 3C matched live smoke tasks, and
must never include or leak held-out ``bench-v1`` tasks.
"""

from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal
from typing import Literal

from switchboard.executors.retrieval import CorpusDocument, CorpusPassage, FrozenCorpus
from switchboard.planner import WorkflowKind


@dataclass(frozen=True)
class DevCalibrationTask:
    """Single independent development-only task paired with its scoped dev sub-corpus."""

    task_id: str
    split: Literal["dev"]
    calibration_family: str
    workflow_kind: WorkflowKind
    query: str
    corpus: FrozenCorpus
    expected_amount: str | None = None
    expected_numbers: tuple[str, ...] = ()

    def __post_init__(self) -> None:
        if self.split != "dev":
            raise ValueError(
                f"DevCalibrationTask strictly requires split='dev', got {self.split!r}"
            )
        for marker in ("held_out", "heldout", "bench_test"):
            if marker in self.task_id.lower() or marker in self.calibration_family.lower():
                raise ValueError(f"Task leaks held-out marker: {self.task_id!r}")
        if self.workflow_kind == WorkflowKind.W1 and self.expected_amount is None:
            raise ValueError(f"W1 task {self.task_id} requires expected_amount")
        if self.workflow_kind == WorkflowKind.W2 and not self.expected_numbers:
            raise ValueError(f"W2 task {self.task_id} requires expected_numbers")


def _build_w1_attendance_task(
    idx: int,
    *,
    cal_family: str,
    title: str,
    min_pct: int,
    base_fee: str,
    per_lab: str,
    cap: str,
    missed: int,
) -> DevCalibrationTask:
    base_d = Decimal(base_fee)
    per_d = Decimal(per_lab)
    cap_d = Decimal(cap)
    expected = min(cap_d, base_d + per_d * Decimal(missed)).quantize(Decimal("0.01"))
    doc_id = f"dev_w1_{cal_family}_v1"
    p0_text = (
        f"Under the {title}, enrolled students must satisfy at least {min_pct} percent practical "
        "attendance per academic block. Documented clinical or bereavement excuses permit "
        "supervised makeup bench scheduling through the departmental coordinator prior to final "
        "grade certification, subject to laboratory safety briefing completion and space checks."
    )
    p1_text = (
        f"For approved makeup bench condonation under the {title}, the bursar assesses a fixed "
        f"base processing fee of {base_fee} USD plus {per_lab} USD per missed laboratory module, "
        f"with total condonation charges capped at {cap} USD per academic term regardless of extra "
        "safety orientation hours or scheduling adjustments."
    )
    doc = CorpusDocument(
        doc_id=doc_id,
        title=title,
        doc_family="attendance_policy",
        workflow_kinds=(WorkflowKind.W1,),
        source_uri=f"corpus://dev_cal/w1/{cal_family}",
        version="v1",
        passages=(
            CorpusPassage(
                passage_id=f"{doc_id}_p0",
                doc_id=doc_id,
                section_heading="Attendance Eligibility & Scheduling",
                ordinal=0,
                text=p0_text,
            ),
            CorpusPassage(
                passage_id=f"{doc_id}_p1",
                doc_id=doc_id,
                section_heading="Approved Condonation Fee Schedule",
                ordinal=1,
                text=p1_text,
            ),
        ),
    )
    corpus = FrozenCorpus(
        corpus_id=f"dev_cal_{doc_id}",
        corpus_kind="dev_synthetic",
        documents=(doc,),
    )
    return DevCalibrationTask(
        task_id=f"dev_w1_att_{idx:02d}_{cal_family}",
        split="dev",
        calibration_family=cal_family,
        workflow_kind=WorkflowKind.W1,
        query=(
            f"Calculate the approved {title} makeup condonation fee for {missed} missed "
            "laboratory modules."
        ),
        corpus=corpus,
        expected_amount=f"{expected:.2f}",
    )


def _build_w1_refund_task(
    idx: int,
    *,
    cal_family: str,
    title: str,
    pct: int,
    deduction: str,
    tuition_paid: str,
) -> DevCalibrationTask:
    paid_d = Decimal(tuition_paid)
    pct_d = Decimal(pct)
    ded_d = Decimal(deduction)
    expected = max(Decimal("0.00"), (paid_d * pct_d / Decimal("100")) - ded_d).quantize(
        Decimal("0.01")
    )
    doc_id = f"dev_w1_{cal_family}_v1"
    p0_text = (
        f"Under the {title}, official early withdrawal requests filed before the add-drop "
        f"deadline receive a {pct} percent refund of paid tuition minus a non-refundable "
        f"administrative registration deduction of {deduction} USD. All withdrawal forms require "
        "registrar timestamp verification and student ledger clearance before bursar disbursement."
    )
    p1_text = (
        f"Late petitions filed under the {title} after midterm census receive zero tuition "
        f"reimbursement; the {deduction} USD administrative processing charge covers transcript "
        "archiving, advisor sign-off, and federal loan recalculation paperwork across the term."
    )
    doc = CorpusDocument(
        doc_id=doc_id,
        title=title,
        doc_family="tuition_refund",
        workflow_kinds=(WorkflowKind.W1,),
        source_uri=f"corpus://dev_cal/w1/{cal_family}",
        version="v1",
        passages=(
            CorpusPassage(
                passage_id=f"{doc_id}_p0",
                doc_id=doc_id,
                section_heading="Early Withdrawal Refund Rate",
                ordinal=0,
                text=p0_text,
            ),
            CorpusPassage(
                passage_id=f"{doc_id}_p1",
                doc_id=doc_id,
                section_heading="Post-Census Restrictions & Administrative Fee",
                ordinal=1,
                text=p1_text,
            ),
        ),
    )
    corpus = FrozenCorpus(
        corpus_id=f"dev_cal_{doc_id}",
        corpus_kind="dev_synthetic",
        documents=(doc,),
    )
    return DevCalibrationTask(
        task_id=f"dev_w1_ref_{idx:02d}_{cal_family}",
        split="dev",
        calibration_family=cal_family,
        workflow_kind=WorkflowKind.W1,
        query=(
            f"Compute the {title} early withdrawal {pct} percent refund on "
            f"{tuition_paid} USD tuition paid."
        ),
        corpus=corpus,
        expected_amount=f"{expected:.2f}",
    )


def _build_w2_task(
    idx: int,
    *,
    cal_family: str,
    title: str,
    p0_heading: str,
    p0_text: str,
    p1_heading: str,
    p1_text: str,
    query: str,
    expected_numbers: tuple[str, ...],
) -> DevCalibrationTask:
    doc_id = f"dev_w2_{cal_family}_v1"
    doc = CorpusDocument(
        doc_id=doc_id,
        title=title,
        doc_family=cal_family,
        workflow_kinds=(WorkflowKind.W2,),
        source_uri=f"corpus://dev_cal/w2/{cal_family}",
        version="v1",
        passages=(
            CorpusPassage(
                passage_id=f"{doc_id}_p0",
                doc_id=doc_id,
                section_heading=p0_heading,
                ordinal=0,
                text=p0_text,
            ),
            CorpusPassage(
                passage_id=f"{doc_id}_p1",
                doc_id=doc_id,
                section_heading=p1_heading,
                ordinal=1,
                text=(
                    f"{p1_text} Compliance checks and schedule exceptions under the {title} are "
                    "posted quarterly by operations staff alongside facility sign-in sheets and "
                    "departmental safety manuals for registered student access."
                ),
            ),
        ),
    )
    corpus = FrozenCorpus(
        corpus_id=f"dev_cal_{doc_id}",
        corpus_kind="dev_synthetic",
        documents=(doc,),
    )
    return DevCalibrationTask(
        task_id=f"dev_w2_{idx:02d}_{cal_family}",
        split="dev",
        calibration_family=cal_family,
        workflow_kind=WorkflowKind.W2,
        query=query,
        corpus=corpus,
        expected_numbers=expected_numbers,
    )


def build_dev_calibration_tasks() -> tuple[DevCalibrationTask, ...]:
    """Return 36 independent split='dev' calibration tasks (18 W1 + 18 W2)."""
    w1_attendance_specs = [
        ("nursing_practicum", "Nursing Practicum Policy", 85, "30.00", "20.00", "110.00", 2),
        (
            "chemistry_bench",
            "Chemistry Safety Condonation Policy",
            80,
            "15.00",
            "12.00",
            "75.00",
            3,
        ),
        (
            "robotics_studio",
            "Robotics Studio Attendance Policy",
            75,
            "40.00",
            "18.00",
            "120.00",
            5,
        ),
        ("photonics_lab", "Photonics Optics Lab Policy", 80, "20.00", "25.00", "90.00", 2),
        ("wetlab_bio", "Molecular Wetlab Attendance Policy", 75, "35.00", "15.00", "80.00", 4),
        ("cleanroom_fab", "Cleanroom Fabrication Policy", 90, "50.00", "30.00", "150.00", 2),
        (
            "acoustics_workshop",
            "Acoustics Workshop Attendance Policy",
            70,
            "18.00",
            "14.00",
            "70.00",
            3,
        ),
        ("drafting_studio", "Architecture Drafting Policy", 75, "22.00", "16.00", "85.00", 2),
        (
            "foundry_metallurgy",
            "Foundry Metallurgy Lab Policy",
            85,
            "45.00",
            "20.00",
            "105.00",
            4,
        ),
    ]
    w1_refund_specs = [
        ("summer_engineering", "Summer Engineering Withdrawal Schedule", 80, "40.00", "1500.00"),
        ("evening_certificate", "Evening Certificate Refund Policy", 75, "35.00", "1200.00"),
        ("doctoral_seminar", "Doctoral Seminar Withdrawal Schedule", 90, "60.00", "3000.00"),
        ("exec_modular", "Executive Modular Tuition Refund Policy", 85, "75.00", "4000.00"),
        ("exchange_term", "Exchange Term Tuition Refund Schedule", 70, "45.00", "2200.00"),
        ("conservatory_music", "Conservatory Studio Refund Policy", 60, "30.00", "1800.00"),
        ("language_immersion", "Language Immersion Withdrawal Schedule", 80, "25.00", "1000.00"),
        ("arch_fieldwork", "Architectural Fieldwork Refund Policy", 50, "55.00", "2600.00"),
        ("marine_station", "Marine Station Term Refund Schedule", 85, "50.00", "2000.00"),
    ]
    w2_specs = [
        (
            "shuttle_pass",
            "Campus Transit & Shuttle Handbook",
            "Evening Shuttle Frequency",
            (
                "North Loop campus shuttles depart every 12 minutes during weekday evenings and "
                "permit up to 4 guest rides per student per semester with an active transit badge."
            ),
            "Weekend Express",
            (
                "Weekend express coaches run every 30 minutes and require boarding 5 minutes "
                "prior to departure."
            ),
            "How often do weekday evening shuttles depart and how many guest rides are permitted?",
            ("12", "4"),
        ),
        (
            "thesis_archive",
            "Graduate Thesis Binding Guidelines",
            "Print Deposit Quotas",
            (
                "Master candidates must submit 2 archival cotton-paper copies within 21 calendar "
                "days of oral defense approval, accompanied by a signed digital release waiver."
            ),
            "Embargo Extensions",
            (
                "Optional confidentiality embargoes last 12 months and may be renewed once for "
                "6 additional months."
            ),
            "How many archival print copies are required and within how many calendar days?",
            ("2", "21"),
        ),
        (
            "makerspace_3d",
            "Makerspace Fabrication Manual",
            "Filament & Print Limits",
            (
                "Students may queue 3 active fabrication jobs totaling at most 250 grams of PLA "
                "filament per week, subject to bed calibration verification before starting."
            ),
            "Overnight Prints",
            (
                "Unattended builds longer than 8 hours require steel enclosure latches and "
                "fire-watch clearance."
            ),
            "How many active fabrication jobs and max PLA filament grams are allowed weekly?",
            ("3", "250"),
        ),
        (
            "chem_lockers",
            "Organic Chemistry Locker Guide",
            "Breakage Deposit Rules",
            (
                "Assigned bench glassware lockers carry a refundable 45 USD breakage deposit and "
                "hold up to 18 serialized volumetric components checked out each fall."
            ),
            "Key Replacement",
            "Lost brass keys incur a 15 USD core-reset charge deducted at checkout inspection.",
            (
                "What is the glassware breakage deposit in USD and how many serialized "
                "components fit in a locker?"
            ),
            ("45", "18"),
        ),
        (
            "aquatics_lanes",
            "University Aquatics Center Rules",
            "Lap Swim Reservations",
            (
                "Olympic lap lanes accommodate 2 swimmers per lane for 45 minute sessions booked "
                "up to 3 days ahead through the recreation portal."
            ),
            "Lap Swim Etiquette",
            (
                "Deck swimmers using lap lanes must rinse before entry; dry saunas operate "
                "below 85 degrees Celsius."
            ),
            "How many swimmers share each lap lane and how long is each swim session in minutes?",
            ("2", "45"),
        ),
        (
            "media_mics",
            "Broadcast Studio Equipment Loan FAQ",
            "Condenser Microphone Quotas",
            (
                "Journalism fellows may check out up to 4 wireless lapel microphones for 72 hours "
                "with a 10 USD daily late fee after expiration."
            ),
            "Editing Booths",
            "Acoustic mixing booths allow 2 editors simultaneously for max 6 hours per booking.",
            "How many wireless lapel microphones may be checked out and for how many hours?",
            ("4", "72"),
        ),
        (
            "bike_cages",
            "Commuter Bike Enclosure Guidelines",
            "Secure Access Permits",
            (
                "Covered bicycle enclosures cost 20 USD annually and hold up to 60 racks per "
                "courtyard under 24 hour keycard monitoring."
            ),
            "Abandoned Cycles",
            (
                "Untagged bicycles parked longer than 30 days receive removal notices prior "
                "to auction."
            ),
            (
                "What is the annual bicycle enclosure fee in USD and how many racks are in each "
                "courtyard?"
            ),
            ("20", "60"),
        ),
        (
            "honors_audit",
            "Honors Colloquium Registration Handbook",
            "Cross-Department Auditing",
            (
                "Juniors maintaining a 3.6 GPA may audit 1 interdisciplinary seminar per semester "
                "without paying extra credit surcharges above 18 credits."
            ),
            "Audit Drop Deadlines",
            (
                "Students auditing interdisciplinary seminars revert at week 4 unless faculty "
                "submit signed logs."
            ),
            (
                "What minimum GPA is needed to audit seminars and how many seminars may be audited "
                "per semester?"
            ),
            ("3.6", "1"),
        ),
        (
            "greenhouse_bays",
            "Botany Conservatory Operations Guide",
            "Experimental Planter Bays",
            (
                "Research teams receive 6 bench bays maintained at 22 degrees Celsius with "
                "automated misting every 4 hours across the photoperiod cycle."
            ),
            "Pest Protocols",
            "Biological mites are released every 14 days to avoid chemical spray contamination.",
            "How many bench bays are assigned to teams and at what temperature in Celsius?",
            ("6", "22"),
        ),
        (
            "observatory_bookings",
            "Campus Rooftop Observatory Manual",
            "Dome Telescope Scheduling",
            (
                "Qualified student observers may reserve the 16 inch reflector dome for 3 "
                "consecutive hours after passing a 40 minute alignment practical."
            ),
            "Dome Weather Cancellations",
            (
                "Weather aborts for telescope dome sessions occurring past 60 percent cloud "
                "cover refund tokens."
            ),
            (
                "What diameter telescope in inches is in the dome and for how many hours may "
                "it be reserved?"
            ),
            ("16", "3"),
        ),
        (
            "kiln_firing",
            "Ceramics Studio Kiln Manual",
            "Cone 6 Firing Quotas",
            (
                "Studio majors receive 5 shelf-tier firings per term reaching 1220 degrees "
                "Celsius over an 11 hour controlled ramp and soak schedule."
            ),
            "Firing & Glaze Rules",
            (
                "Lead-bearing raw oxides remain strictly prohibited during shelf-tier kiln "
                "firings inside studio bins."
            ),
            (
                "How many shelf-tier firings are granted per term and what temperature in "
                "Celsius do they reach?"
            ),
            ("5", "1220"),
        ),
        (
            "language_headsets",
            "Phonetics & Language Lab FAQ",
            "Acoustic Headset Loans",
            (
                "Enrolled linguistics students borrow digital headsets for 90 minutes inside "
                "booth zones seating up to 24 learners per seminar section."
            ),
            "Software Updates",
            "Waveform annotation workstations reboot nightly at 0200 hours for backup indexing.",
            (
                "For how many minutes are digital headsets borrowed and how many learners fit "
                "per section?"
            ),
            ("90", "24"),
        ),
        (
            "food_pantry",
            "Student Nutrition Pantry Guidelines",
            "Weekly Grocery Allocations",
            (
                "Registered cardholders select up to 8 pantry staples and 3 pounds of fresh "
                "produce twice per week with zero fee or income disclosure."
            ),
            "Cold Storage",
            "Refrigerated dairy shelves restock every Tuesday morning at 9 hours local time.",
            "How many pantry staples and how many pounds of fresh produce may cardholders select?",
            ("8", "3"),
        ),
        (
            "grad_carrels",
            "Humanities Research Carrel Handbook",
            "Lockable Study Carrels",
            (
                "Dissertation writers qualify for 90 day renewable carrel assignments "
                "accommodating up to 15 non-circulating reference volumes inside each cabinet."
            ),
            "Inspection Audits",
            "Librarians sweep unsecured overnight food containers every Friday afternoon.",
            (
                "How many days is a study carrel assignment and how many reference volumes fit "
                "per cabinet?"
            ),
            ("90", "15"),
        ),
        (
            "drone_airfield",
            "Autonomous UAV Test Net Rules",
            "Flight Window Ceilings",
            (
                "Calibrated micro-quadrotors under 500 grams may fly up to 25 meters altitude "
                "inside the safety net during 60 minute supervised slots."
            ),
            "Battery Logs",
            "Swollen LiPo packs above 40 degrees Celsius must enter sand buckets immediately.",
            "What maximum drone mass in grams and altitude ceiling in meters apply inside the net?",
            ("500", "25"),
        ),
        (
            "poster_print",
            "Academic Print Shop Standards",
            "Large Format Symposium Prints",
            (
                "Conference presenters receive 2 subsidized matte prints measuring 36 inches wide "
                "with a 24 hour standard turnaround window."
            ),
            "Print Rush Surcharges",
            (
                "Same-day expedited plotting for conference prints incurs a 12 USD setup "
                "surcharge paid by grant code."
            ),
            "How many subsidized conference prints are allowed and what width in inches applies?",
            ("2", "36"),
        ),
        (
            "microfilm_vault",
            "Special Collections Microfilm FAQ",
            "Archival Reel Viewing",
            (
                "Visiting researchers request 5 historical newspaper reels per call slip reviewed "
                "across 4 illuminated optical readers in Room 210."
            ),
            "Digitization Scans",
            "PDF exports above 50 pages require staff copyright review taking 3 business days.",
            (
                "How many microfilm reels may be requested per slip and how many optical readers "
                "exist?"
            ),
            ("5", "4"),
        ),
        (
            "battery_bays",
            "Formula Electric Charging Bay Guide",
            "High-Voltage Storage Rules",
            (
                "Student drivetrain teams lock lithium packs capped at 48 volts inside fireproof "
                "bunkers holding at most 4 charging carts per bay."
            ),
            "Thermal Cutoffs",
            "Infrared monitors trigger ventilation fans whenever cabinet air hits 38 degrees.",
            "What voltage cap in volts and max charging carts per bay govern battery bunkers?",
            ("48", "4"),
        ),
    ]

    tasks: list[DevCalibrationTask] = []
    for idx, att_spec in enumerate(w1_attendance_specs, start=1):
        tasks.append(
            _build_w1_attendance_task(
                idx,
                cal_family=att_spec[0],
                title=att_spec[1],
                min_pct=att_spec[2],
                base_fee=att_spec[3],
                per_lab=att_spec[4],
                cap=att_spec[5],
                missed=att_spec[6],
            )
        )
    for idx, ref_spec in enumerate(w1_refund_specs, start=10):
        tasks.append(
            _build_w1_refund_task(
                idx,
                cal_family=ref_spec[0],
                title=ref_spec[1],
                pct=ref_spec[2],
                deduction=ref_spec[3],
                tuition_paid=ref_spec[4],
            )
        )
    for idx, w2_spec in enumerate(w2_specs, start=1):
        tasks.append(
            _build_w2_task(
                idx,
                cal_family=w2_spec[0],
                title=w2_spec[1],
                p0_heading=w2_spec[2],
                p0_text=w2_spec[3],
                p1_heading=w2_spec[4],
                p1_text=w2_spec[5],
                query=w2_spec[6],
                expected_numbers=w2_spec[7],
            )
        )
    return tuple(tasks)


__all__ = ["DevCalibrationTask", "build_dev_calibration_tasks"]
