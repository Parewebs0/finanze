"""Built-in knowledge about Spanish shops and the words people write."""

import re
from typing import Optional

from domain.spending.categories import SAVINGS_INVESTMENT
from domain.spending.concept import fold

# First match wins, so specific names go before generic words. Patterns run on
# folded text: lowercase words, no accents, digits or punctuation
_MERCHANTS: list[tuple[str, str]] = [
    (
        SAVINGS_INVESTMENT,
        r"coinbase|binance|kraken|bit me|bitvavo|etoro|degiro|trade republic|"
        r"interactive brokers|indexa|myinvestor|finizens|inbestme|crypto com|freedom",
    ),
    (
        "restaurants",
        r"uber ?eats|glovo|just ?eat|deliveroo|telepizza|domino s|"
        r"mc ?donald|\bkfc\b|burger|starbucks|goiko|\bvips\b|foster|ginos|montaditos|"
        r"restaurant|\bbar\b|\bcafe|cafeteria|sushi|pizz|kebab|taberna|tasca|taper|vermut|"
        r"cervec|asador|gastro|helader|churrer|bocat|chiringuito|bodega|meson\b|ramen|"
        r"wok\b|\btaco|trattoria|croissant|brunch|hamburgues|arrocer|marisquer|parrilla|"
        r"rest\b|confiter|pasteler|obrador|^el moli\b",
    ),
    (
        "softwareAi",
        r"openai|chatgpt|anthropic|claude|cursor|github|\bgrok\b|\bxai\b|midjourney|"
        r"perplexity|notion|figma|vercel|digitalocean|hetzner|namecheap|godaddy|jetbrains|"
        r"elevenlabs|replit|lovable|supabase|railway app|\baws\b|openrouter|cloudflare|ngrok",
    ),
    (
        "subscriptions",
        r"netflix|spotify|\bhbo\b|disney|prime video|amazon prime|\bprime\b|dazn|filmin|"
        r"youtube|icloud|apple com|google one|google storage|audible|patreon|twitch|"
        r"playstation plus|google play|app store|crunchyroll|kindle|dropbox",
    ),
    ("services", r"\bgestoria|asesoria|abogad|notari|\bprocurador|registro mercantil"),
    (
        "transport",
        r"metro\b|cercanias|\bemt\b|\btmb\b|autobus|\bbus\b|\btaxi|cabify|\buber|\bbolt\b|"
        r"free ?now|blablacar|gasoliner|repsol|cepsa|moeve|\bbp\b|\bshell\b|\bgalp\b|"
        r"petro|plenoil|ballenoil|estacion de? ?ser|estacion serv|^tanking|empresa municip|^e ?s |parking|"
        r"aparcam|^saba\b|empark|telpark|elparking|autopista|peaje|\bitv\b|tranvia|gasolina",
    ),
    (
        "travel",
        r"ryanair|vueling|iberia\b|air europa|easyjet|booking|airbnb|hotel|hostal|hostel|"
        r"\brenfe\b|ouigo|\biryo\b|\bavlo\b|\balsa\b|edreams|expedia|volotea|trainline|"
        r"camping|\baena\b|wizz|lufthansa|\bviaje|vuelo|skyscanner",
    ),
    (
        "groceries",
        r"mercadona|carrefour|\bcarref|\blidl\b|\baldi\b|\bconsum\b|\bdia\b|eroski|alcampo|hipercor|"
        r"ahorramas|bonpreu|condis|supercor|coviran|\bspar\b|froiz|gadis|caprabo|"
        r"supermerc|\bsuper\b|fruter|carnicer|panader|pescader|masymas|family cash|supeco|"
        r"costco|alimentacion|mercado\b|hiperber|\bcompra semanal",
    ),
    (
        "beauty",
        r"primor|druni|sephora|peluquer|barber|estetic|\bnails\b|perfumer|depilac|\bspa\b",
    ),
    (
        "health",
        r"farmacia|\bfcia\b|dentista|clinic|dental|optica|hospital|fisio|medic|psicolog|"
        r"derma|podolog|laboratorio",
    ),
    (
        "insurance",
        r"seguros?\b|mapfre|allianz|\baxa\b|mutua|linea directa|generali|zurich|sanitas|"
        r"adeslas|\bdkv\b|asisa|\bverti\b|qualitas|ocaso",
    ),
    (
        "sports",
        r"\bgym\b|gimnas|fitness|crossfit|\bpadel\b|basic ?fit|vivagym|mcfit|altafit|"
        r"rocodromo|climb|^fed |federacion|montan|\bhsn|prozis|myprotein|decathlon|sprinter|\bsport|natacion|futbol|\bbox\b",
    ),
    (
        "leisure",
        r"loteria|eneba|instant gaming|\bonce\b|apuesta|\bcine|yelmo|cinesa|kinepolis|teatro|ticketmaster|ticket ?swap|"
        r"entradas|eventbrite|\bfever\b|steam|playstation|nintendo|\bxbox\b|museo|"
        r"concierto|discotec|\bpub\b|\bsala\b|casino|bolera|festival|copas",
    ),
    (
        "taxes",
        r"agencia tributaria|\baeat\b|hacienda|tributo|ayuntamiento|\bibi\b|impuesto|"
        r"seguridad social|\btgss\b|\breta\b|multa|\bdgt\b|\btasas?\b",
    ),
    (
        "utilities",
        r"iberdrola|endesa|naturgy|totalenergies|octopus|holaluz|\baguas?\b|hidro|"
        r"canal de isabel|vodafone|movistar|telefonica|orange|\bdigi\b|\blowi\b|pepephone|"
        r"yoigo|masmovil|jazztel|simyo|finetwork|internet|\bwifi\b|fibra\b|telecom|\bluz\b|\bgas\b",
    ),
    (
        "housing",
        r"alquiler|hipoteca|comunidad de? ?prop|inmobiliaria|fontaner|electricista|cerrajer",
    ),
    (
        "education",
        r"universidad|academia|udemy|coursera|domestika|colegio|escuela|libreria|\bcurso|"
        r"platzi|casa del libro",
    ),
    ("pets", r"veterinari|kiwoko|tiendanimal|mascota|\bpienso"),
    (
        "debt",
        r"prestamo|\bplazos\b|financiacion|cetelem|cofidis|aplazame|sequra|cuota credito",
    ),
    (
        "giftsDonations",
        r"donacion|cruz roja|unicef|caritas|\bregalo|florister|gofundme",
    ),
    (
        "shopping",
        r"amazon|amzn|\bzara\b|\bmango\b|\bh m\b|primark|\bikea\b|leroy|corte ingles|"
        r"media ?markt|pccomponentes|\bfnac\b|aliexpress|\bshein\b|\btemu\b|\bebay\b|"
        r"wallapop|vinted|\bnike\b|adidas|bershka|pull ?and|stradivarius|bricomart|obramat|"
        r"\bbazar|estanco|tabaco|\bjd\b|massimo|cortefiel|springfield|normal\b|tiger",
    ),
    ("fees", r"comision|cuota tarjeta|mantenimiento cuenta"),
]

_NOTES: list[tuple[str, str]] = [
    ("housing", r"\bcasa\b|\bpiso\b|alquiler|\brenta\b|fianza"),
    (
        "restaurants",
        r"\bcena|\bcomida|almuerzo|desayun|cervez|\bbirra|\bcanas?\b|merienda|sushi|"
        r"\bpizza|tapas|\bchino\b|hambur|kebab",
    ),
    ("transport", r"gasofa|gasolina|\bcoche\b|\btaxi|peaje|parking"),
    ("travel", r"\bviaje|\bhotel|\bvuelo|airbnb|escapada"),
    ("giftsDonations", r"regalo|cumple|\bboda"),
    ("leisure", r"entrada|concierto|fiesta|\bcopas"),
    ("groceries", r"\bsuper\b|mercadona|\bcompra\b"),
    ("sports", r"\bpadel|futbol|\bpista"),
]

_MERCHANT_PATTERNS = [(c, re.compile(p)) for c, p in _MERCHANTS]
_NOTE_PATTERNS = [(c, re.compile(p)) for c, p in _NOTES]

SALARY_NOTE = re.compile(r"\bnomina|\bsalario|payroll|\bsalary|paga extra|finiquito")
INVOICE_NOTE = re.compile(r"\bfactura|\binvoice|\bfra\b|honorarios")

# Labels Finanze ships with
LABEL_CATEGORIES = {
    "salary": "salary",
    "refunds": "refunds",
    "interest": "interest",
    "other_income": "otherIncome",
    "housing": "housing",
    "utilities": "utilities",
    "groceries": "groceries",
    "restaurants": "restaurants",
    "transport": "transport",
    "shopping": "shopping",
    "subscriptions": "subscriptions",
    "health": "health",
    "insurance": "insurance",
    "leisure": "leisure",
    "travel": "travel",
    "personal_care": "beauty",
    "pets": "pets",
    "family": "familyFriends",
    "gifts_donations": "giftsDonations",
    "taxes": "taxes",
    "bank_fees": "fees",
    "cash_withdrawal": "cashWithdrawal",
    "debt_payments": "debt",
    "internal_transfer": "ownTransfer",
    "savings_investment": SAVINGS_INVESTMENT,
}


_FINE = re.compile(r"\bmultas?\b|\bsancion|\bdgt\b|recargo")


def is_fine(*texts: Optional[str]) -> bool:
    """Fines and surcharges are never a business expense."""
    return any(_FINE.search(fold(text)) for text in texts)


def _first(patterns, text: str) -> Optional[str]:
    return next((c for c, pattern in patterns if pattern.search(text)), None)


def merchant_category(merchant: Optional[str]) -> Optional[str]:
    text = fold(merchant)
    return _first(_MERCHANT_PATTERNS, text) if text else None


def note_topic(note: Optional[str]) -> Optional[str]:
    """Category of the everyday words people use, without guessing shop names."""
    text = fold(note)
    return _first(_NOTE_PATTERNS, text) if text else None


def note_category(note: Optional[str]) -> Optional[str]:
    text = fold(note)
    if not text:
        return None
    return _first(_NOTE_PATTERNS, text) or _first(_MERCHANT_PATTERNS, text)
