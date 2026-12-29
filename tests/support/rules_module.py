"""Réponses de rpg-rules pour le module 5e (`GET /api/v1/editions/{e}/module/{facet}`), recopiées du module 1.1.0.

Un double de rpg-rules sert ces réponses avec `module_response` ; `other_module` en fabrique une variante (ex. trois
actions par tour) pour vérifier que la table ne suppose rien de la 5e (CDC Systèmes de règles multiples, SR-3)."""
from copy import deepcopy
import json
from pathlib import Path

import httpx

FACETS = json.loads((Path(__file__).with_name('rules_module_5e.json')).read_text(encoding='utf-8'))
# Starfinder 2e (CDC Systèmes de règles multiples, lot 4) : réponses de rpg-rules pour le module sf2e-player-core 1.0.0 ;
# les facettes absentes du module (zones, grille, progression, création) répondent 404.
SF2E = json.loads((Path(__file__).with_name('rules_module_sf2e.json')).read_text(encoding='utf-8'))


def module_response(request, facets=None):
    """La réponse du module pour une requête GET …/module/{facet}, sinon None."""
    if request.method != 'GET' or '/module/' not in request.url.path:
        return None
    facet, lang = request.url.path.rsplit('/', 1)[-1], request.url.params.get('lang', 'en')
    data = (facets or FACETS).get(f'{facet}/{lang}')
    if data is None:
        return httpx.Response(404, json={'error': {'code': 'not_found'}})
    return httpx.Response(200, json={'data': data, 'lang': lang, 'license': 'CC-BY-4.0', 'attribution': 'SRD 5.2.1'})


def other_module(per_turn, rests=None):
    """Le module 5e avec une autre économie d'action et d'autres repos, dans les deux langues."""
    facets = deepcopy(FACETS)
    for lang in ('en', 'fr'):
        economy = facets[f'action_economy/{lang}']['data']
        economy['per_turn'] = deepcopy(per_turn)
        if rests is not None:
            economy['rests'] = deepcopy(rests)
    return facets


def serving_module(facets=None):
    """Un rpg-rules qui ne sert que le module ; tout autre appel échoue comme un service injoignable."""
    def handler(request):
        response = module_response(request, facets)
        if response is None:
            raise httpx.ConnectError('down')
        return response
    return handler


def table_view(lang='fr', facets=None):
    """What the table serves at GET …/rules/module for the 5e module, or another one (browser harnesses)."""
    from rpg_table.rules import MODULE_FACETS, module_view
    facets = facets or FACETS
    return {'available': True, **module_view(facets[f'resolution/{lang}']['module'],
                                              {f: facets[f'{f}/{lang}']['data'] for f in MODULE_FACETS if f'{f}/{lang}' in facets})}
