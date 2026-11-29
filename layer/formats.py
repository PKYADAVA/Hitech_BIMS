"""How Layer shows numbers, the same way on every screen.

Indian grouping (1,00,000), as the ERP's amounts are grouped elsewhere (``indian_currency``). Eggs and birds
are whole, money has two places, and rates and quantities lose the zeros that say nothing (5.6000 is 5.6).
Display only: nothing stored or worked out changes, and Excel gets real numbers (see ``Figure``).
"""
from decimal import ROUND_HALF_UP, Decimal


class Figure(str):
    """A number as it is shown. A screen, a PDF or the phone reads the text; a spreadsheet takes ``value``,
    so that its totals add up. Only what is formatted here is a Figure: a code or a name that happens to look
    like a number stays text. Put into a sentence it is ordinary text again."""

    __slots__ = ()

    @property
    def value(self):
        return Decimal(self.replace(",", ""))

    @property
    def excel_format(self):
        """The same number of decimal places as shown, and the + of a change."""
        places = len(self.partition(".")[2])
        shape = "#,##0" + ("." + "0" * places if places else "")
        return f"+{shape};-{shape};{shape}" if self.startswith("+") else shape


def _grouped(digits):
    if len(digits) <= 3:
        return digits
    head, last = digits[:-3], digits[-3:]
    parts = []
    while head:
        parts.insert(0, head[-2:])
        head = head[:-2]
    return ",".join(parts + [last])


def _text(number, places):
    text = f"{abs(number):.{places}f}"
    whole, _, fraction = text.partition(".")
    sign = "-" if number < 0 and text.strip("0.") else ""          # never "-0.00"
    return Figure(sign + _grouped(whole) + (f".{fraction}" if fraction else ""))


def number(value):
    """A whole number or a Decimal, grouped. Up to two places are kept as they are (money); longer ones lose
    their trailing zeros (rates, weighed quantities). Anything else comes back untouched."""
    if isinstance(value, bool) or not isinstance(value, (int, Decimal)):
        return value
    value = Decimal(value)
    if not value.is_finite():
        return str(value)
    places = max(-value.as_tuple().exponent, 0)
    text = _text(value, places)
    return Figure(text.rstrip("0").rstrip(".")) if places > 2 else text


def signed(value):
    """A change, with its direction: +500, -3, 0."""
    text = number(value)
    return Figure(f"+{text}") if value > 0 else text


def money(value):
    """Two places, always. Nothing is shown as 0.00."""
    return _text(Decimal(str(value or 0)), 2)


def whole(value):
    """A count of birds, or a capacity: no decimal places."""
    return _text(Decimal(str(value)).quantize(Decimal("1"), rounding=ROUND_HALF_UP), 0)


def plain_count(value):
    """An inventory quantity as a whole number when it is one (62006.00 -> 62006), so screens and Excel show
    eggs without empty decimals."""
    return int(value) if value == int(value) else value


def eggs(value):
    """A count of eggs. Inventory reports stock as 62006.00; the zeros are dropped, a real part is kept."""
    value = Decimal(str(value))
    return whole(value) if value == value.to_integral_value() else _text(value, 2)
