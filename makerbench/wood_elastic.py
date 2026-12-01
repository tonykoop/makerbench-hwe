"""Per-species wood elastic constants for the pitch-modal tasks (#1208).

The pitch-modal tasks (#1188/#1200) simulate wood bars and tongues with a
Timoshenko beam model, which needs the longitudinal modulus E_L and the shear
modulus that acts as the bar bends through its thickness. This table supplies
both, per species, with a citation for every number. It replaces the single
assumed G = E/16.

Owner decisions recorded on #1208:

* **Grain orientation: flat-sawn.** The bar's thickness runs along the radial
  axis R, so the governing shear modulus is G_LR, the shear modulus in the
  L-R plane (Wood Handbook p. 5-3).
* **E_L = 1.10 x tabulated static-bending MOE.** The Wood Handbook (p. 5-2)
  says the tabulated bending E_L "includes an effect of shear deflection" and
  "can be increased by 10% to remove this effect approximately". The
  Timoshenko model adds shear deflection explicitly, so it takes the adjusted
  E_L. The Table 5-1 shear ratios are applied to that adjusted E_L.
* **Fallbacks** for species missing from Handbook Table 5-1 are explicit and
  named in ``fallback_of``. None is a silent default.

Densities are unchanged from :data:`makerbench.acoustic_beam.WOODS`, which also
keeps its own E for the #1180 tongue-drum acoustic check; that check is not
affected by this table. Everything here is a SIMULATION input. Measured
calibration belongs to #1189.
"""

from __future__ import annotations

from dataclasses import dataclass

from .acoustic_beam import WOODS

#: USDA Forest Products Laboratory, Wood Handbook: wood as an engineering material,
#: FPL-GTR-282 (2021). Public domain. Official copy (the fpl.fs.usda.gov link returned
#: HTTP 502 when this table was built):
HANDBOOK = "USDA FPL Wood Handbook, FPL-GTR-282 (2021)"
HANDBOOK_URL = "https://research.fs.usda.gov/download/treesearch/62200.pdf"
HANDBOOK_SHA256 = "f0b488c5637614d8e69a07abf796f9e32d7a8df956ee75ab5cc5f64f3bd5ee6f"

#: Beaton, D. & Scavone, G. (2021). J. Acoust. Soc. Am. 149(6), 3758-3768, Table II
#: (rosewood properties after Bork et al. 1999): E_x = 23.0 GPa, G_xz = 3.0 GPa.
BEATON_SCAVONE_2021 = ("Beaton & Scavone 2021, J. Acoust. Soc. Am. 149(6) 3758-3768, "
                       "Table II (rosewood, after Bork et al. 1999)")

#: ITTO/CIRAD Tropical Timber Atlas, as cited by acoustic_beam.ATLAS.
ITTO_ATLAS_SHA256 = "8748e081eb9a6b4c1f897da8e1f8d4350a2872892277592f41eba7ff19a82c10"

#: Handbook p. 5-2: bending E_L "can be increased by 10% to remove this effect approximately".
BENDING_TO_EL = 1.10
GRAIN = "flat-sawn: thickness along R, so G_LR governs bending through the thickness"


@dataclass(frozen=True)
class ElasticWood:
    species: str
    botanical: str
    young_l_pa: float          # E_L, shear-free (bending MOE x adjustment)
    shear_pa: float            # G_LR = shear_ratio x E_L
    density_kg_m3: float
    tabulated_moe_pa: float    # the source's static-bending MOE before adjustment
    moe_adjustment: float
    moe_citation: str
    shear_ratio: float         # G_LR / E_L
    shear_citation: str
    fallback_of: str | None    # None when the species itself is tabulated
    density_citation: str


def _build(species: str, *, moe_pa: float, moe_adjustment: float, moe_citation: str,
           shear_ratio: float, shear_citation: str, fallback_of: str | None) -> ElasticWood:
    w = WOODS[species]
    e_l = moe_pa * moe_adjustment
    return ElasticWood(
        species=species, botanical=w.species, young_l_pa=e_l, shear_pa=shear_ratio * e_l,
        density_kg_m3=w.density_kg_m3, tabulated_moe_pa=moe_pa, moe_adjustment=moe_adjustment,
        moe_citation=moe_citation, shear_ratio=shear_ratio, shear_citation=shear_citation,
        fallback_of=fallback_of, density_citation=f"{w.source} ({w.basis})")


#: Padauk: the ITTO Atlas (user guide p. 17) describes EL as a static-bending
#: load-deflection modulus but does not state the test method. The owner applied the
#: same Handbook +10% (#1208).
PADAUK_MOE_ADJUSTMENT = BENDING_TO_EL

ELASTIC_WOODS: dict[str, ElasticWood] = {
    "white_oak": _build(
        "white_oak", moe_pa=12.3e9, moe_adjustment=BENDING_TO_EL,
        moe_citation=(f"{HANDBOOK}, Table 5-3a (p. 5-6), Oak, white / White, 12% MC: "
                      "static-bending MOE 12,300 MPa; x1.10 per p. 5-2"),
        shear_ratio=0.086,
        shear_citation=f"{HANDBOOK}, Table 5-1 (p. 5-2), Oak, white: G_LR/E_L = 0.086",
        fallback_of=None),
    "sapele": _build(
        "sapele", moe_pa=12.5e9, moe_adjustment=BENDING_TO_EL,
        moe_citation=(f"{HANDBOOK}, Table 5-5a (p. 5-20), Sapele (Entandrophragma "
                      "cylindricum), 12% MC: MOE 12,500 MPa; x1.10 per p. 5-2"),
        shear_ratio=0.088,
        shear_citation=(f"{HANDBOOK}, Table 5-1 (p. 5-2), Mahogany, African: "
                        "G_LR/E_L = 0.088"),
        fallback_of=("sapele is not in Handbook Table 5-1; uses African mahogany (Khaya), "
                     "same family Meliaceae, owner decision #1208")),
    "padauk": _build(
        "padauk", moe_pa=15.87e9, moe_adjustment=PADAUK_MOE_ADJUSTMENT,
        moe_citation=("ITTO/CIRAD Tropical Timber Atlas, African Padauk sheet (p. 57): "
                      "longitudinal modulus of elasticity 15,870 MPa at 12% MC; "
                      "(the Atlas user guide, p. 17, describes EL as a static-bending "
                      "load-deflection modulus but does not state the test method); "
                      f"x{PADAUK_MOE_ADJUSTMENT:g} per Handbook p. 5-2 (owner decision #1208)"),
        shear_ratio=3.0 / 23.0,
        shear_citation=(f"{BEATON_SCAVONE_2021}: G_xz/E_x = 3.0/23.0. A different source and "
                        "basis than the Handbook: one measured rosewood, not a species average"),
        fallback_of=("padauk is not in Handbook Table 5-1 and the Handbook has no Fabaceae "
                     "species there; uses rosewood (Dalbergia, Fabaceae), owner decision #1208")),
}


def material_params(species: str) -> dict:
    """The ``params["material"]`` block the pitch-modal tasks publish."""
    w = ELASTIC_WOODS[species]
    return {
        "species": species,
        "botanical": w.botanical,
        "young_pa": w.young_l_pa,
        "shear_pa": w.shear_pa,
        "density_kg_m3": w.density_kg_m3,
        "grain": GRAIN,
        "young_basis": w.moe_citation,
        "shear_basis": w.shear_citation,
        "shear_ratio": round(w.shear_ratio, 6),
        "fallback_of": w.fallback_of,
        "density_basis": w.density_citation,
    }
