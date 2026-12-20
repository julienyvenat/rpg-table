"""Bounded additive dice notation, evaluated only by the server's cryptographic RNG."""
from dataclasses import dataclass
import re
import secrets
from typing import Annotated, Literal
from uuid import UUID

from pydantic import Field

from rpg_table.errors import TableError
from rpg_table.schemas import Strict

TERM = re.compile(r'([+-]?)(?:([0-9]*)d([0-9]+)|([0-9]+))')


class RollCommand(Strict):
    operation_id: UUID
    expression: str = Field(min_length=1, max_length=128, strict=True)
    visibility: Literal['public', 'gm'] = 'public'
    reason: str = Field(default='', max_length=200, strict=True)
    lang: Literal['en', 'fr'] = 'en'
    # Real dice (FP-8): faces read by the player, in expression order (two d20 for adv/dis).
    # The server still parses the expression and adds every modifier itself.
    entered: list[Annotated[int, Field(ge=1, le=1000, strict=True)]] | None = Field(default=None, min_length=1, max_length=100)

    def hashed(self, normalized):
        request = self.model_dump(mode='json') | {'expression': normalized}
        if request['entered'] is None:
            # Server rolls keep the hash they had before manual entry existed.
            del request['entered']
        return request


class RollCorrection(Strict):
    """Typo on a real die (JU-15): the faces the player meant, in the order of the roll's dice."""
    operation_id: UUID
    entered: list[Annotated[int, Field(ge=1, le=1000, strict=True)]] = Field(min_length=1, max_length=100)
    lang: Literal['en', 'fr'] = 'en'


@dataclass(frozen=True)
class Expression:
    terms: tuple
    mode: str
    normalized: str


def parse(expression: str) -> Expression:
    if not isinstance(expression, str) or not 1 <= len(expression) <= 128:
        raise TableError(422)
    value = expression.strip().lower()
    mode = 'normal'
    match = re.search(r' +(adv|dis)$', value)
    if match:
        mode, value = match[1], value[:match.start()]
    value = value.replace(' ', '')
    terms, count, modifier, position = [], 0, 0, 0
    while position < len(value):
        match = TERM.match(value, position)
        if not match or position and not match[1]:
            raise TableError(422)
        sign = -1 if match[1] == '-' else 1
        if match[3] is not None:
            n, sides = int(match[2] or '1'), int(match[3])
            if not 1 <= n <= 100 or not 2 <= sides <= 1000:
                raise TableError(422)
            count += n
            terms.append((sign, n, sides))
        else:
            amount = int(match[4])
            if amount > 10000:
                raise TableError(422)
            modifier += sign * amount
            terms.append((sign, amount, 0))
        if count > 100 or len(terms) > 20:
            raise TableError(422)
        position = match.end()
    if not count or abs(modifier) > 10000:
        raise TableError(422)
    if mode != 'normal' and (terms[0] != (1, 1, 20) or len(terms) > 2 or len(terms) == 2 and terms[1][2] != 0):
        raise TableError(422)
    parts = []
    for i, (sign, n, sides) in enumerate(terms):
        parts.append(('-' if sign < 0 else '+' if i else '') + (f'{n}d{sides}' if sides else str(n)))
    return Expression(tuple(terms), mode, ''.join(parts) + (' ' + mode if mode != 'normal' else ''))


def evaluate(expression: Expression, *, randbelow=None, entered=None):
    rng = randbelow or secrets.randbelow
    if entered is not None:
        faces = iter(entered)
        expected = sum(2 if expression.mode != 'normal' else count for _, count, sides in expression.terms if sides)
        if len(entered) != expected:
            raise TableError(422)
        sides_list = [sides for _, count, sides in expression.terms if sides
                      for _ in range(2 if expression.mode != 'normal' else count)]
        if any(not 1 <= face <= sides for face, sides in zip(entered, sides_list)):
            raise TableError(422)
        rng = lambda sides: next(faces) - 1
    terms, dice, kept, modifier = [], [], [], 0
    for sign, count, sides in expression.terms:
        if sides:
            raw = [rng(sides) + 1 for _ in range(2 if expression.mode != 'normal' else count)]
            chosen = [max(raw) if expression.mode == 'adv' else min(raw)] if expression.mode != 'normal' else raw[:]
            dice.extend(raw)
            kept.extend(sign * die for die in chosen)
            terms.append({'sign': sign, 'count': count, 'sides': sides, 'dice': raw, 'kept': chosen})
        else:
            modifier += sign * count
            terms.append({'modifier': sign * count})
    is_d20 = expression.terms[0] == (1, 1, 20) and all(not t[2] for t in expression.terms[1:])
    natural = kept[0] if is_d20 else None
    return {'expression': expression.normalized, 'source': 'manual' if entered is not None else 'server',
        'terms': terms, 'dice': dice, 'kept': kept,
        'modifier': modifier, 'total': sum(kept) + modifier, 'mode': expression.mode,
        'natural': natural, 'crit': {20: 'crit', 1: 'fumble'}.get(natural)}
