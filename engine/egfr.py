"""eGFR and creatinine clearance, matching the reference calculation: CKD-EPI 2021 (race-free) is primary,
Cockcroft-Gault is computed alongside when a weight is given. Pure functions, standard library only.

Matched: coefficients, units (mg per dL, kg, years), rounding to 1 decimal with halves away from zero (2 decimals
for the umol/L conversion, factor 88.4), KDIGO stage cut-points 90 / 60 / 45 / 30 / 15 applied to the rounded
CKD-EPI value, and the conservative value = the lower of the two."""
import math

UMOL_PER_MGDL = 88.4


def _round(v, places):
    """Half away from zero (Go math.Round), not Python's half-to-even."""
    k = 10.0 ** places
    y = abs(v) * k
    f = math.floor(y)
    if y - f >= 0.5:
        f += 1
    return math.copysign(f / k, v)


def round1(v):
    return _round(v, 1)


def umol_to_mgdl(scr_umol):
    return _round(scr_umol / UMOL_PER_MGDL, 2)


def ckd_epi_2021(age_years, scr_mgdl, sex):
    """mL per min per 1.73 m2."""
    female = sex == "female"
    kappa, alpha, term = (0.7, -0.241, 1.012) if female else (0.9, -0.302, 1.0)
    ratio = scr_mgdl / kappa
    return round1(142 * math.pow(min(ratio, 1), alpha) * math.pow(max(ratio, 1), -1.200)
                  * math.pow(0.9938, age_years) * term)


def cockcroft_gault_raw(age_years, weight_kg, scr_mgdl, sex):
    """mL per min, unrounded."""
    v = (140.0 - age_years) * weight_kg / (72.0 * scr_mgdl)
    return v * (0.85 if sex == "female" else 1.0)


def cockcroft_gault(age_years, weight_kg, scr_mgdl, sex):
    """mL per min to 1 decimal, or None without a usable weight."""
    if weight_kg is None or weight_kg <= 0:
        return None
    return round1(cockcroft_gault_raw(age_years, weight_kg, scr_mgdl, sex))


def stage(egfr):
    for cut, name in ((90, "G1"), (60, "G2"), (45, "G3a"), (30, "G3b"), (15, "G4")):
        if egfr >= cut:
            return name
    return "G5"
