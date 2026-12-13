"""Pause du tour d'un joueur déconnecté (CDC « Messages d'erreur guidés », lot 2, ME-14).

En combat, quand c'est le tour du personnage d'un joueur qui n'a plus aucune connexion à la table, le tour est mis en
pause (`turn.paused`, à tous les écrans) ; si le joueur revient, il reprend (`turn.resumed`). Sinon, au bout du délai
choisi par l'hôte (réglages de la console, 60 s par défaut), la table passe le tour elle-même : changement d'état
`combat.turn_passed`, au nom de `service/table`. Le tour n'est jamais bloqué.

Une coupure plus courte que GRACE (reconnexion automatique du navigateur) ne met rien en pause. Les créatures du MJ, les
jetons cachés et les personnages sans joueur ne sont jamais concernés. La pause vit en mémoire : après un redémarrage,
la première présence ou le premier changement d'état la relance avec un délai complet.
"""
import asyncio
from contextlib import suppress
from copy import deepcopy
from time import monotonic
from uuid import NAMESPACE_URL, uuid5

from sqlmodel import Session

from rpg_table.errors import TableError, request_id
from rpg_table.logging_utils import log_event

GRACE = 3.0
RETRY = 2.0
ATTEMPTS = 3
ACTOR = 'service/table'


class TurnPauses:
    def __init__(self, rooms):
        self.rooms, self.store = rooms, rooms.store
        self.paused = {}  # session -> {'key', 'token_id', 'owner', 'deadline', 'seconds'}
        self.tasks = {}

    def delay(self, session_id):
        console = getattr(self.rooms, 'console', None)
        return console.turn_pause_seconds(session_id) if console is not None else 60

    def poke(self, session_id):
        """Présence ou état changés : réévaluer la pause de cette partie (jamais en ligne, jamais bloquant)."""
        with suppress(RuntimeError):
            task = self.tasks.get(session_id)
            if task is not None and not task.done():
                task.cancel()
            self.tasks[session_id] = asyncio.get_running_loop().create_task(self.run(session_id))

    def connected(self, session_id, subject):
        room = self.rooms.rooms.get(session_id)
        return room is not None and any(peer.actor.get('sub') == subject and peer.actor.get('token_use') == 'user'
                                        for peer in tuple(room.peers))

    def situation(self, session_id):
        """Le tour en cours appartient-il à un joueur absent ? (clé du tour, jeton, joueur) ou None."""
        from rpg_table.store import PersistentState, RoomRecord
        with self.store.lock, Session(self.store.engine) as db:
            record, room = db.get(PersistentState, session_id), db.get(RoomRecord, session_id)
            if record is None or room is None:
                return None
            try:
                self.store.require_running(db, session_id)
            except TableError:
                return None
            state = deepcopy(record.data)
        combat = state.get('combat')
        if not combat:
            return None
        token = next((t for t in state['tokens'] if t['id'] == combat.get('active_token_id')), None)
        if (token is None or token.get('visibility') != 'public' or not token['source_ref'].startswith('characters:')
                or not token.get('owner_sub') or self.connected(session_id, token['owner_sub'])):
            return None
        # Un nouveau combat repart au round 1 : ses jets d'initiative le distinguent du précédent.
        fight = min((str(entry.get('roll_id') or '') for entry in combat.get('order') or []), default='')
        return {'key': f"{fight}:{combat['round']}:{token['id']}", 'token_id': token['id'], 'owner': token['owner_sub'],
                'campaign': room.campaign_ref, 'version': room.version, 'state': state}

    async def broadcast(self, session_id, kind, payload):
        from rpg_table.realtime import Room
        await self.rooms.broadcast(self.rooms.rooms.setdefault(session_id, Room()), {'v': 1, 'type': kind, 'payload': payload})

    async def resume(self, session_id, reason):
        pause = self.paused.pop(session_id, None)
        if pause is not None:
            await self.broadcast(session_id, 'turn.resumed', {'token_id': pause['token_id'], 'reason': reason})

    async def run(self, session_id):
        try:
            await self.evaluate(session_id)
        except asyncio.CancelledError:
            raise
        except Exception as error:
            # Jamais de blocage : la prochaine présence ou le prochain changement d'état réévalue la pause.
            log_event('table.turn_pause_failed', 'Turn pause evaluation failed', 'ERROR', session_id=session_id,
                      error_type=type(error).__name__)

    async def evaluate(self, session_id):
        while True:
            found = self.situation(session_id)
            pause = self.paused.get(session_id)
            if pause is not None and (found is None or found['key'] != pause['key']):
                # Le joueur est revenu, ou le tour a changé autrement (MJ, fin du combat).
                await self.resume(session_id, 'back' if self.connected(session_id, pause['owner']) else 'changed')
                pause = None
            if found is None:
                return
            if pause is None:
                await asyncio.sleep(GRACE)
                again = self.situation(session_id)
                if again is None or again['key'] != found['key']:
                    continue
                seconds = self.delay(session_id)
                pause = {'key': found['key'], 'token_id': found['token_id'], 'owner': found['owner'],
                         'seconds': seconds, 'deadline': monotonic() + seconds}
                self.paused[session_id] = pause
            # Annoncé à chaque réévaluation : un écran qui (re)vient à la table voit la pause en cours.
            await self.broadcast(session_id, 'turn.paused', {'token_id': pause['token_id'], 'seconds': pause['seconds'],
                                                             'remaining': max(0, round(pause['deadline'] - monotonic()))})
            await asyncio.sleep(max(0.0, pause['deadline'] - monotonic()))
            # Le passage du tour ne doit pas être interrompu par une nouvelle réévaluation.
            if not await asyncio.shield(self.pass_turn(session_id, pause)) and self.paused.get(session_id) is pause:
                # État changé au même instant : nouvel essai un peu plus tard, jamais en boucle serrée ; au-delà de
                # quelques échecs, la pause est levée (le MJ garde « Tour suivant ») plutôt que de rester affichée.
                pause['failures'] = pause.get('failures', 0) + 1
                if pause['failures'] >= ATTEMPTS:
                    log_event('table.turn_pass_failed', 'Absent player turn could not be passed', 'WARNING',
                              session_id=session_id)
                    await self.resume(session_id, 'changed')
                    return
                pause['deadline'] = monotonic() + RETRY

    async def pass_turn(self, session_id, pause):
        from rpg_table.battlemap import Versioned
        from rpg_table.combat import next_combat
        from rpg_table.realtime import Room
        from rpg_table.state import State
        room = self.rooms.rooms.setdefault(session_id, Room())
        created = False
        async with room.lock:
            found = self.situation(session_id)
            if found is None or found['key'] != pause['key']:
                return False
            before = found['state']
            owners = {t['source_ref']: t['owner_sub'] for t in before['tokens'] if t.get('owner_sub')}
            # Même tour, même opération : un second passage rend l'événement déjà écrit au lieu d'avancer encore.
            command = Versioned(operation_id=uuid5(NAMESPACE_URL, f'turn-pause:{session_id}:{pause["key"]}:{found["version"]}'),
                                expected_version=found['version'])

            def prepare(db, record, state):
                state = deepcopy(state)
                next_combat(state)
                return state

            def validated(state):
                clean = deepcopy(state)
                for token in clean['tokens']:
                    token.pop('owner_sub', None)
                return State.model_validate(clean)
            try:
                event, created = self.store.update_state(session_id, found['campaign'], ACTOR, command, owners,
                    action='combat.next', transform=validated, prepare=prepare,
                    change={'type': 'combat.turn_passed', 'token_id': pause['token_id']})
            except TableError:
                return False  # l'état a changé entre-temps : nouvel essai après RETRY
            self.paused.pop(session_id, None)
            if created:
                await self.rooms.broadcast(room, event)
            await self.broadcast(session_id, 'turn.resumed', {'token_id': pause['token_id'], 'reason': 'passed'})
        if created:
            log_event('table.turn_passed', 'Absent player turn passed', session_id=session_id)
            await self.follow_up(session_id, before, str(command.operation_id))
        return True

    async def follow_up(self, session_id, before, operation):
        """Fin et début de tour (conditions, horloge, zones) au nom d'un hôte présent, comme un « Tour suivant »."""
        room = self.rooms.rooms.get(session_id)
        host = next((peer.actor for peer in tuple(room.peers) if room and peer.role == 'gm'
                     and peer.actor.get('token_use') == 'user'), None) if room else None
        if host is None:
            # Sans hôte connecté (MJ IA seul), les fins et débuts de tour des règles attendent le prochain « Tour suivant ».
            log_event('table.turn_passed_without_host', 'Turn passed without host follow-up', 'WARNING', session_id=session_id)
            return
        rid = request_id()
        resolver, zones = getattr(self.rooms, 'resolver', None), getattr(self.rooms, 'zones', None)
        if resolver is not None:
            with suppress(Exception):
                await resolver.turn_changed(host, session_id, before, operation, rid)
        if zones is not None:
            with suppress(Exception):
                await zones.after_turn(host, session_id, before, str(uuid5(NAMESPACE_URL, operation + ':zones')), rid)

    async def close(self):
        for task in tuple(self.tasks.values()):
            task.cancel()
            with suppress(asyncio.CancelledError, Exception):
                await task
