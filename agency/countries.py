"""Country reference profiles for LatAm delivery.

These are orientation notes for agents, NOT legal advice. Regulations change;
every profile carries a verification flag and agents are instructed to tag any
reliance on them with ⚠️ [LEGAL REVIEW] before anything reaches a client.
"""

from __future__ import annotations

LAST_REVIEWED = "2026-12"

COUNTRY_PROFILES: dict[str, dict] = {
    "DO": {
        "name": "República Dominicana",
        "currency": "DOP",
        "language": "es",
        "tax_authority": "DGII",
        "e_invoicing": "Comprobante Fiscal Electrónico (e-CF), Ley 32-23 — phased mandatory rollout",
        "data_protection": "Ley 172-13 sobre protección de datos personales",
    },
    "CO": {
        "name": "Colombia",
        "currency": "COP",
        "language": "es",
        "tax_authority": "DIAN",
        "e_invoicing": "Factura electrónica de venta (DIAN) — mandatory",
        "data_protection": "Ley 1581 de 2012 (Habeas Data); authority: SIC",
    },
    "MX": {
        "name": "México",
        "currency": "MXN",
        "language": "es",
        "tax_authority": "SAT",
        "e_invoicing": "CFDI 4.0 — mandatory",
        "data_protection": "LFPDPPP (new federal law published March 2025)",
    },
    "BR": {
        "name": "Brasil",
        "currency": "BRL",
        "language": "pt",
        "tax_authority": "Receita Federal",
        "e_invoicing": "NF-e / NFS-e — mandatory; consumption-tax reform (IBS/CBS) transition begins 2026",
        "data_protection": "LGPD, Lei 13.709/2018; authority: ANPD",
    },
    "PE": {
        "name": "Perú",
        "currency": "PEN",
        "language": "es",
        "tax_authority": "SUNAT",
        "e_invoicing": "Comprobantes de Pago Electrónicos (CPE) — mandatory",
        "data_protection": "Ley 29733 de Protección de Datos Personales",
    },
    "CL": {
        "name": "Chile",
        "currency": "CLP",
        "language": "es",
        "tax_authority": "SII",
        "e_invoicing": "Documento Tributario Electrónico (DTE) — mandatory",
        "data_protection": "Ley 19.628, reformed by Ley 21.719 (new regime phases in from Dec 2026)",
    },
    "AR": {
        "name": "Argentina",
        "currency": "ARS",
        "language": "es",
        "tax_authority": "ARCA (formerly AFIP)",
        "e_invoicing": "Factura electrónica — mandatory",
        "data_protection": "Ley 25.326 de Protección de Datos Personales",
    },
}


def get_profile(country_code: str) -> dict:
    code = country_code.strip().upper()
    if code not in COUNTRY_PROFILES:
        raise KeyError(
            f"No profile for '{country_code}'. Known: {', '.join(sorted(COUNTRY_PROFILES))}."
        )
    return {
        "code": code,
        **COUNTRY_PROFILES[code],
        "last_reviewed": LAST_REVIEWED,
        "verification_required": True,
        "caveat": (
            "Orientation only. Confirm current rules with a licensed local "
            "accountant/attorney before advising a client. Tag reliance with ⚠️ [LEGAL REVIEW]."
        ),
    }
