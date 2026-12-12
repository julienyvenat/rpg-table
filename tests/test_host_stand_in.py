"""Messages d'erreur guidés, lot 3 : remplaçant de l'hôte (ME-15, ME-16).

Hôte déconnecté : la partie continue, ses boutons passent au remplaçant désigné au hub (ou, sans lui, au premier joueur
arrivé), puis reviennent à l'hôte à sa reconnexion. Le remplaçant n'obtient que les boutons, jamais la console."""
from types import SimpleNamespace
from uuid import uuid4

from sqlmodel import Session

from rpg_table.realtime import Room, stand_in
from tests.test_console import call, console  # noqa: F401 (fixture)
from tests.test_rooms import live, resume, until  # noqa: F401 (fixture)
from tests.test_table_modes import ws


def peer(sub, role, token_use='user'):
    return SimpleNamespace(actor={'sub': sub, 'token_use': token_use}, role=role)


def room(*peers, arrivals=(), substitute=None):
    value = Room()
    value.peers = list(peers)
    value.arrivals = {sub: index for index, sub in enumerate(arrivals)}
    value.host = {'user_id': 'user/host', 'substitute_id': substitute}
    value.host_seen = True
    return value


def test_the_buttons_go_to_the_designated_stand_in_else_to_the_first_player_arrived():
    host, alice, bob = peer('user/host', 'gm'), peer('user/alice', 'player'), peer('user/bob', 'player')
    tv = peer('tv/1', 'player', token_use='tv')
    # Hôte connecté : personne ne le remplace.
    assert stand_in(room(host, alice, bob, arrivals=['user/bob', 'user/alice'])) is None
    # Hôte parti : le premier joueur arrivé parmi ceux qui sont là ; la TV ne compte pas.
    assert stand_in(room(tv, alice, bob, arrivals=['user/bob', 'user/alice'])) == 'user/bob'
    assert stand_in(room(tv, alice, arrivals=['user/bob', 'user/alice'])) == 'user/alice'
    # Le remplaçant désigné au hub passe avant, s'il est là ; absent, le premier arrivé reprend le relais.
    assert stand_in(room(alice, bob, arrivals=['user/bob', 'user/alice'], substitute='user/alice')) == 'user/alice'
    assert stand_in(room(bob, arrivals=['user/bob'], substitute='user/alice')) == 'user/bob'
    assert stand_in(room(tv)) is None
    # Hôte jamais venu (début de séance) : il n'est pas « déconnecté », personne ne tient ses boutons.
    early = room(alice, bob, arrivals=['user/bob', 'user/alice'])
    early.host_seen = False
    assert stand_in(early) is None


def presence(socket, people=None):
    """Prochaine présence ; avec `people`, la première qui compte autant de personnes connectées."""
    for _ in range(10):
        payload = until(socket, 'presence.updated')['payload']
        if people is None or len(payload['subjects']) == people:
            return payload
    raise AssertionError('presence')


def designate(live, user):
    from rpg_hub.core.accounts import now
    from rpg_hub.core.games import GameLobby
    with Session(live.accounts.engine) as db:
        lobby = db.get(GameLobby, 'session/' + live.session_id) or GameLobby(
            session_id='session/' + live.session_id, campaign_id=live.campaign.id, host_id=live.gm.id,
            join_token=str(uuid4()), created_at=now())
        lobby.substitute_id = user.id if user else None
        db.add(lobby); db.commit()


def test_disconnected_host_hands_the_buttons_to_a_stand_in_who_gives_them_back(console):
    live = console
    order = [{'kind': 'ai'}]
    call(live, 'PUT', '/relief', order=order)
    with ws(live, 'alice') as alice:
        resume(alice)
        assert presence(alice)['stand_in'] is None  # l'hôte n'est pas encore venu : pas « déconnecté »
        with ws(live, 'bob') as bob:
            resume(bob)
            with ws(live) as gm:
                resume(gm)
                assert presence(alice, 3)['stand_in'] is None
                # Hôte présent : un joueur n'a pas ses boutons.
                call(live, 'POST', '/relief/announce', 'alice', 403)
            # L'hôte se déconnecte : la partie continue, le premier joueur arrivé prend le relais.
            # (La diffusion faite à la fermeture du socket de l'hôte tourne dans le portail du TestClient qu'on ferme :
            # on lit donc la présence par une nouvelle connexion, qui la reçoit à son arrivée.)
            call(live, 'POST', '/relief/announce', 'bob', 403)
            with ws(live, 'alice') as again:
                resume(again)
                assert presence(again) == {'subjects': sorted([live.alice.id, live.bob.id]), 'stand_in': live.alice.id}
            # Le remplaçant suit l'ordre de l'hôte : il ne choisit pas le MJ suivant, ni lui-même.
            call(live, 'POST', '/relief/announce', 'alice', 403, to={'kind': 'human', 'subject': live.alice.id})
            announced = call(live, 'POST', '/relief/announce', 'alice')
            # Et il ne reçoit pas l'état de la console (ordre, réglages), seulement l'annonce faite.
            assert announced == {'relief': {'pending': {'to': {'kind': 'ai', 'subject': None},
                                                        'announced_at': announced['relief']['pending']['announced_at']}}}
            assert call(live, 'GET', '')['relief']['pending']['announced_by'] == live.alice.id
            assert until(bob, 'ai.handover')['payload']
            # Seulement les boutons : ni la console omnisciente ni ses autres commandes.
            call(live, 'GET', '', 'alice', 403)
            call(live, 'GET', '/journal', 'alice', 403)
            call(live, 'POST', '/relief/decision', 'alice', 403, decision='cancel')
            call(live, 'POST', '/ai/take-over', 'alice', 403)
            call(live, 'POST', '/relief/decision', decision='cancel')
            # Le remplaçant désigné au hub passe avant le premier arrivé, dès le contrôle de présence suivant.
            designate(live, live.bob)
            with ws(live, 'bob') as again:
                resume(again)
                assert presence(again)['stand_in'] == live.bob.id
            call(live, 'POST', '/relief/announce', 'alice', 403)
            # L'hôte revient : il reprend ses boutons.
            with ws(live) as gm:
                resume(gm)
                assert presence(gm)['stand_in'] is None
                call(live, 'POST', '/relief/announce', 'bob', 403)
