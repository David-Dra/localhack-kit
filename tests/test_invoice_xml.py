"""Deterministic extraction and checks for electronic invoice XML."""

import pytest

from kit.capabilities import invoice_xml

UBL = b"""<?xml version="1.0"?>
<Invoice xmlns="urn:oasis:names:specification:ubl:schema:xsd:Invoice-2"
 xmlns:cac="urn:oasis:names:specification:ubl:schema:xsd:CommonAggregateComponents-2"
 xmlns:cbc="urn:oasis:names:specification:ubl:schema:xsd:CommonBasicComponents-2">
  <cbc:ID>INV-104</cbc:ID><cbc:IssueDate>2026-04-03</cbc:IssueDate>
  <cac:AccountingSupplierParty><cac:Party><cac:PartyName><cbc:Name>Example GmbH</cbc:Name>
  </cac:PartyName></cac:Party></cac:AccountingSupplierParty>
  <cac:TaxTotal><cbc:TaxAmount currencyID="EUR">19.00</cbc:TaxAmount></cac:TaxTotal>
  <cac:LegalMonetaryTotal><cbc:TaxExclusiveAmount currencyID="EUR">100.00</cbc:TaxExclusiveAmount>
   <cbc:TaxInclusiveAmount currencyID="EUR">119.00</cbc:TaxInclusiveAmount></cac:LegalMonetaryTotal>
</Invoice>"""

CII = b"""<rsm:CrossIndustryInvoice xmlns:rsm="urn:un:unece:uncefact:data:standard:CrossIndustryInvoice:100"
 xmlns:ram="urn:un:unece:uncefact:data:standard:ReusableAggregateBusinessInformationEntity:100"
 xmlns:udt="urn:un:unece:uncefact:data:standard:UnqualifiedDataType:100">
 <rsm:ExchangedDocument>
  <ram:ID>CI-204</ram:ID>
  <ram:IssueDateTime><udt:DateTimeString format="102">20260403</udt:DateTimeString></ram:IssueDateTime>
 </rsm:ExchangedDocument>
 <rsm:SupplyChainTradeTransaction>
  <ram:ApplicableHeaderTradeAgreement>
   <ram:SellerTradeParty><ram:Name>Beispiel AG</ram:Name></ram:SellerTradeParty>
  </ram:ApplicableHeaderTradeAgreement>
  <ram:ApplicableHeaderTradeSettlement><ram:SpecifiedTradeSettlementHeaderMonetarySummation>
   <ram:TaxBasisTotalAmount currencyID="EUR">200.00</ram:TaxBasisTotalAmount>
   <ram:TaxTotalAmount currencyID="EUR">38.00</ram:TaxTotalAmount>
   <ram:GrandTotalAmount currencyID="EUR">238.00</ram:GrandTotalAmount>
  </ram:SpecifiedTradeSettlementHeaderMonetarySummation></ram:ApplicableHeaderTradeSettlement>
 </rsm:SupplyChainTradeTransaction>
</rsm:CrossIndustryInvoice>"""


def test_ubl_facts_and_arithmetic():
    result = invoice_xml.parse(UBL)
    assert result["facts"] == {
        "format": "UBL",
        "invoice_number": "INV-104",
        "supplier": "Example GmbH",
        "date": "2026-04-03",
        "currency": "EUR",
        "net": "100.00",
        "tax": "19.00",
        "gross": "119.00",
        "difference": "0.00",
        "status": "verified",
    }
    assert "Example GmbH" in result["text"]


def test_cii_facts_and_arithmetic():
    facts = invoice_xml.parse(CII)["facts"]
    assert (facts["format"], facts["invoice_number"], facts["supplier"], facts["date"]) == (
        "CII",
        "CI-204",
        "Beispiel AG",
        "2026-04-03",
    )
    assert (facts["net"], facts["tax"], facts["gross"], facts["status"]) == ("200.00", "38.00", "238.00", "verified")


def test_mismatch_and_incomplete_are_not_marked_verified():
    mismatch = invoice_xml.parse(UBL.replace(b">119.00<", b">120.00<"))["facts"]
    incomplete = invoice_xml.parse(UBL.replace(b">19.00<", b">not-an-amount<"))["facts"]
    assert mismatch["status"] == "mismatch" and mismatch["difference"] == "-1.00"
    assert incomplete["status"] == "incomplete" and incomplete["difference"] is None


def test_non_two_decimal_currency_values_are_compared_without_rounding():
    xml = UBL.replace(b"119.00", b"1.007").replace(b"100.00", b"1.005").replace(b"19.00", b"0.001")
    facts = invoice_xml.parse(xml)["facts"]
    assert facts["status"] == "mismatch"
    assert facts["difference"] == "-0.001"


def test_unsafe_or_unsupported_xml_is_rejected():
    with pytest.raises(ValueError, match="DTD or entity"):
        invoice_xml.parse(b"<!DOCTYPE x [<!ENTITY x 'boom'>]><Invoice>&x;</Invoice>")
    with pytest.raises(ValueError, match="not a supported"):
        invoice_xml.parse(b"<Other/>")
