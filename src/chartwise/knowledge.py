"""Clinical reference data: drugs, conditions, labs, allergy classes and interactions.

A small, hand-curated subset for a synthetic demo, not a drug database. A production system would load RxNorm,
ICD-10-CM and a licensed interaction source; the shapes below are what those would be mapped to. Interaction
entries name the kind of source they come from (FDA prescribing information) so a reviewer can check them.
"""

from __future__ import annotations

from dataclasses import dataclass, field


@dataclass(frozen=True)
class Drug:
    name: str  # generic ingredient, lower case
    drug_class: str
    brands: tuple[str, ...] = ()
    strengths: tuple[str, ...] = ()  # as written, e.g. "500 mg"
    form: str = "tablet"
    allergy_classes: tuple[str, ...] = ()  # allergy groups this drug belongs to


DRUGS: tuple[Drug, ...] = (
    Drug("metformin", "biguanide", ("Glucophage",), ("500 mg", "850 mg", "1000 mg")),
    Drug("lisinopril", "ACE inhibitor", ("Zestril", "Prinivil"), ("5 mg", "10 mg", "20 mg", "40 mg")),
    Drug("losartan", "angiotensin receptor blocker", ("Cozaar",), ("25 mg", "50 mg", "100 mg")),
    Drug("amlodipine", "calcium channel blocker", ("Norvasc",), ("2.5 mg", "5 mg", "10 mg")),
    Drug("atorvastatin", "statin", ("Lipitor",), ("10 mg", "20 mg", "40 mg", "80 mg")),
    Drug("simvastatin", "statin", ("Zocor",), ("10 mg", "20 mg", "40 mg")),
    Drug("rosuvastatin", "statin", ("Crestor",), ("5 mg", "10 mg", "20 mg")),
    Drug("metoprolol succinate", "beta blocker", ("Toprol XL",), ("25 mg", "50 mg", "100 mg")),
    Drug("carvedilol", "beta blocker", ("Coreg",), ("3.125 mg", "6.25 mg", "12.5 mg", "25 mg")),
    Drug("levothyroxine", "thyroid hormone", ("Synthroid", "Levoxyl"), ("25 mcg", "50 mcg", "75 mcg", "100 mcg")),
    Drug("omeprazole", "proton pump inhibitor", ("Prilosec",), ("20 mg", "40 mg"), "capsule"),
    Drug("pantoprazole", "proton pump inhibitor", ("Protonix",), ("20 mg", "40 mg")),
    Drug("sertraline", "SSRI", ("Zoloft",), ("25 mg", "50 mg", "100 mg")),
    Drug("fluoxetine", "SSRI", ("Prozac",), ("10 mg", "20 mg", "40 mg"), "capsule"),
    Drug("warfarin", "vitamin K antagonist", ("Coumadin", "Jantoven"), ("2 mg", "2.5 mg", "5 mg")),
    Drug("apixaban", "factor Xa inhibitor", ("Eliquis",), ("2.5 mg", "5 mg")),
    Drug("clopidogrel", "P2Y12 inhibitor", ("Plavix",), ("75 mg",)),
    Drug("aspirin", "NSAID", ("Bayer", "Ecotrin"), ("81 mg", "325 mg"), allergy_classes=("nsaid",)),
    Drug("ibuprofen", "NSAID", ("Advil", "Motrin"), ("400 mg", "600 mg", "800 mg"), allergy_classes=("nsaid",)),
    Drug("naproxen", "NSAID", ("Naprosyn", "Aleve"), ("250 mg", "500 mg"), allergy_classes=("nsaid",)),
    Drug("amoxicillin", "penicillin antibiotic", ("Amoxil",), ("250 mg", "500 mg", "875 mg"), "capsule", ("penicillin",)),
    Drug(
        "amoxicillin-clavulanate", "penicillin antibiotic", ("Augmentin",), ("500 mg", "875 mg"), allergy_classes=("penicillin",)
    ),
    Drug("penicillin v", "penicillin antibiotic", ("Veetids",), ("250 mg", "500 mg"), allergy_classes=("penicillin",)),
    Drug("cephalexin", "cephalosporin antibiotic", ("Keflex",), ("250 mg", "500 mg"), "capsule", ("cephalosporin",)),
    Drug("azithromycin", "macrolide antibiotic", ("Zithromax",), ("250 mg", "500 mg")),
    Drug("ciprofloxacin", "fluoroquinolone antibiotic", ("Cipro",), ("250 mg", "500 mg")),
    Drug(
        "sulfamethoxazole-trimethoprim",
        "sulfonamide antibiotic",
        ("Bactrim", "Septra"),
        ("800-160 mg",),
        allergy_classes=("sulfa",),
    ),
    Drug("furosemide", "loop diuretic", ("Lasix",), ("20 mg", "40 mg", "80 mg")),
    Drug("hydrochlorothiazide", "thiazide diuretic", ("Microzide",), ("12.5 mg", "25 mg"), allergy_classes=("sulfa",)),
    Drug("spironolactone", "potassium-sparing diuretic", ("Aldactone",), ("25 mg", "50 mg")),
    Drug("gabapentin", "anticonvulsant", ("Neurontin",), ("100 mg", "300 mg", "600 mg"), "capsule"),
    Drug("prednisone", "corticosteroid", ("Deltasone",), ("5 mg", "10 mg", "20 mg")),
    Drug("tramadol", "opioid analgesic", ("Ultram",), ("50 mg",), allergy_classes=("opioid",)),
    Drug("oxycodone", "opioid analgesic", ("Roxicodone",), ("5 mg", "10 mg"), allergy_classes=("opioid",)),
    Drug("codeine", "opioid analgesic", (), ("30 mg",), allergy_classes=("opioid",)),
    Drug("albuterol", "short-acting beta agonist", ("ProAir", "Ventolin"), ("90 mcg/actuation",), "inhaler"),
    Drug("fluticasone-salmeterol", "inhaled corticosteroid/LABA", ("Advair",), ("250-50 mcg",), "inhaler"),
    Drug("insulin glargine", "long-acting insulin", ("Lantus", "Basaglar"), ("100 units/mL",), "injection"),
    Drug("montelukast", "leukotriene receptor antagonist", ("Singulair",), ("10 mg",)),
    Drug("tamsulosin", "alpha blocker", ("Flomax",), ("0.4 mg",), "capsule"),
)

DRUG_BY_NAME: dict[str, Drug] = {d.name: d for d in DRUGS}

# Allergy groups: the words a chart uses for the allergy, and the drugs in that group.
ALLERGY_CLASSES: dict[str, tuple[str, ...]] = {
    "penicillin": ("penicillin", "penicillins", "pcn", "amoxicillin", "augmentin", "amoxil"),
    "sulfa": ("sulfa", "sulfonamide", "sulfonamides", "sulfa drugs", "bactrim", "septra"),
    "nsaid": ("nsaid", "nsaids", "aspirin", "ibuprofen", "naproxen", "motrin", "advil"),
    "opioid": ("codeine", "opioids", "opiates", "morphine", "tramadol", "oxycodone"),
    "cephalosporin": ("cephalosporin", "cephalosporins", "cephalexin", "keflex"),
}

# Non-drug allergies that appear in charts (recorded, never matched to medications).
OTHER_ALLERGENS: tuple[str, ...] = ("latex", "shellfish", "peanuts", "bee stings", "iodinated contrast", "eggs")

# Cross-reactivity worth a caution, not a hard stop (documented ~1-2% for cephalosporins in penicillin allergy).
CROSS_REACTIVE: dict[str, tuple[str, str]] = {
    "cephalosporin": ("penicillin", "Low cross-reactivity with penicillin allergy; confirm the reaction history."),
}


@dataclass(frozen=True)
class Interaction:
    a: str  # drug name or "class:<drug class>"
    b: str
    severity: str  # "major" | "moderate"
    effect: str
    source: str


INTERACTIONS: tuple[Interaction, ...] = (
    Interaction("warfarin", "class:NSAID", "major", "Increased bleeding risk.", "FDA prescribing information (warfarin)"),
    Interaction("apixaban", "class:NSAID", "major", "Increased bleeding risk.", "FDA prescribing information (apixaban)"),
    Interaction(
        "clopidogrel", "class:NSAID", "moderate", "Increased bleeding risk.", "FDA prescribing information (clopidogrel)"
    ),
    Interaction("warfarin", "ciprofloxacin", "major", "INR may rise; monitor closely.", "FDA prescribing information (warfarin)"),
    Interaction(
        "warfarin",
        "sulfamethoxazole-trimethoprim",
        "major",
        "INR may rise; monitor closely.",
        "FDA prescribing information (warfarin)",
    ),
    Interaction(
        "clopidogrel",
        "omeprazole",
        "moderate",
        "Reduced antiplatelet effect of clopidogrel.",
        "FDA prescribing information (clopidogrel)",
    ),
    Interaction(
        "lisinopril",
        "spironolactone",
        "major",
        "Risk of high potassium (hyperkalemia).",
        "FDA prescribing information (lisinopril)",
    ),
    Interaction(
        "losartan", "spironolactone", "major", "Risk of high potassium (hyperkalemia).", "FDA prescribing information (losartan)"
    ),
    Interaction(
        "lisinopril",
        "losartan",
        "major",
        "Dual renin-angiotensin blockade: kidney injury, high potassium.",
        "FDA prescribing information (lisinopril)",
    ),
    Interaction(
        "class:SSRI", "tramadol", "major", "Serotonin syndrome and seizure risk.", "FDA prescribing information (tramadol)"
    ),
    Interaction(
        "simvastatin",
        "amlodipine",
        "moderate",
        "Do not exceed simvastatin 20 mg daily with amlodipine.",
        "FDA prescribing information (simvastatin)",
    ),
)


@dataclass(frozen=True)
class Condition:
    name: str
    icd10: str
    aliases: tuple[str, ...] = field(default=())


CONDITIONS: tuple[Condition, ...] = (
    Condition("type 2 diabetes mellitus", "E11.9", ("type 2 diabetes", "t2dm", "dm2", "diabetes mellitus type 2")),
    Condition("essential hypertension", "I10", ("hypertension", "htn", "high blood pressure")),
    Condition("hyperlipidemia", "E78.5", ("high cholesterol", "dyslipidemia", "hld")),
    Condition("atrial fibrillation", "I48.91", ("afib", "a-fib", "af")),
    Condition("heart failure", "I50.9", ("chf", "congestive heart failure", "hfref")),
    Condition("chronic kidney disease stage 3", "N18.30", ("ckd stage 3", "ckd 3", "ckd3")),
    Condition("hypothyroidism", "E03.9", ("underactive thyroid",)),
    Condition("major depressive disorder", "F32.9", ("depression", "mdd")),
    Condition("generalized anxiety disorder", "F41.1", ("anxiety", "gad")),
    Condition("gastroesophageal reflux disease", "K21.9", ("gerd", "acid reflux")),
    Condition("asthma", "J45.909", ()),
    Condition("chronic obstructive pulmonary disease", "J44.9", ("copd",)),
    Condition("community-acquired pneumonia", "J18.9", ("pneumonia", "cap")),
    Condition("urinary tract infection", "N39.0", ("uti",)),
    Condition("osteoarthritis of knee", "M17.9", ("knee osteoarthritis", "knee oa")),
    Condition("low back pain", "M54.50", ("lumbago",)),
    Condition("benign prostatic hyperplasia", "N40.0", ("bph",)),
    Condition("migraine", "G43.909", ("migraines",)),
    Condition("coronary artery disease", "I25.10", ("cad",)),
    Condition("obesity", "E66.9", ()),
)


@dataclass(frozen=True)
class Lab:
    name: str
    unit: str
    low: float | None
    high: float | None
    aliases: tuple[str, ...] = ()


LABS: tuple[Lab, ...] = (
    Lab("hemoglobin a1c", "%", None, 5.6, ("hba1c", "a1c", "glycated hemoglobin")),
    Lab("glucose", "mg/dL", 70, 99, ("fasting glucose", "blood glucose")),
    Lab("creatinine", "mg/dL", 0.6, 1.3, ("serum creatinine", "creat")),
    Lab("egfr", "mL/min/1.73m2", 60, None, ("estimated gfr", "gfr")),
    Lab("potassium", "mmol/L", 3.5, 5.1, ("k",)),
    Lab("sodium", "mmol/L", 135, 145, ("na",)),
    Lab("ldl cholesterol", "mg/dL", None, 100, ("ldl", "ldl-c")),
    Lab("tsh", "mIU/L", 0.4, 4.0, ("thyroid stimulating hormone",)),
    Lab("hemoglobin", "g/dL", 12.0, 17.5, ("hgb", "hb")),
    Lab("inr", "", 0.8, 1.2, ("international normalized ratio",)),
    Lab("alt", "U/L", 7, 56, ("alanine aminotransferase", "sgpt")),
    Lab("wbc", "10^3/uL", 4.0, 11.0, ("white blood cell count", "white count")),
)

LAB_BY_NAME: dict[str, Lab] = {lab.name: lab for lab in LABS}


def drug_aliases() -> dict[str, str]:
    """Every way a chart names a drug (generic, brand, common short forms) -> generic name."""
    out: dict[str, str] = {}
    for d in DRUGS:
        out[d.name] = d.name
        for b in d.brands:
            out[b.lower()] = d.name
    out.update(
        {
            "hctz": "hydrochlorothiazide",
            "asa": "aspirin",
            "metoprolol": "metoprolol succinate",
            "toprol": "metoprolol succinate",
            "amox-clav": "amoxicillin-clavulanate",
            "tmp-smx": "sulfamethoxazole-trimethoprim",
            "smx-tmp": "sulfamethoxazole-trimethoprim",
            "advair diskus": "fluticasone-salmeterol",
            "lantus solostar": "insulin glargine",
            "pen vk": "penicillin v",
            "penicillin vk": "penicillin v",
        }
    )
    return out


def condition_aliases() -> dict[str, Condition]:
    out: dict[str, Condition] = {}
    for c in CONDITIONS:
        out[c.name] = c
        for a in c.aliases:
            out[a] = c
    return out


def lab_aliases() -> dict[str, Lab]:
    out: dict[str, Lab] = {}
    for lab in LABS:
        out[lab.name] = lab
        for a in lab.aliases:
            out[a] = lab
    return out
