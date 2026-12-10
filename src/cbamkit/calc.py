"""CBAM liability estimate for a list of import lines, with an audit trail.

Steps per line (definitive period, Reg. (EU) 2023/956 as amended by 2025/2083):

1. Scope: CN code against Annex I, origin against Annex III.
2. Specific embedded emissions (SEE): actual values if given, otherwise the
   default value (Impl. Reg. 2025/2621 Annex I as replaced by 2026/1740) with the
   mark-up for the year. Goods in Annex II count direct emissions only.
3. Embedded emissions = SEE x net mass.
4. Free allocation adjustment (Impl. Reg. 2025/2620): FAA = SEFA x M with
   SEFA = CBAM factor x CSCF x BM (Equation 6) unless an actual SEFA is given.
5. Carbon price paid abroad (Impl. Reg. 2026/2498 Art. 7): reduction in
   certificates = EFF_CP x Q / RefPrice (actual) or DCP x SEE x Q / RefPrice (default).
6. Certificates = embedded emissions - FAA - reduction (not below zero).
7. Cost = certificates x certificate price.

The whole import list is then checked against the 50 t single mass-based threshold.
"""

from __future__ import annotations

import re
from dataclasses import asdict, dataclass, field, replace
from datetime import date, datetime
from decimal import ROUND_CEILING, ROUND_HALF_UP, Decimal, localcontext
from typing import Any

from . import dataset as ds

DISCLAIMER = (
    "NOT LEGAL OR TAX ADVICE. Estimate only, based on cbamkit data version {version}. "
    "Verify every figure against the official acts and your verifier before declaring."
)

ZERO = Decimal(0)
SUPPORTED_YEARS = range(2026, 2031)
MAX_AMOUNT = Decimal(10) ** 12  # inputs at or above this are rejected (no Decimal overflow downstream)


class CalcError(ValueError):
    """Raised for input that cannot be processed."""


# ISO 3166 alpha-2 codes of the EU Member States ("EL" is the EU code for Greece) plus "EU" itself.
UNION_ORIGINS = frozenset(
    {
        "AT",
        "BE",
        "BG",
        "CY",
        "CZ",
        "DE",
        "DK",
        "EE",
        "EL",
        "ES",
        "FI",
        "FR",
        "GR",
        "HR",
        "HU",
        "IE",
        "IT",
        "LT",
        "LU",
        "LV",
        "MT",
        "NL",
        "PL",
        "PT",
        "RO",
        "SE",
        "SI",
        "SK",
        "EU",
    }
)
UNKNOWN_ORIGINS = frozenset({"", "unknown"})
# English short names of the Member States (and common variants), folded like dataset.fold_name.
UNION_ORIGIN_NAMES = {
    "austria": "AT",
    "belgium": "BE",
    "bulgaria": "BG",
    "cyprus": "CY",
    "czechia": "CZ",
    "czech republic": "CZ",
    "germany": "DE",
    "denmark": "DK",
    "estonia": "EE",
    "greece": "EL",
    "spain": "ES",
    "finland": "FI",
    "france": "FR",
    "croatia": "HR",
    "hungary": "HU",
    "ireland": "IE",
    "italy": "IT",
    "lithuania": "LT",
    "luxembourg": "LU",
    "latvia": "LV",
    "malta": "MT",
    "netherlands": "NL",
    "the netherlands": "NL",
    "poland": "PL",
    "portugal": "PT",
    "romania": "RO",
    "sweden": "SE",
    "slovenia": "SI",
    "slovakia": "SK",
    "european union": "EU",
}
assert set(UNION_ORIGIN_NAMES.values()) <= UNION_ORIGINS


@dataclass(frozen=True)
class Precursor:
    """A precursor consumed in producing a complex good (Annex IV point 3 of Reg. 2023/956).

    ``specific_mass`` is m_i, tonnes of precursor per tonne of good, including losses (2025/2547
    Annex III point B, Equation 61). ``origin`` is the country of production; empty or "unknown" selects
    Annex IV of 2025/2621, an EU Member State or "EU" counts as zero. Without actual values the default
    value of the country (Annex I of 2025/2621) with the mark-up is used.
    """

    cn_code: str
    specific_mass: Decimal
    origin: str = ""
    actual_direct_see: Decimal | None = None
    actual_indirect_see: Decimal | None = None
    actual_sefa: Decimal | None = None
    production_route: str | None = None


@dataclass(frozen=True)
class ImportLine:
    """One customs import line. Masses in tonnes (electricity: MWh)."""

    cn_code: str
    origin: str
    net_mass_t: Decimal
    line_id: str = ""
    import_date: date | None = None
    actual_direct_see: Decimal | None = None
    actual_indirect_see: Decimal | None = None
    actual_sefa: Decimal | None = None
    carbon_price_eff_eur_per_t: Decimal | None = None
    default_carbon_price_eur_per_tco2e: Decimal | None = None
    production_route: str | None = None
    precursors: tuple[Precursor, ...] = ()


@dataclass
class LineResult:
    line_id: str
    cn_code: str
    origin: str
    net_mass_t: Decimal
    status: str  # "ok" | "out_of_scope" | "exempt_origin" | "error"
    sector: str = ""
    method: str = ""  # "actual" | "default"
    see: Decimal = ZERO
    precursor_see: Decimal = ZERO  # complex goods: sum of m_i x SEE_i included in see
    embedded_emissions: Decimal = ZERO
    sefa: Decimal = ZERO
    free_allocation_adjustment: Decimal = ZERO
    carbon_price_reduction: Decimal = ZERO
    certificates: Decimal = ZERO
    certificate_price: Decimal = ZERO
    cost_eur: Decimal = ZERO
    steps: list[str] = field(default_factory=list)


@dataclass
class Report:
    year: int
    data_version: str
    disclaimer: str
    lines: list[LineResult]
    threshold_t: Decimal
    threshold_mass_t: Decimal
    de_minimis_exempt: bool
    reference_price: Decimal | None
    total_embedded_emissions: Decimal
    total_free_allocation_adjustment: Decimal
    total_carbon_price_reduction: Decimal
    total_certificates: Decimal
    total_certificates_whole: int
    total_cost_eur: Decimal
    notes: list[str]

    def to_dict(self) -> dict[str, Any]:
        def conv(o: Any) -> Any:
            if isinstance(o, Decimal):
                return str(o)
            if isinstance(o, dict):
                return {k: conv(v) for k, v in o.items()}
            if isinstance(o, list):
                return [conv(v) for v in o]
            return o

        out: dict[str, Any] = conv(asdict(self))
        return out


def _quantize(x: Decimal, exp: Decimal) -> Decimal:
    # Decimal.quantize raises InvalidOperation when the result needs more digits than the context
    # precision (28); products of large but valid inputs (mass x SEE x price) can reach 1e36.
    with localcontext() as ctx:
        if x.is_finite():
            ctx.prec = max(ctx.prec, x.adjusted() - exp.as_tuple().exponent + 2)  # type: ignore[operator]
        return x.quantize(exp, rounding=ROUND_HALF_UP)


def q3(x: Decimal) -> Decimal:
    return _quantize(x, Decimal("0.001"))


def q2(x: Decimal) -> Decimal:
    return _quantize(x, Decimal("0.01"))


def markup(sector: str, year: int) -> Decimal:
    table = ds.parameters()["default_value_markup"]["by_sector"][sector]
    key = str(year) if str(year) in table else "2028+"
    return Decimal(table[key])


def cbam_factor(year: int) -> Decimal:
    table = ds.parameters()["cbam_factor"]["by_year"]
    if str(year) in table:
        return Decimal(table[str(year)])
    if year >= 2034:
        return ZERO
    raise CalcError(f"no CBAM factor for {year}")


def cscf(year: int) -> Decimal:
    table = ds.parameters()["cross_sectoral_correction_factor"]["by_year"]
    if str(year) not in table:
        raise CalcError(f"no cross-sectoral correction factor published for {year}")
    return Decimal(table[str(year)])


def reference_price(year: int) -> tuple[Decimal, str]:
    """Yearly reference price per Impl. Reg. 2026/2498 Art. 7(3) from published prices."""
    p = ds.parameters()["certificate_price_eur_per_tco2e"]
    if year != 2026:
        raise CalcError(f"no CBAM certificate prices for {year} in data")
    prices = [Decimal(v) for v in p["quarterly_2026"].values()]
    avg = q2(sum(prices, ZERO) / len(prices))
    quarters = ", ".join(f"{k} {v}" for k, v in p["quarterly_2026"].items())
    return avg, f"average of published 2026 prices ({quarters}) = {avg} EUR/tCO2e (2026/2498 Art. 7(3))"


def quarter_price(d: date | None, year: int) -> Decimal | None:
    if d is None or d.year != year or year != 2026:
        return None
    qp = ds.parameters()["certificate_price_eur_per_tco2e"]["quarterly_2026"]
    v = qp.get(f"Q{(d.month - 1) // 3 + 1}")
    return Decimal(v) if v else None


def _need_ref(ref_price: Decimal | None) -> Decimal:
    if ref_price is None:
        raise CalcError("carbon price deduction needs the yearly reference price; pass ref_price")
    return ref_price


def _check_amount(v: object, label: str, required: bool = False) -> None:
    """Reject non-Decimal, non-finite or negative library input with a CalcError (CSV input is checked earlier)."""
    if v is None and not required:
        return
    if isinstance(v, bool) or not isinstance(v, (Decimal, int)):
        raise CalcError(f"{label} must be a Decimal, got {type(v).__name__}")
    d = Decimal(v)
    if not d.is_finite():
        raise CalcError(f"{label} must be a finite number, got {v}")
    if d < 0:
        raise CalcError(f"{label} must not be negative, got {v}")
    if d >= MAX_AMOUNT:
        raise CalcError(f"{label} must be below 1e12, got {v}")  # same bound as the CSV parser


_ROUTE = re.compile(r"[A-L]+")


def _route(v: object, label: str) -> str | None:
    """Normalise a benchmark production route: letters A-L, case and spaces ignored; empty means none.

    Anything else would silently match no benchmark (and fall back to the highest one), so it is rejected.
    """
    if v is None:
        return None
    if not isinstance(v, str):
        raise CalcError(f"{label} must be a string or None, got {type(v).__name__}")
    r = "".join(v.split()).upper()
    if not r:
        return None
    if not r.isascii() or not _ROUTE.fullmatch(r):
        raise CalcError(
            f"{label} {v!r} is not a benchmark route: use the route letter(s) A-L of Impl. Reg. 2025/2620 "
            "point 5.1 (e.g. C or CF)"
        )
    return r


def _check_line(line: ImportLine) -> ImportLine:
    """Reject library input of the wrong type, non-finite or negative amounts with a CalcError.

    Returns the line with a ``datetime`` import date reduced to its ``date``, ``precursors=None`` as ``()`` and
    ``production_route`` normalised (upper case, no spaces; empty as ``None``).
    """
    if not isinstance(line, ImportLine):
        raise CalcError(f"expected an ImportLine, got {type(line).__name__}")
    for name in ("line_id", "cn_code", "origin"):
        if not isinstance(getattr(line, name), str):
            raise CalcError(f"{name} must be a string, got {type(getattr(line, name)).__name__}")
    _check_amount(line.net_mass_t, "net_mass_t", required=True)
    for name in (
        "actual_direct_see",
        "actual_indirect_see",
        "actual_sefa",
        "carbon_price_eff_eur_per_t",
        "default_carbon_price_eur_per_tco2e",
    ):
        _check_amount(getattr(line, name), name)
    route = _route(line.production_route, "production_route")
    d = line.import_date
    if d is not None and not isinstance(d, date):
        raise CalcError(f"import_date must be a datetime.date or None, got {type(d).__name__}")
    pre = line.precursors
    if pre is None:
        pre = ()
    if not isinstance(pre, (tuple, list)) or not all(isinstance(x, Precursor) for x in pre):
        raise CalcError("precursors must be a tuple of Precursor")
    if isinstance(d, datetime) or pre is not line.precursors or isinstance(pre, list) or route != line.production_route:
        line = replace(
            line,
            import_date=d.date() if isinstance(d, datetime) else d,
            precursors=tuple(pre),
            production_route=route,
        )
    return line


def _check_price(v: Decimal | None, label: str, positive: bool) -> None:
    if v is None:
        return
    _check_amount(v, label)
    if positive and not v:
        raise CalcError(f"{label} must be greater than zero (it divides the carbon price paid)")


def _precursor(p: Precursor, n: int, year: int, s: list[str], good: ds.ScopeEntry) -> tuple[Decimal, Decimal]:
    """SEE_i and SEFA_i of one precursor per tonne of precursor, with audit steps.

    ``good`` is the scope entry of the complex good: for an Annex II good only direct emissions count (Art. 7(1)).
    """
    _check_amount(p.specific_mass, f"precursor {n}: specific_mass", required=True)
    _check_amount(p.actual_direct_see, f"precursor {n}: actual_direct_see")
    _check_amount(p.actual_indirect_see, f"precursor {n}: actual_indirect_see")
    _check_amount(p.actual_sefa, f"precursor {n}: actual_sefa")
    for name in ("cn_code", "origin"):
        if not isinstance(getattr(p, name), str):
            raise CalcError(f"precursor {n}: {name} must be a string")
    p_route = _route(p.production_route, f"precursor {n}: production_route")
    cn = ds.normalize_cn(p.cn_code)
    entry = ds.find_scope(cn)
    tag = f"2 precursor {n} CN {cn} (m = {p.specific_mass} t/t)"
    if entry is None:
        raise CalcError(
            f"precursor {n}: CN {cn} is not an Annex I good, so not a precursor (2025/2620 Annex point 1(3))"
        )
    if entry.sector == "electricity":
        raise CalcError(f"precursor {n}: electricity is not entered as a precursor; use actual_indirect_see")
    if entry.ex and entry.cn == "25070080" and len(cn) == 10 and cn != "2507008080":
        raise CalcError(f"precursor {n}: only calcined clay (TARIC 2507 00 80 80) is a CBAM good")
    raw = p.origin.strip()
    unknown = raw.lower() in UNKNOWN_ORIGINS
    origin = "" if unknown else UNION_ORIGIN_NAMES.get(ds.fold_name(raw)) or ds.resolve_origin(raw)
    if origin == "XI":
        s.append(
            f"{tag}: ASSUMPTION: XI (Northern Ireland) is not treated as a Union origin here; it is handled like "
            "any other non-Union code (default table of the code, else 'Other countries and territories')"
        )
    if origin in UNION_ORIGINS or (origin and ds.exempt_origin(origin)):
        s.append(
            f"{tag}: produced in {origin} (Union or Annex III point 1) -> SEE_i = 0 (2025/2547 Annex III "
            "point B); SEFA_i = 0 (ASSUMPTION: no free allocation counted for emissions that are not counted)"
        )
        return ZERO, ZERO
    user_route = route = p_route or ""
    default_src = ""
    default_route = ""
    default_total: Decimal | None = None
    need_default = p.actual_direct_see is None
    if need_default or (not route and p.actual_sefa is None):
        try:
            if unknown:
                pd = ds.find_precursor_default(cn)
                default_total, default_route = pd.highest_default, pd.production_route
                default_src = (
                    f"highest default {pd.highest_default} (country unknown, 2025/2621 Art. 1(5)) [{pd.source}]"
                )
            else:
                dv, notes = ds.find_default(origin, cn)
                assert dv.total is not None
                if need_default:
                    s.extend(f"{tag}: {x}" for x in notes)
                default_total, default_route = dv.total, dv.production_route
                default_src = f"default total {dv.total} for {dv.country_name} / {dv.cn_code} [{dv.source}]"
        except ds.DataError:
            if need_default:
                raise
            default_route = ""  # actual SEE given; only the benchmark route was looked up
        route = route or default_route
    if need_default and user_route and default_route and user_route != default_route:
        s.append(
            f"{tag}: WARNING: production_route '{user_route}' differs from route '{default_route}' of the default "
            f"value used for SEE_i; SEFA_i uses route '{user_route}'. Without the producer's route, 2025/2620 Annex "
            "point 3.3 method (2) uses the route of the default value of the country of origin; check the route"
        )
    if need_default and p.actual_indirect_see is not None:
        s.append(
            f"{tag}: actual_indirect_see {p.actual_indirect_see} NOT used: without actual_direct_see the default "
            "total value is used, which already covers direct and indirect emissions"
        )
    if p.actual_direct_see is not None:
        indirect = p.actual_indirect_see or ZERO
        if good.direct_emissions_only and indirect:
            indirect = ZERO
            s.append(
                f"{tag}: indirect emissions of the precursor not counted: the complex good is an Annex II good "
                "('only direct emissions shall be calculated', Reg. 2023/956 Art. 7(1))"
            )
        elif entry.direct_emissions_only and indirect:
            indirect = ZERO
            s.append(f"{tag}: indirect emissions of an Annex II precursor not counted (2025/2547 Annex II 3.1)")
        see = p.actual_direct_see + indirect
        s.append(f"{tag}: SEE_i actual {p.actual_direct_see} direct + {indirect} indirect = {see} tCO2e/t")
    else:
        assert default_total is not None
        mu = markup(entry.sector, year)
        see = default_total * (1 + mu)
        s.append(f"{tag}: SEE_i = {default_src} x (1 + {mu} mark-up {year}) = {q3(see)} tCO2e/t")
    if p.actual_sefa is not None:
        sefa = p.actual_sefa
        s.append(f"{tag}: SEFA_i actual {sefa} tCO2e/t (2025/2620 Annex point 3.3, method (1))")
    else:
        bm, notes = ds.find_benchmark(cn, "B", route, year)
        s.extend(f"{tag}: {x}" for x in notes)
        sefa = cbam_factor(year) * cscf(year) * bm.value
        s.append(
            f"{tag}: SEFA_i = CBAM factor x CSCF x BM {bm.value} (Column B"
            f"{', route ' + bm.production_route if bm.production_route else ''}) = {q3(sefa)} tCO2e/t "
            f"(2025/2620 Annex point 3.3, method (2)) [{bm.source}]"
        )
    return see, sefa


def _calc_line(
    line: ImportLine,
    year: int,
    ref_price: Decimal | None,
    price: Decimal | None,
) -> LineResult:
    line = _check_line(line)
    res = LineResult(
        line_id=line.line_id,
        cn_code=line.cn_code,
        origin=line.origin,
        net_mass_t=line.net_mass_t,
        status="ok",
    )
    s = res.steps
    m = line.net_mass_t

    # 1. scope ---------------------------------------------------------------
    cn = ds.normalize_cn(line.cn_code)
    entry = ds.find_scope(cn)
    if entry is None:
        res.status = "out_of_scope"
        s.append(f"1 scope: CN {cn} is not listed in Annex I of Reg. (EU) 2023/956 -> not a CBAM good")
        return res
    if entry.ex and entry.cn == "25070080" and len(cn) == 10 and cn != "2507008080":
        res.status = "out_of_scope"
        s.append("1 scope: only calcined clay (TARIC 2507 00 80 80) is a CBAM good (2026/1740 recital 6)")
        return res
    origin = ds.resolve_origin(line.origin)
    exempt = ds.exempt_origin(origin)
    if exempt:
        res.status = "exempt_origin"
        s.append(f"1 scope: origin {exempt} is listed in Annex III point 1 -> Regulation does not apply")
        return res
    res.sector = entry.sector
    s.append(
        f"1 scope: CN {cn} -> '{entry.description}' ({entry.sector}, {entry.ghg}); "
        f"{'direct emissions only (Annex II)' if entry.direct_emissions_only else 'direct + indirect emissions'}"
        f" [{entry.source}]"
    )

    # 2. specific embedded emissions -----------------------------------------
    route = line.production_route or ""
    dv: ds.DefaultValue | None = None
    pre_sefa = ZERO
    if line.precursors and entry.sector == "electricity":
        raise CalcError(
            "electricity has no precursors: its embedded emissions come from emission factors (Reg. 2023/956 "
            "Annex IV), not from Equation 62; remove the precursors of this line"
        )
    if line.precursors and line.actual_direct_see is None:
        raise CalcError(
            "precursors need actual values for the good's own production process (actual_direct_see = specific "
            "attributed emissions ae_g, 2025/2547 Equation 63); default values already include precursors"
        )
    if line.actual_direct_see is not None:
        res.method = "actual"
        indirect = line.actual_indirect_see or ZERO
        if entry.direct_emissions_only and indirect:
            s.append("2 SEE: indirect emissions ignored for an Annex II good (Art. 7(1))")
            indirect = ZERO
        res.see = line.actual_direct_see + indirect
        if not line.precursors:
            s.append(
                f"2 SEE: actual values {line.actual_direct_see} direct + {indirect} indirect = {res.see} tCO2e/t "
                "(must be verified, Art. 8)"
            )
        else:
            for n, p in enumerate(line.precursors, 1):
                see_i, sefa_i = _precursor(p, n, year, s, entry)
                res.precursor_see += p.specific_mass * see_i
                pre_sefa += p.specific_mass * sefa_i
            s.append(
                f"2 SEE: complex good: ae_g {line.actual_direct_see} direct + {indirect} indirect (own process) + "
                f"sum m_i x SEE_i {q3(res.precursor_see)} = {q3(res.see + res.precursor_see)} tCO2e/t "
                "(Reg. 2023/956 Annex IV point 3; 2025/2547 Annex III point B, Equation 62; must be verified, Art. 8)"
            )
            res.see += res.precursor_see
    else:
        if entry.sector == "electricity":
            raise CalcError(
                "electricity default values (Annex III of 2025/2621) are IEA data under CC BY-NC-SA "
                "and not shipped; supply actual_direct_see (tCO2e/MWh)"
            )
        res.method = "default"
        dv, notes = ds.find_default(origin, cn)
        assert dv.total is not None
        for n in notes:
            s.append(f"2 SEE: {n}")
        mu = markup(entry.sector, year)
        res.see = dv.total * (1 + mu)
        s.append(
            f"2 SEE: default total {dv.total} tCO2e/t for {dv.country_name} / {dv.cn_code} "
            f"x (1 + {mu} mark-up {year}) = {q3(res.see)} tCO2e/t [{dv.source}]"
        )
        route = route or dv.production_route

    # 3. embedded emissions ----------------------------------------------------
    res.embedded_emissions = res.see * m
    s.append(f"3 embedded emissions: {q3(res.see)} x {m} t = {q3(res.embedded_emissions)} tCO2e")

    # 4. free allocation adjustment -----------------------------------------
    if entry.sector == "electricity":
        s.append("4 FAA: zero for electrical energy (2025/2620 Art. 1(2))")
    elif line.actual_sefa is not None:
        res.sefa = line.actual_sefa
        s.append(f"4 FAA: actual SEFA {res.sefa} tCO2e/t supplied (2025/2620 Annex point 3)")
        if line.precursors:
            s.append("4 FAA: the supplied SEFA must already include the precursors (Equation 4); not recomputed")
    elif line.precursors:
        route_from_table = False
        if not route:
            try:
                route = ds.find_default(origin, cn)[0].production_route
                route_from_table = bool(route)
            except ds.DataError:
                route = ""
        bm, notes = ds.find_benchmark(cn, "A", route, year)
        for n in notes:
            s.append(f"4 FAA: {n}")
        if route_from_table and bm.production_route:
            s.append(
                f"4 FAA: ASSUMPTION: own process route '{route}' taken from the default table of the origin; "
                "give production_route for the actual route (2025/2620 point 5.2)"
            )
        cf, cs = cbam_factor(year), cscf(year)
        proc = cf * cs * bm.value
        res.sefa = proc + pre_sefa
        s.append(
            f"4 FAA: SFAProc = CBAM factor {cf} x CSCF {cs} x BM* {bm.value} (Column A"
            f"{', route ' + bm.production_route if bm.production_route else ''}) = {q3(proc)} tCO2e/t "
            f"[2025/2620 Equation 2; {bm.source}]"
        )
        s.append(
            f"4 FAA: SEFA = SFAProc {q3(proc)} + sum m_i x SEFA_i {q3(pre_sefa)} = {q3(res.sefa)} tCO2e/t "
            "(2025/2620 Annex point 3.3, Equation 4)"
        )
    else:
        bm, notes = ds.find_benchmark(cn, "B", route, year)
        for n in notes:
            s.append(f"4 FAA: {n}")
        cf, cs = cbam_factor(year), cscf(year)
        res.sefa = cf * cs * bm.value
        if res.method == "actual":
            s.append(
                "4 FAA: ASSUMPTION: no actual SEFA supplied; default benchmark (Column B) used "
                "as approximation of Annex point 3"
            )
        s.append(
            f"4 FAA: SEFA = CBAM factor {cf} x CSCF {cs} x BM {bm.value}"
            f"{' (route ' + bm.production_route + ')' if bm.production_route else ''} = {q3(res.sefa)} tCO2e/t "
            f"[2025/2620 Equation 6; {bm.source}]"
        )
    res.free_allocation_adjustment = res.sefa * m
    s.append(f"4 FAA = SEFA x M = {q3(res.free_allocation_adjustment)} tCO2e (Equation 1)")

    # 5. carbon price paid ---------------------------------------------------
    if line.carbon_price_eff_eur_per_t is not None:
        if res.method != "actual":
            s.append(
                "5 carbon price: effective price ignored, default values allow only default carbon prices (Art. 9(4))"
            )
        else:
            ref_price = _need_ref(ref_price)
            res.carbon_price_reduction = line.carbon_price_eff_eur_per_t * m / ref_price
            s.append(
                f"5 carbon price: {line.carbon_price_eff_eur_per_t} EUR/t x {m} t / {ref_price} = "
                f"{q3(res.carbon_price_reduction)} certificates (2026/2498 Art. 7(1))"
            )
    if line.default_carbon_price_eur_per_tco2e is not None and not res.carbon_price_reduction:
        ref_price = _need_ref(ref_price)
        res.carbon_price_reduction = line.default_carbon_price_eur_per_tco2e * res.see * m / ref_price
        s.append(
            f"5 carbon price: default price {line.default_carbon_price_eur_per_tco2e} EUR/tCO2e x SEE {q3(res.see)}"
            f" x {m} t / {ref_price} = {q3(res.carbon_price_reduction)} certificates (2026/2498 Art. 7(2))"
        )

    # 6. certificates ----------------------------------------------------------
    raw = res.embedded_emissions - res.free_allocation_adjustment - res.carbon_price_reduction
    res.certificates = max(raw, ZERO)
    s.append(
        f"6 certificates = {q3(res.embedded_emissions)} - {q3(res.free_allocation_adjustment)} - "
        f"{q3(res.carbon_price_reduction)} = {q3(raw)}"
        + (" -> 0 (ASSUMPTION: not below zero per line)" if raw < 0 else "")
    )

    # 7. cost ------------------------------------------------------------------
    qp = quarter_price(line.import_date, year)
    chosen = price if price is not None else (qp if qp is not None else ref_price)
    if chosen is None:
        raise CalcError(f"no published certificate price for {year}; pass a price")
    res.certificate_price = chosen
    origin_of_price = (
        "given price"
        if price is not None
        else ("quarter of import (Art. 21(1a))" if qp is not None else "reference price")
    )
    res.cost_eur = res.certificates * res.certificate_price
    s.append(
        f"7 cost = {q3(res.certificates)} x {res.certificate_price} EUR ({origin_of_price}) = {q2(res.cost_eur)} EUR"
    )
    return res


def _text(v: object) -> str:
    """A string field of a possibly wrong-typed library line, for the error result."""
    return v if isinstance(v, str) else ""


def calculate(
    lines: list[ImportLine],
    year: int,
    price: Decimal | None = None,
    ref_price: Decimal | None = None,
) -> Report:
    """Estimate CBAM certificates and cost for one importer and one calendar year.

    ``price``: certificate price used for the cost (default: published quarterly price
    for the import date, else the reference price). ``ref_price``: yearly reference price
    for carbon-price deductions (default: computed from published prices).
    """
    if year not in SUPPORTED_YEARS:
        raise CalcError(f"year {year} not supported (CBAM benchmarks and CSCF cover 2026-2030)")
    _check_price(price, "price", positive=False)
    _check_price(ref_price, "ref_price", positive=True)
    notes: list[str] = []
    if ref_price is None and year == 2026:
        ref_price, note = reference_price(year)
        notes.append(f"reference price: {note}")
    elif ref_price is None:
        notes.append(f"reference price: none published for {year} in data")
    else:
        notes.append(f"reference price: {ref_price} EUR/tCO2e (given)")
    notes.append(f"reporting year y = import year {year} (ASSUMPTION: production year equals import year)")

    results: list[LineResult] = []
    for i, line in enumerate(lines, 1):
        try:
            results.append(_calc_line(line, year, ref_price, price))
        except (ds.DataError, CalcError) as exc:
            # keep the error line within the report schema: wrong-typed library values are named in the step
            mass = getattr(line, "net_mass_t", ZERO)
            if isinstance(mass, int) and not isinstance(mass, bool) and abs(mass) < MAX_AMOUNT:
                mass = Decimal(mass)
            r = LineResult(
                line_id=_text(getattr(line, "line_id", "")) or str(i),
                cn_code=_text(getattr(line, "cn_code", "")),
                origin=_text(getattr(line, "origin", "")),
                net_mass_t=mass if isinstance(mass, Decimal) and mass.is_finite() else ZERO,
                status="error",
            )
            r.steps.append(f"error: {exc}")
            results.append(r)

    thr = ds.parameters()["single_mass_threshold_t"]
    threshold = Decimal(thr["value"])
    excluded = set(thr["excludes_sectors"])
    mass = sum((r.net_mass_t for r in results if r.status == "ok" and r.sector not in excluded), ZERO)
    exempt = mass <= threshold and not any(r.status == "ok" and r.sector in excluded for r in results)
    verdict = (
        "EXEMPT (Art. 2a(1)); figures shown for information"
        if exempt
        else "obligations apply to ALL lines (Art. 2a(2))"
    )
    notes.append(
        f"de minimis: {mass} t net mass of CBAM goods (excl. electricity, hydrogen) vs {threshold} t threshold "
        f"-> {verdict} [{thr['source']}]"
    )
    ok = [r for r in results if r.status == "ok"]
    total_cert = sum((r.certificates for r in ok), ZERO)
    errors = sum(r.status == "error" for r in results)
    if errors:
        notes.append(f"{errors} line(s) could not be calculated; totals exclude them")
    notes.append("certificates are surrendered as whole units; the rounded-up total is an estimate (ASSUMPTION)")
    return Report(
        year=year,
        data_version=ds.data_version(),
        disclaimer=DISCLAIMER.format(version=ds.data_version()),
        lines=results,
        threshold_t=threshold,
        threshold_mass_t=mass,
        de_minimis_exempt=exempt,
        reference_price=ref_price,
        total_embedded_emissions=sum((r.embedded_emissions for r in ok), ZERO),
        total_free_allocation_adjustment=sum((r.free_allocation_adjustment for r in ok), ZERO),
        total_carbon_price_reduction=sum((r.carbon_price_reduction for r in ok), ZERO),
        total_certificates=total_cert,
        total_certificates_whole=int(total_cert.to_integral_value(rounding=ROUND_CEILING)),
        total_cost_eur=sum((r.cost_eur for r in ok), ZERO),
        notes=notes,
    )


# --- quarterly holding obligation (Art. 22(2)) -----------------------------------------------------------

HOLDING_FIRST_YEAR = 2027
QUARTER_ENDS = ((3, 31), (6, 30), (9, 30), (12, 31))


@dataclass
class HoldingQuarter:
    """Cumulative holding requirement at the end of one quarter."""

    quarter: str  # "Q1" .. "Q4"
    end: date
    lines: int
    net_mass_t: Decimal
    embedded_emissions: Decimal  # default values, no mark-up
    free_allocation_adjustment: Decimal
    net_emissions: Decimal  # sum over lines of max(embedded - FAA, 0)
    required_certificates: Decimal  # 50 % of net_emissions
    required_certificates_whole: int
    due: bool = True  # False before the 50 t threshold applies (Art. 22(2a))
    # which lines the figures cover: "all" (threshold exceeded, or nothing due: figures for information) or
    # "hydrogen" (only hydrogen is due; the other goods are still exempt under Art. 2a(1), see Art. 2a(4))
    due_scope: str = "all"


@dataclass
class HoldingReport:
    year: int
    data_version: str
    disclaimer: str
    quarters: list[HoldingQuarter]
    skipped: list[str]
    notes: list[str]
    threshold_exceeded_quarter: str | None = None  # quarter in which the 50 t threshold is first exceeded

    def to_dict(self) -> dict[str, Any]:
        def conv(o: Any) -> Any:
            if isinstance(o, Decimal):
                return str(o)
            if isinstance(o, date):
                return o.isoformat()
            if isinstance(o, dict):
                return {k: conv(v) for k, v in o.items()}
            if isinstance(o, list):
                return [conv(v) for v in o]
            return o

        out: dict[str, Any] = conv(asdict(self))
        return out


def _holding_line(line: ImportLine, year: int) -> tuple[Decimal, Decimal, str]:
    """Embedded emissions (default value, no mark-up), FAA and sector of one line, or raise CalcError."""
    cn = ds.normalize_cn(line.cn_code)
    entry = ds.find_scope(cn)
    if entry is None:
        raise CalcError(f"CN {cn} is not a CBAM good (Annex I)")
    if entry.ex and entry.cn == "25070080" and len(cn) == 10 and cn != "2507008080":
        raise CalcError("only calcined clay (TARIC 2507 00 80 80) is a CBAM good")
    origin = ds.resolve_origin(line.origin)
    if ds.exempt_origin(origin):
        raise CalcError(f"origin {origin} is listed in Annex III point 1")
    if entry.sector == "electricity":
        raise CalcError("electricity has no shipped default values; not included")
    dv, _ = ds.find_default(origin, cn)
    assert dv.total is not None
    embedded = dv.total * line.net_mass_t
    bm, _ = ds.find_benchmark(cn, "B", line.production_route or dv.production_route, year)
    return embedded, cbam_factor(year) * cscf(year) * bm.value * line.net_mass_t, entry.sector


def quarterly_holding(lines: list[ImportLine], year: int) -> HoldingReport:
    """Certificates to hold at the end of each quarter (Reg. (EU) 2023/956 Art. 22(2)).

    From 2027 the account must hold at the end of each quarter at least 50 % of the embedded emissions
    of all goods imported since 1 January, determined with default values without the mark-up
    (Art. 22(2)(a)), after the free allocation adjustment of Art. 31. Lines need an ``import_date`` in
    ``year``. The alternative based on last year's surrendered certificates (point (b)) is not computed.
    """
    if year < HOLDING_FIRST_YEAR or year not in SUPPORTED_YEARS:
        raise CalcError(
            f"the quarterly holding obligation (Art. 22(2)) applies from {HOLDING_FIRST_YEAR}; "
            f"supported years are {HOLDING_FIRST_YEAR}-{SUPPORTED_YEARS[-1]}"
        )
    per_line: list[tuple[date, Decimal, Decimal, Decimal, str]] = []  # date, mass, embedded, faa, sector
    skipped: list[str] = []
    for i, line in enumerate(lines, 1):
        cn_code, origin = getattr(line, "cn_code", ""), getattr(line, "origin", "")
        label = f"line {getattr(line, 'line_id', '') or i} (CN {cn_code}, {origin})"
        try:
            line = _check_line(line)
        except CalcError as exc:
            skipped.append(f"{label}: {exc}")
            continue
        if line.import_date is None or line.import_date.year != year:
            skipped.append(f"{label}: no import_date in {year}")
            continue
        try:
            embedded, faa, sector = _holding_line(line, year)
        except (ds.DataError, CalcError) as exc:
            skipped.append(f"{label}: {exc}")
            continue
        per_line.append((line.import_date, line.net_mass_t, embedded, faa, sector))

    # Art. 22(2a): the obligation applies from the end of the quarter after the one in which the
    # single mass-based threshold of Art. 2a is exceeded. Hydrogen is outside the threshold (Art. 2a(4)).
    thr = ds.parameters()["single_mass_threshold_t"]
    threshold = Decimal(thr["value"])
    excluded = set(thr["excludes_sectors"])
    h_dates = [x[0] for x in per_line if x[4] in excluded]
    first_h = min(h_dates) if h_dates else None
    h_quarter = next(
        (n for n, (month, day) in enumerate(QUARTER_ENDS, 1) if first_h and first_h <= date(year, month, day)),
        None,
    )
    exceeded: int | None = None
    for n, (month, day) in enumerate(QUARTER_ENDS, 1):
        end = date(year, month, day)
        mass = sum((x[1] for x in per_line if x[0] <= end and x[4] not in excluded), ZERO)
        if mass > threshold:
            exceeded = n
            break
    first_due = exceeded + 1 if exceeded is not None else 5

    quarters = []
    for n, (month, day) in enumerate(QUARTER_ENDS, 1):
        end = date(year, month, day)
        all_due = n >= first_due
        h_due = h_quarter is not None and n >= h_quarter
        scope = "hydrogen" if h_due and not all_due else "all"
        # Art. 2a(4): the threshold of Art. 2a does not apply to hydrogen, so hydrogen is due on its own while
        # the other goods stay exempt under Art. 2a(1) until the threshold is exceeded
        sel = [x for x in per_line if x[0] <= end and (scope == "all" or x[4] in excluded)]
        emb = sum((x[2] for x in sel), ZERO)
        faa = sum((x[3] for x in sel), ZERO)
        net = sum((max(x[2] - x[3], ZERO) for x in sel), ZERO)
        req = net / 2
        quarters.append(
            HoldingQuarter(
                quarter=f"Q{n}",
                end=end,
                lines=len(sel),
                net_mass_t=sum((x[1] for x in sel), ZERO),
                embedded_emissions=emb,
                free_allocation_adjustment=faa,
                net_emissions=net,
                required_certificates=req,
                required_certificates_whole=int(req.to_integral_value(rounding=ROUND_CEILING)),
                due=all_due or h_due,
                due_scope=scope,
            )
        )
    others = "for goods other than hydrogen " if h_quarter is not None else ""
    if exceeded is None:
        timing = (
            f"Art. 22(2a): the {threshold} t threshold (Art. 2a) is not exceeded by the dated lines; no quarter is "
            f"due {others}(figures for information). Certificates bought in expectation of exceeding it can be "
            "repurchased (Art. 23(2))"
        )
    elif exceeded == 4:
        timing = (
            f"Art. 22(2a): the {threshold} t threshold is first exceeded in Q4; the obligation falls due at the end "
            f"of the following quarter, outside this year; no quarter of this year is due {others}".rstrip()
        )
    else:
        timing = (
            f"Art. 22(2a): the {threshold} t threshold is first exceeded in Q{exceeded}; the obligation applies "
            f"from the end of Q{exceeded + 1} (cumulative since 1 January); earlier quarters are not due {others}"
        ).rstrip()
    if h_quarter is not None:
        timing += (
            f"; hydrogen is outside the threshold (Art. 2a(4)): hydrogen lines are due from the end of Q{h_quarter}, "
            "the quarter of the first hydrogen import (ASSUMPTION: no grace quarter as in Art. 22(2a)); in a "
            "quarter where only hydrogen is due (due_scope 'hydrogen') the figures cover the hydrogen lines only, "
            "because the other goods stay exempt under Art. 2a(1)"
        )
    notes = [
        timing,
        "Art. 22(2): from 2027 hold, at the end of each quarter, certificates for at least 50 % of the embedded "
        "emissions of all goods imported since 1 January, after the free allocation adjustment (Art. 31)",
        "basis: default values WITHOUT mark-up (Art. 22(2)(a), Annex IV point 4.1); the alternative of point (b), "
        "last year's surrendered certificates for the same CN code and origin, is not computed",
        "FAA per line = CBAM factor x CSCF x BM (Column B), as in 'calc'; each line is floored at zero (ASSUMPTION)",
        "carbon price paid abroad is not deducted (Art. 22(2) does not mention it); actual values are not used",
        "threshold mass counts only the lines in the table (dated, in scope, with a default value); "
        "goods outside the file are not known (ASSUMPTION)",
        "certificates already bought for an earlier quarter count towards later quarters: the table is cumulative",
    ]
    return HoldingReport(
        year=year,
        data_version=ds.data_version(),
        disclaimer=DISCLAIMER.format(version=ds.data_version()),
        quarters=quarters,
        skipped=skipped,
        notes=notes,
        threshold_exceeded_quarter=f"Q{exceeded}" if exceeded is not None else None,
    )
