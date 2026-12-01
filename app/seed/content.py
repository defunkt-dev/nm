"""Fictional demo patients and documents (R-SEED-01/02). All names and details are invented.

Placeholders: {soc} SOC date, {f2f} F2F date, {signed} signature date, {today} today. Format MM/DD/YYYY.
"""

V1_PHYSICIAN = """PHYSICIAN ORDER AND FACE-TO-FACE ENCOUNTER
Patient: Harold Brennan    DOB: 03/14/1947    MRN: MRN-10421
Physician: Elena Ruiz, MD (Internal Medicine)
Face-to-face encounter date: {f2f}

Reason for encounter: Follow-up after 4-day hospitalization for hyperglycemia and fall at home.
Clinical findings: Type 2 diabetes with worsening numbness and burning in both feet; monofilament sensation
absent bilaterally. A1c 9.8%. New basal-bolus insulin regimen started in hospital. COPD stable on
tiotropium; dyspnea with moderate exertion. LDL 162 on atorvastatin.

Primary diagnosis: Type 2 diabetes mellitus with diabetic polyneuropathy
Secondary diagnoses:
- Chronic obstructive pulmonary disease
- Hyperlipidemia
- Long-term (current) use of insulin

Homebound status: Patient is homebound. Unsteady gait from neuropathy, requires a walker and the
assistance of another person to leave home; leaving home requires a considerable and taxing effort.

Plan / Orders: I recommend and order home health skilled nursing 2x/week for 4 weeks for diabetic
teaching (insulin administration, glucose monitoring), foot care and neuropathy safety, medication
management, and COPD symptom monitoring. Physical therapy evaluation for gait and fall prevention.

I certify that this patient is under my care and that I had a face-to-face encounter with the patient
related to the primary reason for home health care.

Electronically signed by Elena Ruiz, MD on {signed}
"""

V1_NURSE = """SOC visit. 79 y/o male lives with wife. Alert, oriented x3.
Diabetes: fasting glucose 212 this morning per home log; patient unsure of insulin dosing, drew up
wrong dose of lispro during teach-back. Reinforced basal-bolus schedule. Reports constant numbness and
burning in both feet, worse at night; monofilament absent both feet; skin intact, no wounds.
Respiratory: COPD - uses tiotropium daily; SpO2 93% RA at rest, 89% after walking 20 ft, recovers in 2 min.
Lipids: takes atorvastatin 40 mg nightly.
Mobility: ambulates with front-wheeled walker, unsteady, near-fall in bathroom last week.
Vitals: BP 132/78, HR 84, RR 20, T 98.1.
Plan: SN 2w4 for insulin teaching, foot care, med management; PT eval requested."""

V2_PHYSICIAN = """PHYSICIAN ORDER AND FACE-TO-FACE ENCOUNTER
Patient: Ruth Calloway    DOB: 07/02/1941    MRN: MRN-10587
Physician: Samuel Achebe, MD (Family Medicine)
Face-to-face encounter date: {f2f}

Reason for encounter: Sacral wound identified after 9-day hospital stay.
Clinical findings: Full-thickness sacral pressure ulcer with visible subcutaneous fat, no bone or
tendon exposed. Moderate serous drainage. No signs of infection.

Primary diagnosis: Pressure ulcer of sacral region, stage 3
Secondary diagnoses: None listed

Homebound status: Patient is homebound; bedbound most of the day and requires two-person assistance
to leave home.

Plan / Orders: I recommend and order home health skilled nursing 3x/week for 4 weeks for wound care
(cleanse with normal saline, apply calcium alginate, cover with foam dressing), pressure offloading
and caregiver teaching.

Electronically signed by Samuel Achebe, MD on {signed}
"""

V2_NURSE = """SOC visit. 85 y/o female, lives alone, daughter visits daily.
Wound: stage 3 pressure injury sacrum, 3.2 cm x 2.5 cm x 0.6 cm, wound bed 80% red granulation,
20% yellow slough, moderate serous drainage, periwound intact. Dressing changed per order.
Patient states she has COPD and uses her albuterol inhaler about twice a day; short of breath walking
to the bathroom. Lungs: scattered expiratory wheezes. SpO2 92% RA.
Nutrition: poor appetite, eating ~50% of meals.
Vitals: BP 118/70, HR 92, RR 22, T 98.6.
Plan: SN 3w4 wound care; offloading cushion ordered; dietitian referral suggested."""

V3_PHYSICIAN = """PHYSICIAN ORDER AND FACE-TO-FACE ENCOUNTER
Patient: Walter Hensley    DOB: 11/23/1950    MRN: MRN-10612
Physician: Marcus Feld, MD (Pulmonology)
Face-to-face encounter date: {f2f}

Reason for encounter: Discharge follow-up after admission for COPD exacerbation.
Clinical findings: Increased dyspnea, productive cough, wheezing; completing prednisone taper and
azithromycin. Type 2 diabetes, diet and metformin controlled; glucose elevated on steroids.
Hypertension controlled on lisinopril.

Primary diagnosis: Chronic obstructive pulmonary disease with acute exacerbation
Secondary diagnoses:
- Type 2 diabetes mellitus without complications
- Essential hypertension

Homebound status: Patient is homebound; severe dyspnea on exertion, cannot walk more than 15 feet
without stopping, requires assistance to leave home.

Plan / Orders: I recommend and order home health skilled nursing 2x/week for 3 weeks for respiratory
assessment, inhaler and nebulizer teaching, steroid-related glucose monitoring and medication management.

Physician signature: ______________________________    Date: ______________
"""

V3_NURSE = """SOC visit. 75 y/o male lives with son.
Resp: dyspnea on exertion, walks 12 ft before stopping; productive cough with white sputum; expiratory
wheezes bilaterally; SpO2 90% RA at rest. Using nebulizer 4x/day, inhaler technique poor - re-taught.
Endocrine: on metformin; fingerstick glucose 246 (on prednisone taper).
CV: BP 146/88 on lisinopril, HR 96.
Plan: SN 2w3 for respiratory assessment, inhaler/neb teaching, glucose monitoring."""

V3_SIGNED_F2F = V3_PHYSICIAN.replace(
    "Physician signature: ______________________________    Date: ______________",
    "Electronically signed by Marcus Feld, MD on {today}",
)

V4_PHYSICIAN = """PHYSICIAN ORDER AND FACE-TO-FACE ENCOUNTER
Patient: Evelyn Marsh    DOB: 05/30/1944    MRN: MRN-10733
Physician: Elena Ruiz, MD (Internal Medicine)
Face-to-face encounter date: {f2f}

Reason for encounter: Post-discharge visit after admission for fluid overload.
Clinical findings: Long-standing hypertension. Chronic diastolic heart failure, EF 60%, discharged on
increased furosemide; 2+ bilateral ankle edema. Chronic kidney disease stage 3a, eGFR 52.

Primary diagnosis: Chronic diastolic (congestive) heart failure
Secondary diagnoses:
- Hypertension
- Chronic kidney disease, stage 3a

Homebound status: Patient is homebound; dyspnea and fatigue after 20 feet, requires assistance and a
cane to leave home.

Plan / Orders: I recommend and order home health skilled nursing 2x/week for 4 weeks for heart failure
management (daily weights, diuretic teaching, low-sodium diet), BP monitoring and renal-safe medication review.

Electronically signed by Elena Ruiz, MD on {signed}
"""

V4_NURSE_SAMPLE = """SOC visit. 82 y/o female lives alone, son nearby.
CV: weight 168 lb, up 3 lb since discharge 4 days ago; 2+ pitting edema both ankles; crackles at
bilateral bases; dyspnea after walking 20 ft. Taking furosemide 40 mg BID - missed 2 doses this week.
BP 158/92, HR 88. Reviewed low-sodium diet; patient eats canned soups daily.
Renal: most recent labs show eGFR 52; reviewed avoiding NSAIDs.
Mobility: uses a cane, fatigues quickly.
Plan: SN 2w4 for HF management, daily weights log, diuretic adherence, BP monitoring."""

# key, patient (name, dob, mrn), physician name, nurse name, SOC offset days (from today),
# F2F offset days (relative to SOC), signature offset (relative to F2F)
VISITS = [
    {"key": "v1", "patient": ("Harold Brennan", "1947-03-14", "MRN-10421"), "physician": "Elena Ruiz, MD",
     "nurse": "Amy Lindqvist, RN", "soc": -2, "f2f": -6, "signed": 1, "physician_doc": V1_PHYSICIAN,
     "nurse_notes": V1_NURSE, "clock_started_bh_ago": 20},
    {"key": "v2", "patient": ("Ruth Calloway", "1941-07-02", "MRN-10587"), "physician": "Samuel Achebe, MD",
     "nurse": "Jordan Pike, RN", "soc": -3, "f2f": -5, "signed": 0, "physician_doc": V2_PHYSICIAN,
     "nurse_notes": V2_NURSE, "clock_started_bh_ago": 42},
    {"key": "v3", "patient": ("Walter Hensley", "1950-11-23", "MRN-10612"), "physician": "Marcus Feld, MD",
     "nurse": "Amy Lindqvist, RN", "soc": -4, "f2f": -3, "signed": None, "physician_doc": V3_PHYSICIAN,
     "nurse_notes": V3_NURSE, "clock_started_bh_ago": 52},
    {"key": "v4", "patient": ("Evelyn Marsh", "1944-05-30", "MRN-10733"), "physician": "Elena Ruiz, MD",
     "nurse": "Jordan Pike, RN", "soc": 0, "f2f": -7, "signed": 1, "physician_doc": V4_PHYSICIAN,
     "nurse_notes": None, "clock_started_bh_ago": None},
]
