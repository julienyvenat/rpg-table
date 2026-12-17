"""CDC Messages d'erreur guidés, lot 0 : le catalogue (cas, registre, texte FR / EN, actions de l'hôte).

Critères 1 et 2 du §14 pour le catalogue : chaque cas courant a son message dans le bon registre (ME-1, ME-2),
sans code ni jargon (ME-3), en français et en anglais ; les boutons de l'hôte sont ceux de ME-5.
Le rendu par rôle est vérifié dans test_guided_messages_browser.py.
"""
import json
from pathlib import Path
import re

ROOT = Path(__file__).resolve().parents[1]
SOURCE = ROOT / 'frontend' / 'src'
CATALOGUE = json.loads((SOURCE / 'guided' / 'catalogue.json').read_text(encoding='utf-8'))
CASES, ACTIONS = CATALOGUE['cases'], CATALOGUE['actions']
# ME-3 : rien qui ressemble à un code, une trace ou du jargon technique.
JARGON = re.compile(r'\d|_|\b(erreur|error|code|http|api|exception|timeout|serveur|server|websocket|socket|null|undefined|'
                    r'trace|stack|json|token|requête|request|provider|fournisseur|bug|crash)\b', re.I)
# Codes que l'interface recevait déjà (REST, WebSocket, actions du MJ IA) : chacun garde un message.
KNOWN_CODES = {'unauthorized', 'forbidden', 'conflict', 'insufficient_data', 'voice_disabled', 'presence_authorization_required',
               'connection_required', 'service_unavailable', 'rate_limited', 'reconciliation_required', 'movement_exceeded', 'move_blocked',
               'altitude_out_of_reach',
               'request_failed', 'ai_gm_suspended', 'human_gm_control', 'human_gm_required', 'ambiance_locked',
               # refus des commandes de la console de l'hôte
               'undo_superseded', 'undo_unavailable', 'relief_not_pending', 'relief_order_empty', 'human_gm_session',
               'claude_operator_not_gm', 'claude_not_designated', 'claude_assistant_is_principal'}


def texts():
    for case, item in CASES.items():
        for field in ('text', 'host_text'):
            if field in item:
                for lang in ('fr', 'en'):
                    yield f'{case}.{field}.{lang}', item[field][lang]
    for action, label in ACTIONS.items():
        for lang in ('fr', 'en'):
            yield f'action.{action}.{lang}', label[lang]


def plain(value):
    return value.replace('’', "'")


def test_every_case_has_a_register_and_french_and_english_text():
    assert len(CASES) >= 20
    for case, item in CASES.items():
        assert item['register'] in ('universe', 'clear'), case
        assert set(item) <= {'register', 'codes', 'actions', 'text', 'host_text'}, case
        for field in ('text', 'host_text'):
            if field in item:
                assert set(item[field]) == {'fr', 'en'}, (case, field)
                assert item[field]['fr'].strip() and item[field]['en'].strip() and item[field]['fr'] != item[field]['en'], (case, field)
                assert len(item[field]['fr']) <= 160 and len(item[field]['en']) <= 160, (case, field)  # court (ME-1, ME-2)
        assert set(item.get('actions', [])) <= set(ACTIONS), case
    for action, label in ACTIONS.items():
        assert set(label) == {'fr', 'en'} and label['fr'].strip() and label['en'].strip(), action


def test_no_code_trace_or_jargon_in_any_text():
    found = [(where, value) for where, value in texts() if JARGON.search(value)]
    assert not found, found


def test_host_actions_are_the_four_of_me_5():
    assert set(ACTIONS) == {'retry', 'relief', 'human_gm', 'without_image'}
    assert [ACTIONS[a]['fr'] for a in ('retry', 'relief', 'human_gm', 'without_image')] == [
        'Réessayer', 'Passer à la relève', 'Reprendre en MJ humain', 'Continuer sans l’image']


def test_passing_trouble_speaks_inside_the_universe_and_real_problems_speak_clearly():
    # ME-1 : lenteur, nouvel essai, relève ; ME-2 : un vrai problème dit ce qui se passe et quoi faire.
    for case in ('gm_waiting', 'gm_retrying', 'gm_relief', 'table_busy', 'link_flicker', 'image_pending', 'turn_paused'):
        assert CASES[case]['register'] == 'universe', case
    for case in ('gm_silent', 'connection_lost', 'signed_out', 'table_changed', 'host_away', 'report_sent', 'action_unavailable'):
        assert CASES[case]['register'] == 'clear', case
    # Parcours 2 : MJ IA muet, l'hôte voit Réessayer, Passer à la relève, Reprendre en MJ humain ; le joueur, un message seul.
    assert CASES['gm_silent']['actions'] == ['retry', 'relief', 'human_gm']
    assert CASES['gm_silent']['host_text']['fr'] != CASES['gm_silent']['text']['fr']
    assert 'without_image' in CASES['image_pending']['actions']


def test_cdc_examples_are_in_the_catalogue():
    assert plain(CASES['gm_waiting']['text']['fr']) == 'Le narrateur reprend son souffle…'
    assert plain(CASES['connection_lost']['text']['fr']) == "Ta connexion est coupée. On te reconnecte… Si ça dure, recharge la page."
    assert plain(CASES['report_sent']['text']['fr']) == "Merci, c'est transmis."


def test_every_known_code_maps_to_exactly_one_case():
    codes = [code for item in CASES.values() for code in item['codes']]
    assert len(codes) == len(set(codes))
    assert KNOWN_CODES <= set(codes), KNOWN_CODES - set(codes)
    # Les codes posés par l'interface elle-même sont tous au catalogue (les autres retombent sur action_unavailable).
    raised = set()
    for path in SOURCE.rglob('*.ts*'):
        raised |= set(re.findall(r"setError\('([a-z_]+)'\)", path.read_text(encoding='utf-8')))
    assert raised - {'invalid_message'} <= set(codes), raised - set(codes)


def test_screens_no_longer_keep_their_own_code_to_text_map():
    """ME-3 : un seul chemin d'un code vers un texte, le catalogue ; plus de table `messages` ni `consoleMessages`."""
    for path in SOURCE.rglob('*.ts*'):
        source = path.read_text(encoding='utf-8')
        assert not re.search(r'[mM]essages(:Record<string,string>|\[)', source), path
