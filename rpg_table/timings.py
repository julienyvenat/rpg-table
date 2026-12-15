"""Temps d'ouverture de la table et de changement de vue mesurés par le navigateur (CDC Accès rapide aux tables, lot 1,
ART-6 ; page santé SA-10b). Seuls la sorte et la durée sont gardés, en mémoire : ni joueur, ni partie, ni vue."""
from collections import deque
from statistics import median
from time import monotonic
from typing import Literal

from pydantic import Field, StrictInt

from rpg_table.schemas import Strict

TARGETS_MS = {'table_open': 3000, 'view_switch': 1000}
WINDOW_S = 3600
MAX_SAMPLES = 1000


class Timing(Strict):
    kind: Literal['table_open', 'view_switch']
    duration_ms: StrictInt = Field(ge=0, le=120000)


class Timings:
    def __init__(self, clock=monotonic):
        self.clock = clock
        self.samples = {kind: deque(maxlen=MAX_SAMPLES) for kind in TARGETS_MS}

    def add(self, kind, duration_ms):
        self.samples[kind].append((self.clock(), duration_ms))

    def summary(self):
        """Mesures de /healthz : par sorte, sur la dernière heure, médiane, maximum et dépassements de l'objectif."""
        since = self.clock() - WINDOW_S
        result = {'window_s': WINDOW_S}
        for kind, target in TARGETS_MS.items():
            values = [duration for at, duration in list(self.samples[kind]) if at > since]
            result[kind] = {'target_ms': target, 'count': len(values),
                            'p50_ms': round(median(values)) if values else None, 'max_ms': max(values, default=None),
                            'over_target': sum(value > target for value in values)}
        return result
