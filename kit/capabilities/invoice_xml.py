"""Small, dependency-free reader for the invoice facts that XML standards encode explicitly.

This is intentionally independent code: it reads the relevant UBL and UN/CEFACT CII fields and
checks arithmetic locally. It does not make model calls or execute anything from an invoice.
"""

from __future__ import annotations

import datetime as dt
import re
import xml.etree.ElementTree as ET
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation

MAX_XML_BYTES = 5 * 1024 * 1024


def _name(node: ET.Element) -> str:
    return node.tag.rsplit("}", 1)[-1]


def _children(node: ET.Element, wanted: str) -> list[ET.Element]:
    return [child for child in node if _name(child) == wanted]


def _first(node: ET.Element, path: tuple[str, ...]) -> ET.Element | None:
    current = [node]
    for part in path:
        current = [child for parent in current for child in _children(parent, part)]
        if not current:
            return None
    return current[0]


def _text(node: ET.Element | None) -> str:
    return " ".join("".join(node.itertext()).split()) if node is not None else ""


def _amount(node: ET.Element | None) -> Decimal | None:
    raw = _text(node)
    if not re.fullmatch(r"-?\d{1,15}(?:\.\d{1,4})?", raw):
        return None
    try:
        value = Decimal(raw)
    except InvalidOperation:
        return None
    return value if value.is_finite() else None


def _money(value: Decimal | None) -> str | None:
    if value is None:
        return None
    places = max(2, -value.as_tuple().exponent)
    return f"{value.quantize(Decimal(1).scaleb(-places), rounding=ROUND_HALF_UP):.{places}f}"


def _currency(*nodes: ET.Element | None) -> str:
    for node in nodes:
        if node is not None and (code := node.attrib.get("currencyID", "").strip()):
            return code[:3].upper()
    return ""


def _date(value: str) -> str:
    value = value.strip()
    for fmt in ("%Y-%m-%d", "%Y%m%d"):
        try:
            return dt.datetime.strptime(value[:10], fmt).date().isoformat()
        except ValueError:
            pass
    return ""


def _supplier_ubl(root: ET.Element) -> str:
    party = _first(root, ("AccountingSupplierParty", "Party"))
    if party is None:
        party = _first(root, ("AccountingSupplierParty",))
    if party is None:
        return ""
    for path in (("PartyName", "Name"), ("PartyLegalEntity", "RegistrationName")):
        if value := _text(_first(party, path)):
            return value
    return ""


def parse(data: bytes) -> dict:
    """Return normalized metadata and searchable text for a UBL Invoice or CII CrossIndustryInvoice."""
    if not data or len(data) > MAX_XML_BYTES:
        raise ValueError(f"XML invoice must be between 1 byte and {MAX_XML_BYTES // (1024 * 1024)} MB")
    if re.search(rb"<!\s*(DOCTYPE|ENTITY)\b", data, re.I):
        raise ValueError("XML invoices with DTD or entity declarations are not accepted")
    try:
        root = ET.fromstring(data)
    except ET.ParseError as exc:
        raise ValueError("invalid invoice XML") from exc

    root_name = _name(root)
    if root_name == "Invoice":  # UBL 2.x
        fmt = "UBL"
        invoice_id = _text(_first(root, ("ID",)))
        supplier = _supplier_ubl(root)
        issue_date = _date(_text(_first(root, ("IssueDate",))))
        net_node = _first(root, ("LegalMonetaryTotal", "TaxExclusiveAmount"))
        tax_node = _first(root, ("TaxTotal", "TaxAmount"))
        gross_node = _first(root, ("LegalMonetaryTotal", "TaxInclusiveAmount"))
    elif root_name == "CrossIndustryInvoice":  # UN/CEFACT CII (Factur-X / ZUGFeRD)
        fmt = "CII"
        invoice_id = _text(_first(root, ("ExchangedDocument", "ID")))
        supplier_path = (
            "SupplyChainTradeTransaction",
            "ApplicableHeaderTradeAgreement",
            "SellerTradeParty",
            "Name",
        )
        supplier = _text(_first(root, supplier_path))
        issue_date = _date(_text(_first(root, ("ExchangedDocument", "IssueDateTime", "DateTimeString"))))
        settlement = ("SupplyChainTradeTransaction", "ApplicableHeaderTradeSettlement")
        summation = (*settlement, "SpecifiedTradeSettlementHeaderMonetarySummation")
        net_node = _first(root, (*summation, "TaxBasisTotalAmount"))
        tax_node = _first(root, (*settlement, "SpecifiedTradeSettlementHeaderMonetarySummation", "TaxTotalAmount"))
        gross_node = _first(root, (*summation, "GrandTotalAmount"))
    else:
        raise ValueError("XML file is not a supported UBL Invoice or CII CrossIndustryInvoice")

    net, tax, gross = _amount(net_node), _amount(tax_node), _amount(gross_node)
    currencies = {
        node.attrib["currencyID"].strip().upper()
        for node in (net_node, tax_node, gross_node)
        if node is not None and node.attrib.get("currencyID", "").strip()
    }
    currency = _currency(net_node, tax_node, gross_node)
    if net is not None and tax is not None and gross is not None and len(currencies) <= 1:
        difference = net + tax - gross
        status = "verified" if difference == 0 else "mismatch"
    else:
        difference = None
        status = "incomplete"

    facts = {
        "format": fmt,
        "invoice_number": invoice_id[:100],
        "supplier": supplier[:160],
        "date": issue_date,
        "currency": currency,
        "net": _money(net),
        "tax": _money(tax),
        "gross": _money(gross),
        "difference": _money(difference),
        "status": status,
    }
    lines = [f"{key}: {value}" for key, value in facts.items() if value not in ("", None)]
    # Include the XML's text values to keep the archived document searchable without passing it to a model.
    lines.extend(" ".join("".join(node.itertext()).split()) for node in root.iter() if not list(node) and _text(node))
    return {"facts": facts, "text": "\n".join(lines)}
