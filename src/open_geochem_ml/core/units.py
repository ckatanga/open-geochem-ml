import re

from open_geochem_ml.core.results import ConcentrationUnit

# Conversion multipliers to parts per million (ppm)
TO_PPM_FACTORS: dict[ConcentrationUnit, float] = {
    ConcentrationUnit.PPM: 1.0,
    ConcentrationUnit.MG_PER_KG: 1.0,
    ConcentrationUnit.G_PER_T: 1.0,
    ConcentrationUnit.PPB: 1e-3,
    ConcentrationUnit.WT_PCT: 1e4,
}

# Common aliases found in lab headers
UNIT_ALIASES: dict[str, ConcentrationUnit] = {
    "ppm": ConcentrationUnit.PPM,
    "ppb": ConcentrationUnit.PPB,
    "%": ConcentrationUnit.WT_PCT,
    "pct": ConcentrationUnit.WT_PCT,
    "wt%": ConcentrationUnit.WT_PCT,
    "wt.%": ConcentrationUnit.WT_PCT,
    "g/t": ConcentrationUnit.G_PER_T,
    "gpt": ConcentrationUnit.G_PER_T,
    "mg/kg": ConcentrationUnit.MG_PER_KG,
}

ELEMENTS = frozenset(
    """H He Li Be B C N O F Ne Na Mg Al Si P S Cl Ar K Ca Sc Ti V Cr Mn Fe Co Ni Cu Zn Ga Ge As
    Se Br Kr Rb Sr Y Zr Nb Mo Tc Ru Rh Pd Ag Cd In Sn Sb Te I Xe Cs Ba La Ce Pr Nd Pm Sm Eu Gd Tb
    Dy Ho Er Tm Yb Lu Hf Ta W Re Os Ir Pt Au Hg Tl Pb Bi Th U""".split()
)
OXIDES = (
    "SiO2 TiO2 Al2O3 Fe2O3 FeO MnO MgO CaO Na2O K2O P2O5 Cr2O3 V2O5 BaO SrO ZrO2 NiO CuO "
    "Co3O4 Fe2O3T ZnO Li2O SO3 WO3 Nb2O5 Ta2O5 SnO2 CO2 H2O LOI"
).split()
_CANONICAL = {name.upper(): name for name in [*OXIDES, *ELEMENTS]}
# Copperbelt assay sheets report total and acid-soluble metal side by side. Total is the element
# itself. Acid-soluble is a different quantity, so it gets its own name and is never merged.
ACID_SOLUBLE = {"CuAS": "Cu", "CoAS": "Co"}
_CANONICAL |= {
    "TCU": "Cu", "CUT": "Cu", "TCO": "Co", "COT": "Co",
    "ASCU": "CuAS", "CUAS": "CuAS", "ASCO": "CoAS", "COAS": "CoAS",
}


def parse_analyte(text: str) -> str | None:
    """Return the canonical symbol ('CU' and 'TCu' -> 'Cu', 'ASCu' -> 'CuAS'), or None."""
    return _CANONICAL.get(text.strip().upper())


def parse_unit(raw_unit: str) -> ConcentrationUnit:
    """Normalize a raw lab unit string to a ConcentrationUnit enum."""
    cleaned = raw_unit.strip().lower()
    if cleaned not in UNIT_ALIASES:
        raise ValueError(f"Unsupported concentration unit: '{raw_unit}'")
    return UNIT_ALIASES[cleaned]


def convert_to_ppm(value: float, unit: ConcentrationUnit) -> float:
    """Convert a concentration value from its reported unit to ppm."""
    return round(value * TO_PPM_FACTORS[unit], 9)


_UNIT_TAIL = re.compile(
    r"^(?P<head>.*?)[\s_(\[]+(?P<unit>" + "|".join(re.escape(u) for u in sorted(UNIT_ALIASES, key=len, reverse=True))
    + r")\s*[)\]]?$",
    re.IGNORECASE,
)


def parse_header(header: str) -> tuple[str, ConcentrationUnit | None, str | None] | None:
    """
    Read a lab column header as (analyte, unit, method).

    Accepts 'Cu_ppm', 'Cu (ppm)', 'TCu_%', 'ME-MS61_Cu_ppm', 'Au-AA23 Au ppm' and 'Cu_ME-ICP61_ppm'.
    A unit of None means an analyte was found but no unit was given.
    Returns None when the column is not an assay ('Depth_m', 'Sr87_ratio').
    """
    text = header.strip()
    match = _UNIT_TAIL.match(text)
    head, unit = (match["head"], parse_unit(match["unit"])) if match else (text, None)
    # Total iron expressed as Fe2O3 has a distinct analytical basis.
    head = re.sub(r"Fe2O3\(T\)$", "Fe2O3T", head, flags=re.I)
    parts = [p for p in re.split(r"[\s_()\[\]]+", head) if p]
    if not parts:
        return None
    analyte = parse_analyte(parts[-1])
    if analyte is None:
        # Some exports put the analyte first. Only a code like 'ME-ICP61' is taken as a method.
        first = parse_analyte(parts[0])
        if unit and first and len(parts) == 2 and re.fullmatch(r"(?=.*\d)[A-Za-z]+-[A-Za-z0-9-]+", parts[1]):
            return first, unit, parts[1]
        return None
    method = "_".join(parts[:-1]) or None
    if unit is None and method is not None:
        return None  # e.g. 'Notes on Cu'; too ambiguous to treat as an assay
    return analyte, unit, method
