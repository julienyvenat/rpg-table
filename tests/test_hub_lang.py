"""YVE-568 : la table demande au hub le contexte de la séance dans la langue de l'écran (le hub répond en anglais sans `lang`)."""
import asyncio
from time import time
from types import SimpleNamespace
from uuid import uuid4

import httpx
import pytest

from rpg_table.hub import Hub


def call(actor, session, *, lang, tv=False):
    campaign = 'campaign/' + str(uuid4())
    seen = []

    def handler(request):
        seen.append(dict(request.url.params))
        return httpx.Response(200, json={'campaign_ref': campaign, 'participants': [], 'total': 0,
                                         'session': {'id': 'session/' + session, 'state': 'running', 'name': 'Démo'}})
    hub = Hub(SimpleNamespace(hub_origin='https://hub.example', development=True), transport=httpx.MockTransport(handler))

    async def token(rid):
        return 'jeton'

    async def membership(subject, ref, rid):
        return SimpleNamespace(active=True, role='gm')
    hub.service_token, hub.membership = token, membership
    actor = {'exp': time() + 60, 'scope': ['table:read', 'table:state'], 'sub': 'user/alice', 'campaigns': {campaign: 'gm'},
             'token_use': 'tv' if tv else 'user', '_tv_session': session}
    asyncio.run(hub.authorize(actor, session, 'rid', permission='read' if tv else 'state', lang=lang))
    return seen


@pytest.mark.parametrize('tv', [False, True], ids=['joueur-ou-mj', 'tele'])
@pytest.mark.parametrize('lang', ['fr', 'en'])
def test_authorize_demande_le_contexte_dans_la_langue_de_l_ecran(tv, lang):
    seen = call(None, str(uuid4()), lang=lang, tv=tv)
    assert [p.get('lang') for p in seen] == [lang]


def test_authorize_sans_langue_ne_passe_pas_de_parametre_lang():
    assert 'lang' not in call(None, str(uuid4()), lang=None)[0]
