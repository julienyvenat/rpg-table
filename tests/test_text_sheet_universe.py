"""R-4 : univers sans système de règles (édition inconnue de rpg-rules), personnage en fiche texte seule.

Vrai hub ; doubles de rpg-characters (fiche `sheet_mode: "text"`, mécanique refusée en 409 `text_only_sheet`) et de
rpg-rules (404 sur l'édition). La table se prépare et se joue : chat, dés, carte, horloge, groupe ; les fonctions
de règles se coupent proprement (renvoi au MJ, initiative impossible) au lieu de planter.
"""
import json
from uuid import uuid4

import httpx
import pytest
from sqlmodel import Session

from rpg_table.errors import TableError
from tests.test_battlemap import operation, owned
from tests.test_rooms import auth, live, path, resume, until  # noqa: F401 (fixture)
from tests.test_state import body

EDITION = 'homebrew-libre'


@pytest.fixture
def text_table(live, monkeypatch):
    from rpg_hub.core.campaigns import Campaign
    with Session(live.accounts.engine) as db:
        campaign = db.get(Campaign, live.campaign.id)
        campaign.edition_id = EDITION; db.add(campaign); db.commit()
    hero = owned(live)
    rules = []

    def rules_service(request):
        rules.append(request.url.path)
        return httpx.Response(404, json={'error': {'code': 'not_found'}})

    async def character(ref, context, rid, *, owners=None):
        if ref != hero:
            raise TableError(422)
        return {'id': ref.removeprefix('characters:'), 'name': 'Ysolde', 'owner_sub': live.alice.id, 'version': 1,
            'campaign_ref': context['campaign_ref'], 'universe_ref': context['universe_ref'], 'edition_id': EDITION,
            'sheet_mode': 'text', 'adapter_version': 'text', 'data': {'text_sheet': 'Barde errante, luth enchanté.'},
            'derived': {}, 'state': {}}

    async def read(service, route, rid, *, params=None):
        if service == 'characters' and route.endswith('/rules-context'):
            raise TableError(409, code='text_only_sheet')
        raise TableError(404)

    async def npc(ref, context, rid, **kwargs):
        raise TableError(422)

    async def combat_mechanics(token, context, rid, *, owners=None):
        from rpg_table.combat import mechanics
        return mechanics(await character(token['source_ref'], context, rid, owners=owners), context['edition_id'])

    async def validate_state(state, context, rid, **kwargs):
        for token in state.tokens:
            if token.source_ref.startswith('characters:'):
                await character(token.source_ref, context, rid)
        return {}

    sources = live.app.state.sources
    for name, value in (('character', character), ('read', read), ('npc', npc), ('combat_mechanics', combat_mechanics),
                        ('validate_state', validate_state),
                        ('origins', {'rules': 'https://rules.test', 'characters': 'https://characters.test'}),
                        ('transports', {'rules': httpx.MockTransport(rules_service)}), ('transport', None)):
        monkeypatch.setattr(sources, name, value, raising=False)
    return live, hero, rules


def test_unknown_edition_text_character_prepares_and_plays(text_table):
    live, hero, rules = text_table
    prepared = live.client.post(path(live, 'prepare'), headers=auth(live), json={'lang': 'fr'})
    assert prepared.status_code == 200, prepared.text
    assert prepared.json()['table_ready'] and prepared.json()['ai_gm'] == 'not_needed'
    command = body()
    command['state']['tokens'][0]['source_ref'] = hero
    placed = live.client.put(path(live, 'state'), headers=auth(live), json=command)
    assert placed.status_code == 200, placed.text
    state = live.client.get(path(live, 'state'), headers=auth(live, 'alice')).json()
    assert state['edition_id'] == EDITION and any(t['source_ref'] == hero for t in state['tokens'])
    hero_token = next(t['id'] for t in state['tokens'] if t['source_ref'] == hero)
    # Groupe : la fiche texte n'a pas de points de vie calculés, rien ne casse.
    party = live.client.get(path(live, 'party'), headers=auth(live, 'alice'))
    assert party.status_code == 200, party.text
    mine = next(c for c in party.json()['characters'] if c['ref'] == hero)
    assert mine['name'] == 'Ysolde' and mine['hp'] == {'current': None, 'max': None, 'temp': 0} and mine['ac'] is None
    assert 'detail' in mine and mine['detail']['spell_slots'] == []
    # Le joueur rejoint, parle et lance un dé.
    with live.client.websocket_connect(path(live), headers=auth(live, 'alice'), subprotocols=['rpg-table.v1']) as alice:
        assert any(t['source_ref'] == hero for t in resume(alice)['payload']['tokens'])
        alice.send_json({'v': 1, 'type': 'chat.send', 'request_id': str(uuid4()),
                         'payload': {'operation_id': str(uuid4()), 'text': 'Je joue un air.'}})
        assert until(alice, 'chat.message')['payload']['text'] == 'Je joue un air.'
    roll = live.client.post(path(live, 'rolls'), headers=auth(live, 'alice'),
                            json={'operation_id': str(uuid4()), 'expression': '1d20+2', 'visibility': 'public', 'reason': 'Charme'})
    assert roll.status_code == 200, roll.text
    # Règles coupées : la résolution devient un renvoi au MJ (rpg-rules ne connaît pas l'édition), sans erreur.
    version = live.client.get(path(live, 'state'), headers=auth(live)).json()['version']
    resolved = live.client.post(path(live, 'resolve'), headers=auth(live, 'alice'), json=operation(version) | {
        'action': {'kind': 'saving_throw', 'ability': 'dex', 'dc': 12, 'rollers': [hero_token], 'user': hero_token}})
    assert resolved.status_code == 200, resolved.text
    assert resolved.json()['outcome'] == 'gm_referral' and resolved.json()['rules']['referral']['reason'] == 'rules_unavailable'
    assert any(EDITION in route for route in rules)
    # L'horloge avance en secondes saisies ; une durée en unités de règles revient au MJ.
    clock = live.client.post(path(live, 'clock'), headers=auth(live), json=operation(version) | {'seconds': 60})
    assert clock.status_code == 200 and clock.json()['clock']['seconds'] == 60
    version = clock.json()['version']
    asked = live.client.post(path(live, 'clock'), headers=auth(live), json=operation(version) | {'duration': {'amount': 1, 'unit': 'hour'}})
    assert asked.status_code == 200 and asked.json()['outcome'] == 'gm_referral'
    # Pas d'initiative sans mécanique : un refus explicite et lisible, la partie continue.
    started = live.client.post(path(live, 'combat/start'), headers=auth(live), json=operation(version) | {'token_ids': [hero_token]})
    assert started.status_code == 422 and started.json()['error']['code'] == 'insufficient_data'
    assert live.client.get(path(live, 'state'), headers=auth(live)).json()['combat'] is None
    assert json.dumps(live.client.get(path(live, 'events'), headers=auth(live)).json())
