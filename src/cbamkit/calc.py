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

from dataclasses import asdict, dataclass, field
from datetime import date
from decimal import ROUND_CEILING, ROUND_HALF_UP, Decimal
from typing import Any

from . import dataset as ds

DISCLAIMER = (
    "NOT LEGAL OR TAX ADVICE. Estimate only, based on cbamkit data version {version}. "
    "Verify every figure against the official acts and your verifier before declaring."
)

ZERO = Decimal(0)
SUPPORTED_YEARS = range(2026, 2031)


class CalcError(ValueError):
    """Raised for input that cannot be processed."""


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


def q3(x: Decimal) -> Decimal:
    return x.quantize(Decimal("0.001"), rounding=ROUND_HALF_UP)


def q2(x: Decimal) -> Decimal:
    return x.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)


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


def _calc_line(
    line: ImportLine,
    year: int,
    ref_price: Decimal | None,
    price: Decimal | None,
) -> LineResult:
    res = LineResult(
        line_id=line.line_id,
        cn_code=line.cn_code,
        origin=line.origin,
        net_mass_t=line.net_mass_t,
        status="ok",
    )
    s = res.steps
    m = line.net_mass_t
    if m < 0:
        raise CalcError("net mass must not be negative")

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
    if line.actual_direct_see is not None:
        res.method = "actual"
        indirect = line.actual_indirect_see or ZERO
        if entry.direct_emissions_only and indirect:
            s.append("2 SEE: indirect emissions ignored for an Annex II good (Art. 7(1))")
            indirect = ZERO
        res.see = line.actual_direct_see + indirect
        s.append(
            f"2 SEE: actual values {line.actual_direct_see} direct + {indirect} indirect = {res.see} tCO2e/t "
            "(must be verified, Art. 8)"
        )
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
            r = LineResult(
                line_id=line.line_id or str(i),
                cn_code=line.cn_code,
                origin=line.origin,
                net_mass_t=line.net_mass_t,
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
