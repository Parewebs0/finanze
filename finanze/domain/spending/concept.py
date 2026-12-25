"""Reads the free text banks put in a movement."""

import re
import unicodedata
from enum import Enum
from typing import Optional

from pydantic.dataclasses import dataclass

MAX_KEY_LENGTH = 60


class MovementKind(str, Enum):
    CARD = "card"
    BIZUM = "bizum"
    TRANSFER = "transfer"
    DIRECT_DEBIT = "directDebit"
    CASH = "cash"
    REFUND = "refund"
    REVERSAL = "reversal"
    OTHER = "other"


@dataclass
class Concept:
    kind: MovementKind
    # Shop or company, or the text itself when nothing better is found
    merchant: Optional[str] = None
    # Private individual on the other side
    person: Optional[str] = None
    # Text written by whoever sent the money
    note: Optional[str] = None
    # Savings space of the same bank, usually missing from what it shares
    pocket: Optional[str] = None


_NO_NOTE = re.compile(r"^(sin concepto|no concept|bizum( de \w+)?|transferencia)\.?$")
# Revolut: "Enviada desde Revolut To Ana Ruiz"
_NOTE_AND_PEER = re.compile(r"^(?P<note>.+?)\s+(?:To|From)\s+(?P<text>[^,]+)$")
_POCKET = re.compile(
    r"\b(cuenta remunerada|cuenta de ahorro|savings? vault|savings account|vault|"
    r"instant access savings|flexible cash|hucha|pocket|bolsillo)\b"
)
_CARD_TAIL = re.compile(
    r"[, ]+(tarj(eta)?\b[\s.:*]*.*|comision\b.*|mastercard\b.*|visa\b.*)$",
    re.IGNORECASE,
)
_CARD = re.compile(
    r"^(?:pago movil en|compra internet en|compra en|compra|"
    r"transaccion contactless en|pago con tarjeta en|pago en|operacion con tarjeta en|"
    r"card payment(?: to)?|pago contactless en)\s+(?P<text>.+)$",
    re.IGNORECASE,
)
_REFUND = re.compile(
    r"^(?:devolucion(?: de)?(?: compra)?(?: en)?|abono (?:compra|devolucion)(?: en)?|"
    r"anulacion(?: compra)?(?: en)?|card refund(?: from)?|refund(?: from)?|"
    r"reembolso(?: de)?)\s+(?P<text>.+)$",
    re.IGNORECASE,
)
# "Devolución Bizum a favor de Ana Ruiz": what was sent to a person came back
_RETURNED = re.compile(
    r"^(?:bizum |transferencia )?a favor de\s*:?\s+(?P<text>.+)$", re.IGNORECASE
)
_REVERSAL = re.compile(r"^retrocesi[oó]n\b", re.IGNORECASE)
_PEER = re.compile(
    r"^(?P<kind>bizum|transferencia(?: inmediata| periodica| realizada| recibida)?|transfer)"
    r"\s+(?:enviad[oa] |recibid[oa] )?(?:de|a favor de|a|para|to|from)\s*:?\s+(?P<text>.+)$",
    re.IGNORECASE,
)
_REVOLUT_PEER = re.compile(
    r"^(?:to|from|a|de|payment from|transfer (?:to|from))\s+(?P<text>[^,]+)$",
    re.IGNORECASE,
)
_NOTE = re.compile(r"[, ]+concepto\s*:?\s*(?P<note>.*)$", re.IGNORECASE)
_DEBIT = re.compile(
    r"^(?:recibo|adeudo(?: recibido)?(?: de)?|domiciliacion|direct debit)\s+(?P<text>.+)$",
    re.IGNORECASE,
)
_CASH = re.compile(
    r"\b(reintegro|cajero|retirada(?: de)? efectivo|disposicion efectivo|cash withdrawal|atm)\b",
    re.IGNORECASE,
)
# Shops that add an order code or change their name in every payment
_BRANDS = [
    (re.compile(pattern, re.IGNORECASE), name)
    for pattern, name in (
        (r"^glovo", "Glovo"),
        (r"^(?:uber ?\*? ?eats|pmntsbveats)", "Uber Eats"),
        (r"^uber", "Uber"),
        (r"^just ?eat", "Just Eat"),
        (r"^(?:amazon|amzn)(?! prime)", "Amazon"),
        (r"^google (?:play|\*? ?play)", "Google Play"),
        (r"^bolt\b", "Bolt"),
        (r"^cabify", "Cabify"),
    )
]
_DATE_TAIL = re.compile(r"\s+\d{1,2}[/-]\d{1,2}[/-]\d{2,4}$")
# "O2 MOVIL - TELEFONICA MOVILES ESPANA SAU Nº RECIBO 0012 BBAAGG"
_RECEIPT_TAIL = re.compile(
    r"\s*(?:\bn[.ºo°]{0,2}\s*(?:de )?recibo|\bref\.? ?(?:mandato|recibo)|\bmandato)\b.*$",
    re.IGNORECASE,
)
_PAYMENT_GATEWAY = re.compile(
    r"^(?:bizum|loomisp?)[\s*]+(?=\w)|^(?:paypal|pp|sumup|sq|zettle|iz|stripe|klarna|google|adyen|redsys|ls|sp)\s*\*+\s*",
    re.IGNORECASE,
)
# "Shop S.L.", even when the bank cuts what follows: "Shop S.L. Ma"
_LEGAL_FORM = re.compile(r"(?<=\w) (?:s l(?: u)?|slu?|s a(?: u)?)(?: \w{1,3})?$")
_COMPANY = re.compile(
    r"\b(s\.?\s?l\.?\s?u?|s\.?\s?a\.?\s?u?|s\.?\s?c\.?\s?p?|s\.?\s?coop|ltd|inc|gmbh|llc|"
    r"limited|b\.?v|ayuntamiento|universidad|agencia|seguridad social|sepe|tgss|aeat)"
    r"(?=\.?$|[\s,.])",
    re.IGNORECASE,
)


def strip_accents(text: str) -> str:
    decomposed = unicodedata.normalize("NFKD", text)
    return "".join(c for c in decomposed if not unicodedata.combining(c))


def fold(text: Optional[str]) -> str:
    """Lowercase words without accents, digits or punctuation."""
    plain = strip_accents(text or "").lower()
    return " ".join(re.sub(r"[^a-z ]", " ", plain).split())


def merchant_key(text: Optional[str]) -> str:
    """Stable identity of a merchant or person across movements."""
    return _LEGAL_FORM.sub("", fold(text))[:MAX_KEY_LENGTH].strip()


def saved_keys(key: str) -> set[str]:
    """Keys a saved merchant answers to: its own, and the one it has now if it
    was saved before its name was read better."""
    return {key, merchant_key(_PAYMENT_GATEWAY.sub("", key))}


def is_company(name: Optional[str]) -> bool:
    return bool(name and _COMPANY.search(strip_accents(name).strip()))


def _tidy(text: str) -> str:
    text = " ".join(text.replace("*", " ").split()).strip(" ,.-:")
    return text.title() if text.isupper() else text


def _merchant(text: str) -> str:
    text = _CARD_TAIL.sub("", text).strip()
    text = _PAYMENT_GATEWAY.sub("", text)
    # "SHOP, CITY ES": keep the shop
    name = text.split(",", 1)[0]
    # Order codes glued to the name: "WWW.AMAZON*4E9QP8Q05"
    name = re.sub(r"\*[A-Z0-9]{5,}$", "", name.strip())
    name = re.sub(r"^www\.|\.(com|es|net|eu)$", "", name, flags=re.IGNORECASE)
    name = _DATE_TAIL.sub("", name)
    # Some terminals send "#" where the name has an "ñ"
    name = re.sub(r"(?<=[A-Za-z])#(?=[A-Za-z])", "ñ", name)
    for pattern, brand in _BRANDS:
        if pattern.match(name):
            return brand
    return _tidy(name) or _tidy(text)


def _biller(text: str) -> str:
    """Company of a direct debit, whose receipt number changes every month."""
    name = _RECEIPT_TAIL.sub("", text).strip()
    brand, _, company = name.partition(" - ")
    return _merchant(brand if company and is_company(company) else name or text)


def _note(text: Optional[str]) -> Optional[str]:
    cleaned = " ".join((text or "").split()).strip(" .,:")
    if not cleaned or _NO_NOTE.match(strip_accents(cleaned).lower()):
        return None
    return cleaned


def _peer(kind: MovementKind, text: str) -> Concept:
    note = None
    if match := _NOTE.search(text):
        note = _note(match.group("note"))
        text = text[: match.start()]
    name = _tidy(text)
    if is_company(name):
        return Concept(kind=kind, merchant=name, note=note)
    return Concept(kind=kind, person=name, note=note)


def read_concept(name: Optional[str], counterparty: Optional[str] = None) -> Concept:
    raw = " ".join((name or "").split())
    # Spanish banks write without accents, but not always
    text = strip_accents(raw)
    party = " ".join((counterparty or "").split())

    if (match := _POCKET.search(fold(raw))) and not _CARD.match(text):
        return Concept(kind=MovementKind.TRANSFER, pocket=match.group().title())
    if _REVERSAL.match(raw):
        return Concept(kind=MovementKind.REVERSAL, merchant=_tidy(party) or None)
    if _CASH.search(text) and not _CARD.match(text):
        return Concept(kind=MovementKind.CASH, merchant="Cajero")
    if match := _REFUND.match(text):
        source = raw if len(raw) == len(text) else text
        if returned := _RETURNED.match(source[match.start("text") :]):
            return _peer(MovementKind.REVERSAL, returned.group("text"))
        return Concept(
            kind=MovementKind.REFUND, merchant=_merchant(raw[match.start("text") :])
        )
    if match := _PEER.match(text):
        kind = (
            MovementKind.BIZUM
            if match.group("kind").lower() == "bizum"
            else MovementKind.TRANSFER
        )
        # strip_accents keeps the length of precomposed text, so the original
        # spelling can be recovered by position
        source = raw if len(raw) == len(text) else text
        return _peer(kind, source[match.start("text") :])
    if match := _CARD.match(text):
        source = raw if len(raw) == len(text) else text
        return Concept(
            kind=MovementKind.CARD, merchant=_merchant(source[match.start("text") :])
        )
    if match := _DEBIT.match(text):
        return Concept(
            kind=MovementKind.DIRECT_DEBIT,
            merchant=_biller(raw[match.start("text") :]) if raw else None,
        )
    if match := _REVOLUT_PEER.match(raw):
        return _peer(MovementKind.TRANSFER, match.group("text"))

    if match := _NOTE_AND_PEER.match(raw):
        concept = _peer(MovementKind.TRANSFER, match.group("text"))
        concept.note = concept.note or _note(match.group("note"))
        return concept

    merchant = _biller(party or raw) if (party or raw) else None
    note = _note(raw) if party and raw.lower() != party.lower() else None
    return Concept(kind=MovementKind.OTHER, merchant=merchant, note=note)
