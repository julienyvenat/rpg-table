"""Lectures du codex qui ne retiennent jamais une action de règles (YVE-326) : attente courte, puis dernière valeur connue."""
import asyncio
from functools import partial
from time import monotonic

from rpg_table.errors import TableError
from rpg_table.logging_utils import log_event

PATIENCE = 2  # secondes : attente d'une lecture, comme les effets visuels
BRIEF = 0.2  # attente quand le codex vient de dépasser `PATIENCE` : les lectures suivantes d'une action ne se cumulent pas
SLOW_FOR = 10  # durée pendant laquelle il passe pour lent ; une seule lecture réussie y met fin
KEPT = 1000


class LastKnown:
    """La lecture trop longue n'est pas abandonnée : elle finit en arrière-plan (dans le délai de `Sources.read`) et sert à
    l'action suivante ; une même clé n'est jamais lue deux fois en même temps. En mémoire, rien au redémarrage."""

    def __init__(self):
        self.values, self.running, self.slow_until = {}, {}, 0.0

    async def read(self, key, load, rid, *, stale=True):
        """Valeur de `load()`, sinon la dernière connue de `key` si le codex est lent ou injoignable (503) ; son erreur s'il
        n'y en a pas, ou si `stale` est faux. Un refus (élément supprimé, hors de la campagne) oublie la valeur. `key` porte la campagne."""
        task = self.running.get(key)
        if task is None:
            task = self.running[key] = asyncio.get_running_loop().create_task(load())
            task.add_done_callback(partial(self.finished, key))
        await asyncio.wait({task}, timeout=BRIEF if monotonic() < self.slow_until else PATIENCE)
        if not task.done():
            self.slow_until = monotonic() + SLOW_FOR
        elif not task.cancelled() and task.exception() is None:
            return task.result()
        elif not task.cancelled() and not unreachable(task.exception()):
            raise task.exception()
        known = stale and key in self.values
        log_event('codex.last_known' if known else 'codex.unavailable', 'Codex slow or unreachable during a rules action',
                  'WARNING', request_id=rid)
        if known:
            return self.values[key]
        raise TableError(503)

    def finished(self, key, task):
        self.running.pop(key, None)
        if task.cancelled():
            return
        error = task.exception()
        if error is None:
            self.slow_until = 0.0
            self.values.pop(key, None)
            self.values[key] = task.result()  # la plus récente à la fin : la plus ancienne part la première
            while len(self.values) > KEPT:
                self.values.pop(next(iter(self.values)))
        elif not unreachable(error):
            self.values.pop(key, None)


def unreachable(error):
    return isinstance(error, TableError) and error.status == 503
