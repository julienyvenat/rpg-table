from __future__ import annotations

import json
import os
from typing import Annotated, Any, Literal
from uuid import UUID

import httpx
from mcp.server.mcpserver import Context, MCPServer
from mcp.types import CallToolResult, TextContent
from pydantic import Field

from rpg_kit.secrets import PrivateFileError, read_token_file

from rpg_table.auth import bounded_json
from rpg_table.config import trusted_url
from rpg_table.errors import TableError, envelope, request_id
from rpg_table.state import AMBIANCES


def zone_ref(value):
    """zone/<uuid> or <uuid>; anything else becomes a path the REST route rejects (422)."""
    try:
        return str(UUID(value.removeprefix('zone/')))
    except ValueError:
        return 'invalid'


def zone_body(placement_id, template, user, spell, slot_level, range_feet, label, hidden, effect, lang):
    body = {'placement_id': str(placement_id), 'template': template, 'hidden': hidden, 'lang': lang}
    for key, value in (('user', user), ('spell', spell), ('slot_level', slot_level), ('range_feet', range_feet),
                       ('label', label), ('effect', effect)):
        if value is not None:
            body[key] = value
    return body


def result(payload, failed=False):
    return CallToolResult(content=[TextContent(type='text', text=json.dumps(payload, ensure_ascii=False))],
        structured_content=payload, is_error=failed)


def roll_ref(value):
    """hidden-roll/<uuid> or <uuid>; anything else becomes a path the REST route rejects (422)."""
    try:
        return str(UUID(value.removeprefix('hidden-roll/')))
    except ValueError:
        return 'invalid'


# Membre dont le Claude mène la partie, vérifié par la passerelle (YVE-71).
Operator = Annotated[str, Field(min_length=1, max_length=200, strict=True)]

STRICT_TOOLS = ('roll', 'get_table_state', 'move_token', 'start_combat', 'next_turn', 'end_combat',
    'set_mode', 'get_party', 'reveal_element', 'identify_token', 'spend_action', 'set_token_altitude')


async def normalize_errors(ctx, call_next):
    if ctx.method == 'tools/call' and (ctx.params or {}).get('name') in STRICT_TOOLS:
        arguments = (ctx.params or {}).get('arguments', {})
        allowed = {'session_id', 'operation_id', 'expression', 'visibility', 'reason', 'lang'}
        if (ctx.params or {}).get('name') == 'move_token':
            allowed = {'session_id', 'token_id', 'x', 'y', 'operation_id', 'expected_version', 'override_speed', 'altitude_m'}
        if (ctx.params or {}).get('name') in ('start_combat', 'next_turn', 'end_combat'):
            allowed = {'session_id', 'operation_id', 'expected_version'}
            if (ctx.params or {}).get('name') == 'start_combat':
                allowed.add('token_ids')
        if (ctx.params or {}).get('name') == 'get_table_state':
            allowed = {'session_id', 'lang'}
        if (ctx.params or {}).get('name') == 'set_mode':
            allowed = {'session_id', 'operation_id', 'expected_version', 'mode'}
        if (ctx.params or {}).get('name') == 'get_party':
            allowed = {'session_id'}
        if (ctx.params or {}).get('name') == 'reveal_element':
            allowed = {'session_id', 'element_id', 'operation_id', 'expected_version', 'visibility'}
        if (ctx.params or {}).get('name') == 'identify_token':
            allowed = {'session_id', 'token_id', 'operation_id', 'expected_version', 'identified'}
        if (ctx.params or {}).get('name') == 'set_token_altitude':
            allowed = {'session_id', 'token_id', 'operation_id', 'expected_version', 'altitude_m'}
        if (ctx.params or {}).get('name') == 'spend_action':
            allowed = {'session_id', 'token_id', 'operation_id', 'expected_version', 'resource', 'used'}
        if not isinstance(arguments, dict) or set(arguments) - allowed:
            return result(envelope(TableError(422), request_id()), True)
    value = await call_next(ctx)
    parsed = CallToolResult.model_validate(value) if ctx.method == 'tools/call' and isinstance(value, dict) else value
    if ctx.method == 'tools/call' and isinstance(parsed, CallToolResult) and parsed.is_error and parsed.structured_content is None:
        code = 422 if (ctx.params or {}).get('name') in STRICT_TOOLS + ('service_info',) else 404
        return result(envelope(TableError(code), request_id()), True)
    return value


def create_mcp(app_getter=None, *, transport='http') -> MCPServer:
    if transport not in ('http', 'stdio'):
        raise ValueError('Invalid transport')
    holder = {}

    def get_app():
        if app_getter:
            return app_getter()
        if 'app' not in holder:
            from rpg_table.api.app import create_app
            holder['app'] = create_app()
        return holder['app']

    server = MCPServer('rpg-table', instructions='État, mode affiché (narration/exploration/combat), déplacements, dés et combat autoritaires de la table. Utiliser un operation_id stable pour chaque commande ; relire l’état après conflit, ne jamais relancer pour choisir un résultat.',
        middleware=[normalize_errors])

    @server.tool(description='Vérifier que le service rpg-table répond et connaître sa version (public, aucun effet).')
    def service_info() -> dict:
        return {'service': 'rpg-table', 'version': '0.1.0'}

    @server.tool(description=('Tirer et persister un dé autoritaire pour une action. session_id est le UUID hub/table ; '
        'expression additive NdM+K, adv/dis sur1d20, reason explique le jet. operation_id UUID stable obligatoire : '
        'un retry rend le même reçu sans nouveau tirage. visibility public ou gm (MJ courant + table:write). '
        'table:state pour un jet public, table:write pour un jet secret ; renvoie roll_id, dés bruts/retenus, total, natural/crit, séquence et état du journal hub. '
        'Vrais dés : entered = faces lues par le joueur dans l’ordre de l’expression (deux d20 pour adv/dis) ; le modificateur reste ajouté par le serveur, source=manual.'))
    async def roll(session_id: UUID, operation_id: UUID,
                   expression: Annotated[str, Field(min_length=1, max_length=128, strict=True)], ctx: Context,
                   visibility: Literal['public', 'gm'] = 'public',
                   reason: Annotated[str, Field(max_length=200, strict=True)] = '', lang: Literal['en', 'fr'] = 'en',
                   entered: list[Annotated[int, Field(strict=True, ge=1, le=1000)]] | None = None) -> CallToolResult:
        body = {'operation_id': str(operation_id), 'expression': expression, 'visibility': visibility, 'reason': reason, 'lang': lang}
        if entered is not None:
            body['entered'] = entered
        return await call(ctx, 'POST', f'/api/v1/sessions/{session_id}/rolls', body=body)

    @server.tool(description=('Jet caché (CDC Jets cachés). kind=secret : jet secret du MJ, tiré par la table ; les joueurs '
        'voient seulement « Le MJ lance les dés… », le MJ et la console de l’hôte voient tout. kind=requested : demander '
        'un jet à un joueur (target = characters:character/<uuid> ou sujet) contre une difficulté cachée (difficulty) ; '
        'la table verra le dé et le total, jamais la difficulté ni l’issue. label = type de jet montré au joueur, reason '
        '= note MJ jamais révélée, rule_ref = règle citée (MJ IA). kind=group : jet de groupe (members = 2 à 12 '
        '{target, expression?}) contre une difficulté cachée commune ; chaque joueur lance, la table voit chaque dé et '
        'chaque total, jamais la difficulté ni les issues ; l’issue de groupe suit la règle de rpg-rules, citée dans '
        'result.rule. difficulty facultative pour requested et group : sans elle, le MJ tranche avec les totaux. '
        'check (Jets en un clic) = jet de la fiche demandé (skill/perception, save/dexterity, ability/strength) : le '
        'bouton s’allume sur le téléphone du joueur et le bonus est lu sur sa fiche (expression = repli). secret=true '
        '(requested, group) : le joueur touche, seul le MJ voit le dé et le total jusqu’à la révélation. entered '
        '(kind=secret, MJ humain seulement ; refusé au MJ IA) : faces du vrai dé lancé par le MJ. MJ courant + table:write ; operation_id stable.'))
    async def hidden_roll(session_id: UUID, operation_id: UUID, kind: Literal['secret', 'requested', 'group'], ctx: Context,
                          expression: Annotated[str, Field(min_length=1, max_length=128, strict=True)] = '1d20',
                          difficulty: Annotated[int, Field(ge=0, le=1000, strict=True)] | None = None,
                          label: Annotated[str, Field(max_length=120, strict=True)] = '',
                          reason: Annotated[str, Field(max_length=200, strict=True)] = '',
                          rule_ref: Annotated[str, Field(min_length=1, max_length=200, strict=True)] | None = None,
                          target: Annotated[str, Field(min_length=1, max_length=200, strict=True)] | None = None,
                          members: Annotated[list[dict], Field(min_length=2, max_length=12)] | None = None,
                          check: Annotated[str, Field(pattern=r'^(skill|save|ability)/[a-z_]{1,40}$')] | None = None,
                          secret: bool = False,
                          entered: Annotated[list[int], Field(min_length=1, max_length=100)] | None = None,
                          lang: Literal['en', 'fr'] = 'en') -> CallToolResult:
        body: dict[str, Any] = {'operation_id': str(operation_id), 'kind': kind, 'expression': expression, 'label': label,
            'reason': reason, 'lang': lang}
        if secret:
            body['secret'] = True
        for key, value in (('difficulty', difficulty), ('rule_ref', rule_ref), ('target', target), ('members', members),
                           ('check', check), ('entered', entered)):
            if value is not None:
                body[key] = value
        return await call(ctx, 'POST', f'/api/v1/sessions/{session_id}/hidden-rolls', body=body)

    @server.tool(description=('Lister les jets cachés de la session. Le MJ voit tout (dé, bonus, total, difficulté, issue, '
        'raison, statut requested/rolled/resolved/revealed/cancelled ; un jet de groupe et ses membres via group_id) ; '
        'un joueur ne voit que ce que la table peut voir. Par défaut les 50 plus anciens ; recent=true rend tous les jets '
        'ouverts et les 200 derniers clos (sans status). '
        'table:read ; sans écriture.'))
    async def list_hidden_rolls(session_id: UUID, ctx: Context,
                                status: Literal['requested', 'rolled', 'resolved', 'revealed', 'cancelled'] | None = None,
                                recent: bool = False) -> CallToolResult:
        params = {'status': status} if status else {}
        if recent:  # with a status, the REST route refuses it (422)
            params |= {'recent': 'true', 'limit': 200}
        return await call(ctx, 'GET', f'/api/v1/sessions/{session_id}/hidden-rolls', params=params)

    @server.tool(description=('Joueur : lancer le jet demandé par le MJ (hidden_roll_id). Le serveur tire le dé, ou prend '
        'les faces du vrai dé (entered ; deux d20 avec mode advantage/disadvantage) ; la réponse donne le dé et le total, '
        'jamais la difficulté ni l’issue (rien du tout pour une demande secrète). MJ humain : entered sur une demande '
        'secrète = son propre vrai dé. table:state, joueur visé seulement ; operation_id stable.'))
    async def roll_hidden_request(session_id: UUID, hidden_roll_id: Annotated[str, Field(min_length=1, max_length=64)],
                                  operation_id: UUID, ctx: Context,
                                  mode: Literal['normal', 'advantage', 'disadvantage'] = 'normal',
                                  entered: Annotated[list[int], Field(min_length=1, max_length=100)] | None = None) -> CallToolResult:
        body = {'operation_id': str(operation_id), 'mode': mode} | ({'entered': entered} if entered is not None else {})
        return await call(ctx, 'POST', f'/api/v1/sessions/{session_id}/hidden-rolls/{roll_ref(hidden_roll_id)}/roll',
            body=body)

    @server.tool(description=('Gérer un jet caché (MJ courant + table:write ; operation_id stable). action=resolve : l’issue '
        'a été narrée, le rappel « en attente de la décision du MJ » disparaît chez le joueur. action=reveal : révéler à toute '
        'la table résultat, difficulté et issue. Sur un jet de groupe : resolve clôt aussi les demandes des membres (le MJ '
        'peut avancer sans un joueur absent, l’issue est calculée sur ceux qui ont lancé), reveal révèle le groupe et les '
        'jets de ses membres, cancel fait refaire tout le groupe. action=cancel : annuler un jet erroné ; il est refait aussitôt (jet secret '
        'retiré par la table, ou nouvelle demande au joueur), en gardant ses réglages sauf expression/difficulty/label '
        'corrigés ; le jet annulé reste dans le journal MJ.'))
    async def manage_hidden_roll(session_id: UUID, hidden_roll_id: Annotated[str, Field(min_length=1, max_length=64)],
                                 operation_id: UUID, action: Literal['resolve', 'reveal', 'cancel'], ctx: Context,
                                 reason: Annotated[str, Field(max_length=200, strict=True)] = '',
                                 expression: Annotated[str, Field(min_length=1, max_length=128, strict=True)] | None = None,
                                 difficulty: Annotated[int, Field(ge=0, le=1000, strict=True)] | None = None,
                                 label: Annotated[str, Field(max_length=120, strict=True)] | None = None) -> CallToolResult:
        body = {'operation_id': str(operation_id)}
        if action == 'cancel':
            body['reason'] = reason
            for key, value in (('expression', expression), ('difficulty', difficulty), ('label', label)):
                if value is not None:
                    body[key] = value
        return await call(ctx, 'POST', f'/api/v1/sessions/{session_id}/hidden-rolls/{roll_ref(hidden_roll_id)}/{action}', body=body)

    @server.tool(description='Lire l’état de table visible et ses références hub/campagne/univers/édition vérifiées. table:read, membre courant ; sans écriture. Utiliser pour lier une session gm-agents à sa véritable table.')
    async def get_table_state(session_id: UUID, ctx: Context, lang: Literal['en', 'fr'] = 'en') -> CallToolResult:
        return await call(ctx, 'GET', f'/api/v1/sessions/{session_id}/state', params={'lang': lang})

    @server.tool(description='Déplacer un jeton par intention serveur : case x/y, expected_version et operation_id stable. table:state et PJ révélé actuellement assigné, ou table:write et MJ. Le serveur valide empreinte et version ; le client ne donne jamais de propriétaire. Murs, fenêtres et portes fermées bloquent : 409 move_blocked (voir find_path) ; override_speed=true (placement libre du MJ) passe outre. altitude_m (mètres, facultatif) : monter ou descendre en volant si la créature vole, sinon en escaladant, dans la limite de sa vitesse selon rpg-rules (409 movement_exceeded).')
    async def move_token(session_id: UUID, token_id: UUID, operation_id: UUID,
                         expected_version: Annotated[int, Field(ge=1, strict=True)],
                         x: Annotated[int, Field(ge=0, strict=True)], y: Annotated[int, Field(ge=0, strict=True)],
                         ctx: Context, override_speed: Annotated[bool, Field(strict=True)] = False,
                         altitude_m: Annotated[float | None, Field(ge=-10000, le=10000, strict=True)] = None) -> CallToolResult:
        body = {'operation_id': str(operation_id), 'expected_version': expected_version, 'x': x, 'y': y,
                'override_speed': override_speed}
        if altitude_m is not None:
            body['altitude_m'] = altitude_m
        return await call(ctx, 'POST', f'/api/v1/sessions/{session_id}/tokens/{token_id}/move', body=body)

    @server.tool(description=('Corriger l’altitude d’un jeton (HA-4), en mètres au-dessus du sol (0 = au sol), sans règle de '
        'déplacement : un ennemi ailé qui s’envole, une erreur à rattraper. Les joueurs et la TV voient la pastille « 9 m » et '
        'l’ombre au sol des seuls jetons qu’ils voient. Pour une chute, résoudre plutôt l’action fall (resolve_rules) : '
        'dégâts du moteur. MJ courant + table:write ; operation_id stable.'))
    async def set_token_altitude(session_id: UUID, token_id: UUID, operation_id: UUID,
                                 expected_version: Annotated[int, Field(ge=1, strict=True)],
                                 altitude_m: Annotated[float, Field(ge=-10000, le=10000, strict=True)], ctx: Context) -> CallToolResult:
        return await call(ctx, 'PATCH', f'/api/v1/sessions/{session_id}/tokens/{token_id}', body={
            'operation_id': str(operation_id), 'expected_version': expected_version, 'altitude_m': altitude_m})

    @server.tool(description=('Trajet proposé (lot 6) : le plus court chemin du jeton jusqu’à la case x/y en contournant murs, '
        'fenêtres et portes fermées ; path = cases successives, cells = longueur (une diagonale compte une case). '
        '409 move_blocked : aucun passage. Mêmes droits que move_token ; lecture seule.'))
    async def find_path(session_id: UUID, token_id: UUID, x: Annotated[int, Field(ge=0, strict=True)],
                        y: Annotated[int, Field(ge=0, strict=True)], ctx: Context) -> CallToolResult:
        return await call(ctx, 'GET', f'/api/v1/sessions/{session_id}/tokens/{token_id}/path', params={'x': x, 'y': y})

    @server.tool(description='Démarrer le combat et tirer les initiatives autoritaires depuis les paramètres characters/codex/rules épinglés. MJ courant + table:write. Donnée absente refusée avant tout jet ; opération/version obligatoires pour éviter les relances.')
    async def start_combat(session_id: UUID, operation_id: UUID,
                           expected_version: Annotated[int, Field(ge=1, strict=True)],
                           token_ids: Annotated[list[str], Field(min_length=1, max_length=200)], ctx: Context) -> CallToolResult:
        return await call(ctx, 'POST', f'/api/v1/sessions/{session_id}/combat/start', body={
            'operation_id': str(operation_id), 'expected_version': expected_version, 'token_ids': token_ids})

    @server.tool(description='Avancer le jeton actif, incrémenter le round au rebouclage et remettre le budget de déplacement à zéro. MJ courant + table:write ; opération/version obligatoires et retry sans second tour.')
    async def next_turn(session_id: UUID, operation_id: UUID,
                        expected_version: Annotated[int, Field(ge=1, strict=True)], ctx: Context) -> CallToolResult:
        return await call(ctx, 'POST', f'/api/v1/sessions/{session_id}/combat/next', body={
            'operation_id': str(operation_id), 'expected_version': expected_version})

    @server.tool(description='Terminer explicitement le combat sans déplacer ni supprimer les jetons. MJ courant + table:write ; opération/version obligatoires.')
    async def end_combat(session_id: UUID, operation_id: UUID,
                         expected_version: Annotated[int, Field(ge=1, strict=True)], ctx: Context) -> CallToolResult:
        return await call(ctx, 'POST', f'/api/v1/sessions/{session_id}/combat/end', body={
            'operation_id': str(operation_id), 'expected_version': expected_version})

    @server.tool(description=('Identifier une créature (identified=true) : les joueurs et la TV voient enfin son nom et son portrait '
        'au lieu d\'une silhouette sans nom ; false la remasque. À utiliser quand un joueur réussit son jet d\'identification '
        '(nature, arcanes…) ou quand le groupe la connaît déjà (CB-DA-4). MJ courant + table:write ; operation_id stable.'))
    async def identify_token(session_id: UUID, token_id: UUID, operation_id: UUID,
                             expected_version: Annotated[int, Field(ge=1, strict=True)], ctx: Context,
                             identified: Annotated[bool, Field(strict=True)] = True) -> CallToolResult:
        return await call(ctx, 'PATCH', f'/api/v1/sessions/{session_id}/tokens/{token_id}', body={
            'operation_id': str(operation_id), 'expected_version': expected_version, 'identified': identified})

    @server.tool(description=('Marquer utilisée (used=true) ou rendre (false) une pastille d\'action d\'un combattant (CB-DA-5) : '
        'resource est l\'identifiant d\'une pastille du module de règles de la campagne (per_turn, ex. action, bonus, reaction '
        'en 5e). Pendant son tour, ou à tout moment si la pastille le permet ; rendue au début de son tour suivant. '
        'MJ courant + table:write, ou joueur pour son propre personnage ; opération/version obligatoires.'))
    async def spend_action(session_id: UUID, token_id: UUID, operation_id: UUID,
                           expected_version: Annotated[int, Field(ge=1, strict=True)],
                           resource: Annotated[str, Field(pattern=r'^[a-z][a-z0-9_]{0,39}$')], ctx: Context,
                           used: Annotated[bool, Field(strict=True)] = True) -> CallToolResult:
        return await call(ctx, 'POST', f'/api/v1/sessions/{session_id}/combat/spend', body={
            'operation_id': str(operation_id), 'expected_version': expected_version, 'token_id': str(token_id),
            'resource': resource, 'used': used})

    @server.tool(description=('Changer le mode affiché par toute la table : narration (récit, image de scène), exploration '
        '(carte avec brouillard, actions rapides) ou combat (battlemap, initiative). Seul le MJ courant (table:write) décide ; '
        'TV et écrans joueurs basculent immédiatement. expected_version vient de get_table_state ; operation_id stable.'))
    async def set_mode(session_id: UUID, operation_id: UUID,
                       expected_version: Annotated[int, Field(ge=1, strict=True)],
                       mode: Literal['narration', 'exploration', 'combat'], ctx: Context) -> CallToolResult:
        return await call(ctx, 'POST', f'/api/v1/sessions/{session_id}/mode', body={
            'operation_id': str(operation_id), 'expected_version': expected_version, 'mode': mode})

    @server.tool(description=('Lire le groupe : PV, CA, états de chaque personnage ; le MJ reçoit aussi le détail des fiches '
        'et les statistiques des PNJ, y compris cachés. table:read, membre courant ; sans écriture.'))
    async def get_party(session_id: UUID, ctx: Context) -> CallToolResult:
        return await call(ctx, 'GET', f'/api/v1/sessions/{session_id}/party')

    @server.tool(description=('Vision par personnage (CDC Murs, portes, vision, MV-29) : pour chaque PJ de la carte, sa lumière '
        '(bright, dim, darkness), les créatures qu’il voit (seen) ou ne perçoit qu’en silhouette (spotted : ne pas les nommer '
        'ni les décrire), les portes qu’il connaît. Raconter aux joueurs seulement ce que leurs personnages perçoivent. '
        'walls=false : carte sans murs, tout est visible. MJ courant ; lecture seule.'))
    async def get_party_vision(session_id: UUID, ctx: Context) -> CallToolResult:
        return await call(ctx, 'GET', f'/api/v1/sessions/{session_id}/vision/party')

    @server.tool(description=('Pointer sur la carte en racontant (CDC Dessin et pointeur, DP-10) : le même signal animé que '
        'le pointeur des joueurs apparaît chez tous, TV comprise, 2,4 s. Soit x/y en cases (fractions comprises, coin haut '
        'gauche en 0,0), soit wall_id : le milieu de ce mur ou de cette porte (une porte secrète pas encore trouvée : 404). '
        'Rien n\'est gardé. MJ courant + table:state.'))
    async def point_on_map(session_id: UUID, ctx: Context,
                           x: Annotated[float | None, Field(ge=0, le=1000)] = None,
                           y: Annotated[float | None, Field(ge=0, le=1000)] = None,
                           wall_id: Annotated[str | None, Field(pattern=r'^[a-z0-9][a-z0-9-]{0,39}$')] = None) -> CallToolResult:
        body = {key: value for key, value in (('x', x), ('y', y), ('wall_id', wall_id)) if value is not None}
        return await call(ctx, 'POST', f'/api/v1/sessions/{session_id}/pointer', body=body)

    @server.tool(description=('Plan des joueurs (CDC Dessin et pointeur, DP-11) : les dessins épinglés du groupe, dans '
        'l\'ordre où ils ont été épinglés : forme (freehand, line, arrow du premier au dernier point, circle centre puis '
        'bord), points et cases (cells) sur la carte, rayon d\'un cercle en cases, auteur (role player ou gm, '
        'character_ref et nom du pion de son personnage). Jamais un dessin éphémère ni un dessin privé du MJ. '
        'MJ courant ; lecture seule.'))
    async def get_pinned_drawings(session_id: UUID, ctx: Context) -> CallToolResult:
        return await call(ctx, 'GET', f'/api/v1/sessions/{session_id}/drawings/plan')

    @server.tool(description=('Étals de marchand de la session (CDC Butin, lot 4). Le MJ voit tout : stock caché, difficulté du '
        'marchandage (haggle_dc), offres de rachat, réponses ; à ne jamais dire aux joueurs. Lecture seule.'))
    async def list_market_stalls(session_id: UUID, ctx: Context) -> CallToolResult:
        return await call(ctx, 'GET', f'/api/v1/sessions/{session_id}/market-stalls')

    @server.tool(description=('MJ : ouvrir l’étal d’un marchand sur les écrans des joueurs, en narration. element_id = marchand '
        'préparé du codex (prepared/<slug>, type merchant), ou merchant improvisé {name, kind (blacksmith, general_store, '
        'stable, alchemist, magic_shop), settlement (village, town, city), stock [{ref: rules:equipment/<slug> ou name, '
        'price {gp: n}, quantity, hidden}], haggle_dc, buys}. Sans stock, le moteur de règles le génère (seed). Prix du '
        'moteur de règles ; operation_id stable.'))
    async def open_market_stall(session_id: UUID, operation_id: UUID, ctx: Context,
                                element_id: Annotated[str, Field(pattern=r'^prepared/[a-z0-9]+(?:-[a-z0-9]+)*$')] | None = None,
                                merchant: dict | None = None, seed: Annotated[int, Field(ge=0, strict=True)] | None = None,
                                lang: Literal['en', 'fr'] = 'fr') -> CallToolResult:
        body = {'operation_id': str(operation_id), 'lang': lang}
        body |= {key: value for key, value in (('element_id', element_id), ('merchant', merchant), ('seed', seed))
                 if value is not None}
        return await call(ctx, 'POST', f'/api/v1/sessions/{session_id}/market-stalls', body=body)

    @server.tool(description=('MJ : le marchand répond (BU-19). line_id (marchandise de l’étal) : autre prix price_cp, refus '
        '(refused), stock caché montré ou repris (hidden). item_id (objet que le groupe veut vendre) : prix de rachat '
        'price_cp ou refus. Prix en pièces de cuivre (pc).'))
    async def answer_market(session_id: UUID, stall_id: UUID, ctx: Context,
                            line_id: Annotated[str, Field(pattern=r'^line-[0-9a-f]{8}$')] | None = None,
                            item_id: Annotated[str, Field(pattern=r'^party-item/[0-9a-f-]{36}$')] | None = None,
                            price_cp: Annotated[int, Field(ge=0, strict=True)] | None = None,
                            refused: Annotated[bool, Field(strict=True)] | None = None,
                            hidden: Annotated[bool, Field(strict=True)] | None = None) -> CallToolResult:
        body = {key: value for key, value in (('line_id', line_id), ('item_id', item_id), ('price_cp', price_cp),
                                              ('refused', refused), ('hidden', hidden)) if value is not None}
        return await call(ctx, 'POST', f'/api/v1/sessions/{session_id}/market-stalls/{stall_id}/answers', body=body)

    @server.tool(description='MJ : fermer l’étal (fin de la scène de commerce).')
    async def close_market_stall(session_id: UUID, stall_id: UUID, ctx: Context) -> CallToolResult:
        return await call(ctx, 'POST', f'/api/v1/sessions/{session_id}/market-stalls/{stall_id}/close')

    @server.tool(description=('Murs, portes (état, secrète, difficulté dc, découverte), fenêtres, lumières et ambiance de la carte '
        'courante : données du MJ seul, jamais à dire aux joueurs. MJ courant ; lecture seule.'))
    async def get_map_walls(session_id: UUID, ctx: Context) -> CallToolResult:
        return await call(ctx, 'GET', f'/api/v1/sessions/{session_id}/walls')

    @server.tool(description=('Porte (lot 5) : door = open, closed ou locked ; discovered=true révèle une porte secrète trouvée '
        '(jet réussi, décision du MJ), ensuite porte normale. wall_id vient de get_map_walls. MJ courant + table:write ; '
        'operation_id stable, expected_version de get_table_state.'))
    async def update_door(session_id: UUID, operation_id: UUID, expected_version: Annotated[int, Field(ge=1, strict=True)],
                          wall_id: Annotated[str, Field(pattern=r'^[a-z0-9][a-z0-9-]{0,39}$')], ctx: Context,
                          door: Literal['open', 'closed', 'locked'] | None = None,
                          discovered: Annotated[bool, Field(strict=True)] | None = None) -> CallToolResult:
        body = {'operation_id': str(operation_id), 'expected_version': expected_version, 'wall_id': wall_id}
        body |= {key: value for key, value in (('door', door), ('discovered', discovered)) if value is not None}
        return await call(ctx, 'POST', f'/api/v1/sessions/{session_id}/doors', body=body)

    @server.tool(description=('Ouvrir ou fermer une porte au nom d’un personnage (joueur : son PJ, adjacent à la porte). Porte '
        'verrouillée : method=pick (crocheter, Dextérité) ou force (forcer, Force) ; rpg-rules résout le jet, la table tire le '
        'dé, la difficulté reste cachée ; réussite = porte ouverte. Erreurs : door_locked, door_not_adjacent. operation_id stable.'))
    async def use_door(session_id: UUID, operation_id: UUID, expected_version: Annotated[int, Field(ge=1, strict=True)],
                       wall_id: Annotated[str, Field(pattern=r'^[a-z0-9][a-z0-9-]{0,39}$')], token_id: UUID, ctx: Context,
                       method: Literal['pick', 'force'] | None = None) -> CallToolResult:
        body = {'operation_id': str(operation_id), 'expected_version': expected_version, 'wall_id': wall_id,
                'token_id': 'token/' + str(token_id)} | ({'method': method} if method else {})
        return await call(ctx, 'POST', f'/api/v1/sessions/{session_id}/doors/use', body=body)

    @server.tool(description=('Allumer (on=true) ou éteindre une lumière : light_id d’une lumière de la carte (MJ) ou token_id du '
        'jeton qui porte la lumière (MJ, ou joueur pour son PJ). operation_id stable, expected_version de get_table_state.'))
    async def toggle_light(session_id: UUID, operation_id: UUID, expected_version: Annotated[int, Field(ge=1, strict=True)],
                           on: Annotated[bool, Field(strict=True)], ctx: Context,
                           light_id: Annotated[str, Field(pattern=r'^[a-z0-9][a-z0-9-]{0,39}$')] | None = None,
                           token_id: UUID | None = None) -> CallToolResult:
        body = {'operation_id': str(operation_id), 'expected_version': expected_version, 'on': on}
        body |= {'light_id': light_id} if light_id else {}
        body |= {'token_id': 'token/' + str(token_id)} if token_id else {}
        return await call(ctx, 'POST', f'/api/v1/sessions/{session_id}/lights/toggle', body=body)

    @server.tool(description=('Ambiance de la carte courante (MV-17) : day, dusk, night, underground forcés ; clock suit l’horloge '
        'de jeu (jour 7-18 h, crépuscule 6-7 h et 18-20 h, nuit sinon) ; null éteint l’éclairage (tout est éclairé). '
        'MJ courant + table:write ; operation_id stable.'))
    async def set_ambiance(session_id: UUID, operation_id: UUID, expected_version: Annotated[int, Field(ge=1, strict=True)],
                           ambiance: Literal['clock', 'day', 'dusk', 'night', 'underground'] | None, ctx: Context) -> CallToolResult:
        return await call(ctx, 'POST', f'/api/v1/sessions/{session_id}/ambiance', body={
            'operation_id': str(operation_id), 'expected_version': expected_version, 'ambiance': ambiance})

    @server.tool(description=('Ambiance sonore de la partie (pupitre d’ambiance, PA-1, PA-2) : mode (narration, exploration, combat), '
        'ton (calme, tension, mystere, victoire, repos) ou taverne ; chaque écran joue la musique de la bibliothèque libre en '
        'fondu. Refus : ambiance verrouillée par le MJ (ambiance_locked) ; campagne à MJ humain, le MJ IA ne fait que '
        'suggérer (human_gm_present). MJ courant + table:write ; operation_id stable.'))
    async def set_music_ambiance(session_id: UUID, operation_id: UUID, expected_version: Annotated[int, Field(ge=1, strict=True)],
                                 ambiance: Literal[AMBIANCES], ctx: Context) -> CallToolResult:
        return await call(ctx, 'POST', f'/api/v1/sessions/{session_id}/ambiance/audio', body={
            'operation_id': str(operation_id), 'expected_version': expected_version, 'ambiance': ambiance})

    @server.tool(description=('Révéler (visibility public) ou recacher (gm) un élément caché de la scène : indice, objet, piège, '
        'porte, lieu. MJ courant + table:write ; element_id (UUID) vient de get_table_state, operation_id stable.'))
    async def reveal_element(session_id: UUID, element_id: UUID, operation_id: UUID,
                             expected_version: Annotated[int, Field(ge=1, strict=True)], ctx: Context,
                             visibility: Literal['public', 'gm'] = 'public') -> CallToolResult:
        return await call(ctx, 'PATCH', f'/api/v1/sessions/{session_id}/elements/{element_id}', body={
            'operation_id': str(operation_id), 'expected_version': expected_version, 'visibility': visibility})

    @server.tool(description=('Carte du monde (MO-12, MO-13) : noter qu\'un lieu du codex est entendu par le groupe (un PNJ en '
        'parle : nom et emplacement approximatif sur la carte) ou visité (le groupe le traverse : nom et position exacte), '
        'ou l\'oublier (none). location_id = location/<slug> du codex ; un lieu réservé au MJ est refusé. MJ courant + '
        'table:write ; idempotent (le même état ne change rien).'))
    async def set_place_knowledge(session_id: UUID,
                                  location_id: Annotated[str, Field(pattern=r'^location/[a-z0-9]+(?:[_-][a-z0-9]+)*$', max_length=120)],
                                  state: Literal['heard', 'visited', 'none'], ctx: Context) -> CallToolResult:
        return await call(ctx, 'PUT', f'/api/v1/sessions/{session_id}/world-map/places/{location_id.removeprefix("location/")}',
                          body={'state': state})

    @server.tool(description=('Envoyer un message privé du MJ à UN joueur (chuchotement, COM-2) : visible et lu à voix haute '
        'par lui seul (s\'il a un audio privé), jamais par les autres joueurs ni la TV. to = référence characters:character/<uuid> '
        'du personnage (get_party) ou sujet du joueur. MJ courant + table:write ; operation_id stable (un retry ne duplique rien).'))
    async def send_private_message(session_id: UUID, operation_id: UUID,
                                   to: Annotated[str, Field(min_length=1, max_length=200)],
                                   text: Annotated[str, Field(min_length=1, max_length=2000)], ctx: Context) -> CallToolResult:
        return await call(ctx, 'POST', f'/api/v1/sessions/{session_id}/chat', body={
            'operation_id': str(operation_id), 'text': text, 'to': to})

    @server.tool(description=('Lire les messages privés de la session (réponses des joueurs au MJ et chuchotements envoyés), '
        'du plus ancien au plus récent, après after_seq. MJ courant seulement ; sans écriture.'))
    async def list_private_messages(session_id: UUID, ctx: Context,
                                    after_seq: Annotated[int, Field(ge=0, strict=True)] = 0) -> CallToolResult:
        return await call(ctx, 'GET', f'/api/v1/sessions/{session_id}/private-messages', params={'after_seq': after_seq})

    @server.tool(description=('Moteur de règles (rpg-rules) : résoudre une action dans le contexte complet de la table '
        '(phase, round, horloge, positions, états, fiches et stat blocks lus par la table). action = action du contrat '
        'rpg-rules (cast_spell, recipe, saving_throw, attack_roll, damage, apply_condition, condition_event…). '
        'dice=server : la table lance elle-même les dés requis ; dice=manual : la réponse liste les jets requis, '
        'renvoyer la même action avec rolls=[{id, dice}] ou [{id, total}] (vrais dés). apply=true applique les effets '
        '(états, PV, compteurs, emplacements et objets consommés sur la fiche). outcome gm_referral = renvoi au MJ avec '
        'le texte de la règle : trancher puis decide_referral, le tour continue. MJ (table:write) ou joueur pour son '
        'personnage ; expected_version et operation_id stables (un retry ne relance aucun dé).'))
    async def resolve_rules(session_id: UUID, operation_id: UUID,
                            expected_version: Annotated[int, Field(ge=1, strict=True)], action: dict, ctx: Context,
                            rolls: Annotated[list[dict], Field(max_length=100)] | None = None,
                            dice: Literal['server', 'manual'] = 'server', apply: bool = True,
                            visibility: Literal['public', 'gm'] = 'public', lang: Literal['en', 'fr'] = 'en') -> CallToolResult:
        return await call(ctx, 'POST', f'/api/v1/sessions/{session_id}/resolve', body={
            'operation_id': str(operation_id), 'expected_version': expected_version, 'action': action,
            'rolls': rolls or [], 'dice': dice, 'apply': apply, 'visibility': visibility, 'lang': lang})

    @server.tool(description=('Lister les effets renvoyés au MJ pendant la partie (règle non traduite, contexte insuffisant, '
        'rpg-rules indisponible…), avec la raison et le texte de la règle ; status open/decided/dismissed. MJ courant seulement.'))
    async def list_referrals(session_id: UUID, ctx: Context,
                             status: Literal['open', 'decided', 'dismissed'] | None = None) -> CallToolResult:
        return await call(ctx, 'GET', f'/api/v1/sessions/{session_id}/referrals', params={'status': status} if status else None)

    @server.tool(description=('Trancher un renvoi au MJ : decision = ce que le MJ décide (texte), status decided ou dismissed. '
        'La table enregistre la décision ; appliquer ensuite les effets décidés avec resolve_rules (damage, apply_condition…). '
        'MJ courant + table:write ; operation_id stable.'))
    async def decide_referral(session_id: UUID, referral_id: UUID, operation_id: UUID,
                              decision: Annotated[str, Field(min_length=1, max_length=2000)], ctx: Context,
                              status: Literal['decided', 'dismissed'] = 'decided') -> CallToolResult:
        return await call(ctx, 'POST', f'/api/v1/sessions/{session_id}/referrals/{referral_id}/decision', body={
            'operation_id': str(operation_id), 'decision': decision, 'status': status})

    @server.tool(description=('Lister les demandes d’exception de portée des joueurs (« Demander au MJ ») : cible, distance, '
        'portée normale et longue, status pending/accepted/refused/used. MJ courant : toutes ; joueur : les siennes.'))
    async def list_range_requests(session_id: UUID, ctx: Context,
                                  status: Literal['pending', 'accepted', 'refused', 'used'] | None = None) -> CallToolResult:
        return await call(ctx, 'GET', f'/api/v1/sessions/{session_id}/range-requests', params={'status': status} if status else None)

    @server.tool(description=('Trancher une demande d’exception de portée selon les règles : accepted=true si une capacité ou '
        'la situation le justifie (le jet du joueur part alors normalement et l’exception est notée au journal), sinon '
        'accepted=false avec reason, l’explication montrée au joueur. MJ courant + table:write ; operation_id stable.'))
    async def decide_range_request(session_id: UUID, range_request_id: Annotated[str, Field(pattern=r'^(range-request/)?[0-9a-f-]{36}$')],
                                   operation_id: UUID, accepted: bool, ctx: Context,
                                   reason: Annotated[str, Field(min_length=1, max_length=500)] | None = None) -> CallToolResult:
        ident = range_request_id.removeprefix('range-request/')
        return await call(ctx, 'POST', f'/api/v1/sessions/{session_id}/range-requests/{ident}/decision', body={
            'operation_id': str(operation_id), 'accepted': accepted, **({'reason': reason} if reason else {})})

    @server.tool(description=('Avancer l’horloge de jeu (secondes) : seconds, ou duration {amount, unit} convertie par rpg-rules, '
        'ou activity {type, …} estimée par rpg-rules (voyage, fouille…). Les états expirés sont retirés et listés ; '
        'ask_rest=true propose un repos après une ellipse. rest short/long seul est un repos qui avance l’horloge de sa durée '
        '(rpg-rules) ; avec seconds=0, repos pris pendant le temps déjà écoulé. visible montre ou cache '
        'l’horloge aux joueurs. MJ courant + table:write ; expected_version et operation_id stables.'))
    async def advance_clock(session_id: UUID, operation_id: UUID,
                            expected_version: Annotated[int, Field(ge=1, strict=True)], ctx: Context,
                            seconds: Annotated[int, Field(ge=0, le=10 ** 9, strict=True)] | None = None,
                            duration: dict | None = None, activity: dict | None = None,
                            rest: Literal['short', 'long'] | None = None, visible: bool | None = None,
                            lang: Literal['en', 'fr'] = 'en') -> CallToolResult:
        body = {'operation_id': str(operation_id), 'expected_version': expected_version, 'lang': lang}
        for key, value in (('seconds', seconds), ('duration', duration), ('activity', activity), ('rest', rest), ('visible', visible)):
            if value is not None:
                body[key] = value
        return await call(ctx, 'POST', f'/api/v1/sessions/{session_id}/clock', body=body)

    @server.tool(description=('Cartes du monde, des régions et des lieux que l’appelant peut voir, avec leurs lieux placés '
        '(location_id, x, y en fractions de l’image, state) et leurs zones. MJ : tout, lieux secrets compris (state secret) ; '
        'ne nommez jamais un lieu secret aux joueurs. Lecture.'))
    async def get_world_maps(session_id: UUID, ctx: Context, lang: Literal['en', 'fr'] = 'en') -> CallToolResult:
        return await call(ctx, 'GET', f'/api/v1/sessions/{session_id}/world-map', params={'lang': lang})

    @server.tool(description=('Voyage de la campagne : carte (map_id), position du groupe {x, y}, trajet passé (trail), échelles '
        'des cartes (largeur en miles) et itinéraire (route : status proposed/validated/arrived, by player/gm/ai, points, '
        'distance_miles, estimate de rpg-rules, days, day). Lecture.'))
    async def get_travel(session_id: UUID, ctx: Context) -> CallToolResult:
        return await call(ctx, 'GET', f'/api/v1/sessions/{session_id}/travel')

    @server.tool(description=('Poser l’épingle du groupe sur une carte (x, y en fractions de l’image), au départ ou après un '
        'déplacement hors voyage ; le trajet passé repart de là. MJ courant + table:write ; operation_id stable.'))
    async def place_party(session_id: UUID, operation_id: UUID, map_id: Annotated[str, Field(pattern=r'^map/[a-z0-9]+(?:[_-][a-z0-9]+)*$')],
                          x: Annotated[float, Field(ge=0, le=1)], y: Annotated[float, Field(ge=0, le=1)], ctx: Context) -> CallToolResult:
        return await call(ctx, 'POST', f'/api/v1/sessions/{session_id}/travel', body={
            'action': 'place', 'operation_id': str(operation_id), 'map_id': map_id, 'x': x, 'y': y})

    @server.tool(description=('Tracer un itinéraire depuis la position du groupe : waypoints [{x, y}] et/ou to_place (location_id '
        'd’un lieu de la carte, voir get_world_maps). pace slow/normal/fast, terrain dominant (arctic, coastal, desert, forest, '
        'grassland, hill, mountain, swamp, underdark, urban, waterborne), road (bonne route), mounted (montures). La distance '
        'vient de l’échelle de la carte, sinon donnez distance_miles ; rpg-rules estime la durée. L’itinéraire est proposé : '
        'validez-le ensuite avec decide_route. Un seul voyage à la fois (travel_in_progress). operation_id stable.'))
    async def propose_route(session_id: UUID, operation_id: UUID,
                            map_id: Annotated[str, Field(pattern=r'^map/[a-z0-9]+(?:[_-][a-z0-9]+)*$')], ctx: Context,
                            waypoints: Annotated[list[dict], Field(max_length=30)] | None = None,
                            to_place: Annotated[str, Field(pattern=r'^location/[a-z0-9]+(?:[_-][a-z0-9]+)*$')] | None = None,
                            pace: Literal['slow', 'normal', 'fast'] = 'normal',
                            terrain: Annotated[str, Field(pattern=r'^[a-z]{1,30}$')] | None = None,
                            road: bool = False, mounted: bool = False,
                            distance_miles: Annotated[float, Field(gt=0, le=100000)] | None = None,
                            lang: Literal['en', 'fr'] = 'en') -> CallToolResult:
        body: dict[str, Any] = {'action': 'propose', 'operation_id': str(operation_id), 'map_id': map_id, 'waypoints': waypoints or [],
                'pace': pace, 'road': road, 'mounted': mounted, 'lang': lang}
        for key, value in (('to_place', to_place), ('terrain', terrain), ('distance_miles', distance_miles)):
            if value is not None:
                body[key] = value
        return await call(ctx, 'POST', f'/api/v1/sessions/{session_id}/travel', body=body)

    @server.tool(description=('Décider d’un itinéraire : decision validate (le voyage commence ; days seulement si rpg-rules ne '
        'l’a pas estimé, ex. bateau), refuse (avec reason, l’explication montrée aux joueurs) ou stop (arrêter un voyage en '
        'cours là où est le groupe, ex. rencontre). MJ courant + table:write ; operation_id stable.'))
    async def decide_route(session_id: UUID, operation_id: UUID, route_id: Annotated[str, Field(pattern=r'^route/[0-9a-f-]{36}$')],
                           decision: Literal['validate', 'refuse', 'stop'], ctx: Context,
                           days: Annotated[int, Field(ge=1, le=365, strict=True)] | None = None,
                           reason: Annotated[str, Field(min_length=1, max_length=500)] | None = None) -> CallToolResult:
        body: dict[str, Any] = {'action': decision, 'operation_id': str(operation_id), 'route_id': route_id}
        for key, value in (('days', days), ('reason', reason)):
            if value is not None:
                body[key] = value
        return await call(ctx, 'POST', f'/api/v1/sessions/{session_id}/travel', body=body)

    @server.tool(description=('Jour suivant d’un voyage validé : l’horloge de jeu avance d’une journée (la dernière : le reste '
        'du trajet), l’épingle du groupe avance d’autant ; status arrived à l’arrivée. MJ courant + table:write ; '
        'operation_id stable.'))
    async def advance_travel(session_id: UUID, operation_id: UUID, route_id: Annotated[str, Field(pattern=r'^route/[0-9a-f-]{36}$')],
                             ctx: Context, lang: Literal['en', 'fr'] = 'en') -> CallToolResult:
        return await call(ctx, 'POST', f'/api/v1/sessions/{session_id}/travel', body={
            'action': 'advance', 'operation_id': str(operation_id), 'route_id': route_id, 'lang': lang})

    @server.tool(description=('Rencontre en route : arrêter le voyage validé au moment at (fraction de la journée en cours, '
        'ex. 0.5 = midi) ; l’horloge avance jusqu’à l’heure de la rencontre, l’épingle jusqu’à sa position, status halted. '
        'reason : la phrase dite aux joueurs (facultative) ; label, ref (ex. codex:encounter/<slug>) et draw_id (tirage d’une '
        'table aléatoire) restent au MJ. Reprendre ensuite avec resume_travel. MJ courant + table:write ; operation_id stable.'))
    async def halt_travel(session_id: UUID, operation_id: UUID, route_id: Annotated[str, Field(pattern=r'^route/[0-9a-f-]{36}$')],
                          at: Annotated[float, Field(gt=0, lt=1)], ctx: Context,
                          reason: Annotated[str, Field(min_length=1, max_length=500)] | None = None,
                          label: Annotated[str, Field(min_length=1, max_length=300)] | None = None,
                          ref: Annotated[str, Field(min_length=1, max_length=200)] | None = None,
                          draw_id: Annotated[str, Field(pattern=r'^draw/[0-9a-f-]{36}$')] | None = None,
                          lang: Literal['en', 'fr'] = 'en') -> CallToolResult:
        body: dict[str, Any] = {'action': 'halt', 'operation_id': str(operation_id), 'route_id': route_id, 'at': at, 'lang': lang}
        for key, value in (('reason', reason), ('label', label), ('ref', ref), ('draw_id', draw_id)):
            if value is not None:
                body[key] = value
        return await call(ctx, 'POST', f'/api/v1/sessions/{session_id}/travel', body=body)

    @server.tool(description=('Reprendre un voyage arrêté par une rencontre (status halted → validated) ; advance_travel finit '
        'ensuite la journée entamée. MJ courant + table:write ; operation_id stable.'))
    async def resume_travel(session_id: UUID, operation_id: UUID, route_id: Annotated[str, Field(pattern=r'^route/[0-9a-f-]{36}$')],
                            ctx: Context) -> CallToolResult:
        return await call(ctx, 'POST', f'/api/v1/sessions/{session_id}/travel', body={
            'action': 'resume', 'operation_id': str(operation_id), 'route_id': route_id})

    @server.tool(description=('Prévoir une rencontre du scénario sur un tronçon de l’itinéraire : le jour day du voyage (1 = le '
        'premier), au moment at de la journée ; ce jour-là, advance_travel s’arrête à son heure (status halted). label et ref '
        'restent au MJ. MJ courant + table:write ; operation_id stable.'))
    async def plan_travel_encounter(session_id: UUID, operation_id: UUID,
                                    route_id: Annotated[str, Field(pattern=r'^route/[0-9a-f-]{36}$')],
                                    day: Annotated[int, Field(ge=1, le=365, strict=True)], at: Annotated[float, Field(gt=0, lt=1)],
                                    label: Annotated[str, Field(min_length=1, max_length=300)], ctx: Context,
                                    ref: Annotated[str, Field(min_length=1, max_length=200)] | None = None) -> CallToolResult:
        body: dict[str, Any] = {'action': 'plan', 'operation_id': str(operation_id), 'route_id': route_id, 'day': day, 'at': at,
                                'label': label}
        if ref is not None:
            body['ref'] = ref
        return await call(ctx, 'POST', f'/api/v1/sessions/{session_id}/travel', body=body)

    @server.tool(description=('Lister les états du système de règles de la partie (nom, texte, effets et fins décrits par '
        'rpg-rules) et la durée d’un round en secondes. Lecture pour tout participant.'))
    async def list_conditions(session_id: UUID, ctx: Context, lang: Literal['en', 'fr'] = 'en') -> CallToolResult:
        return await call(ctx, 'GET', f'/api/v1/sessions/{session_id}/conditions/catalog', params={'lang': lang})

    @server.tool(description=('Poser un état sur un jeton (joueur, monstre ou PNJ), en combat ou non : condition = id des règles '
        '(condition/prone), source = jeton qui le pose, save {ability, dc} = sauvegarde de la cible calculée par rpg-rules '
        '(dés de la table, ou vrais dés avec dice=manual puis rolls). visibility known (annoncé) ou hidden (MJ seulement, '
        'jamais envoyé aux joueurs avant reveal_condition). manual=true : décision du MJ quand rpg-rules ne répond pas. '
        'MJ, ou joueur avec source = son personnage ; expected_version et operation_id stables.'))
    async def pose_condition(session_id: UUID, operation_id: UUID,
                             expected_version: Annotated[int, Field(ge=1, strict=True)], target: str, condition: str, ctx: Context,
                             source: str | None = None, level: int | None = None, save: dict | None = None,
                             end_triggers: list[dict] | None = None, label: str | None = None,
                             visibility: Literal['known', 'hidden'] = 'known', manual: bool = False,
                             rolls: Annotated[list[dict], Field(max_length=10)] | None = None,
                             dice: Literal['server', 'manual'] = 'server', lang: Literal['en', 'fr'] = 'en') -> CallToolResult:
        body = {'operation_id': str(operation_id), 'expected_version': expected_version, 'target': target, 'condition': condition,
                'visibility': visibility, 'manual': manual, 'rolls': rolls or [], 'dice': dice, 'lang': lang,
                'end_triggers': end_triggers or []}
        for key, value in (('source', source), ('level', level), ('save', save), ('label', label)):
            if value is not None:
                body[key] = value
        return await call(ctx, 'POST', f'/api/v1/sessions/{session_id}/conditions', body=body)

    @server.tool(description=('Révéler aux joueurs un état caché (instance = clé de token.rules.condition_meta). MJ courant + '
        'table:write ; expected_version et operation_id stables.'))
    async def reveal_condition(session_id: UUID, operation_id: UUID, expected_version: Annotated[int, Field(ge=1, strict=True)],
                               token_id: str, instance: str, ctx: Context) -> CallToolResult:
        return await call(ctx, 'POST', f'/api/v1/sessions/{session_id}/conditions/reveal', body={
            'operation_id': str(operation_id), 'expected_version': expected_version, 'token_id': token_id, 'instance': instance})

    @server.tool(description=('Retirer un état d’un jeton : par rpg-rules (les états inclus suivent la règle), ou manual=true '
        'quand rpg-rules ne répond pas. MJ courant + table:write ; expected_version et operation_id stables.'))
    async def remove_condition(session_id: UUID, operation_id: UUID, expected_version: Annotated[int, Field(ge=1, strict=True)],
                               token_id: str, instance: str, ctx: Context, manual: bool = False,
                               lang: Literal['en', 'fr'] = 'en') -> CallToolResult:
        return await call(ctx, 'POST', f'/api/v1/sessions/{session_id}/conditions/remove', body={
            'operation_id': str(operation_id), 'expected_version': expected_version, 'token_id': token_id, 'instance': instance,
            'manual': manual, 'lang': lang})

    @server.tool(description=('Concentration rompue (sauvegarde ratée, abandon, décision du MJ) : rpg-rules retire les états '
        'qui en dépendent, sur toutes les créatures. MJ courant, ou joueur du lanceur ; expected_version et operation_id stables.'))
    async def end_concentration(session_id: UUID, operation_id: UUID, expected_version: Annotated[int, Field(ge=1, strict=True)],
                                token_id: str, ctx: Context, lang: Literal['en', 'fr'] = 'en') -> CallToolResult:
        return await call(ctx, 'POST', f'/api/v1/sessions/{session_id}/concentration/end', body={
            'operation_id': str(operation_id), 'expected_version': expected_version, 'token_id': token_id, 'lang': lang})

    @server.tool(description=('États d’une heure ou plus dont la durée estimée est écoulée (horloge de jeu) : ils ne sont pas '
        'retirés d’office, le MJ décide (remove_condition, ou les garder). Même liste que les notifications conditions.due. '
        'MJ courant seulement.'))
    async def list_due_conditions(session_id: UUID, ctx: Context) -> CallToolResult:
        return await call(ctx, 'GET', f'/api/v1/sessions/{session_id}/conditions/due')

    # Zones d'effet (CDC Zones d'effet, ZE-18) : les mêmes routes et les mêmes droits que le MJ humain.

    @server.tool(description=('Zones d’effet : formes du système de règles (sphere, cone, line, cube, cylinder, emanation…), '
        'seuil de couverture et grille de la carte. table:read ; sans écriture.'))
    async def zone_catalog(session_id: UUID, ctx: Context, lang: Literal['en', 'fr'] = 'en') -> CallToolResult:
        return await call(ctx, 'GET', f'/api/v1/sessions/{session_id}/zones/catalog', params={'lang': lang})

    @server.tool(description=('Vérifier un gabarit avant de le placer : rpg-rules renvoie in_range et les créatures touchées '
        '(touched, cells), et la table les met en surbrillance. template = {shape, size_feet, width_feet?, origin {x, y} en cases, '
        'direction {x, y} pour cone/line/cube}. spell + user (jeton du lanceur) : forme, taille et portée viennent de la recette. '
        'Sans sort : forme libre (souffle, piège), range_feet facultatif. hidden=true : zone cachée, vue du MJ seul (piège). '
        'placement_id = UUID stable du gabarit. MJ courant + table:write, ou joueur pour son personnage.'))
    async def check_zone(session_id: UUID, placement_id: UUID, template: dict, ctx: Context, user: str | None = None,
                         spell: str | None = None, slot_level: Annotated[int, Field(ge=0, le=20, strict=True)] | None = None,
                         range_feet: Annotated[float, Field(ge=0, le=100000)] | None = None,
                         label: Annotated[str, Field(max_length=120, strict=True)] | None = None, hidden: bool = False,
                         lang: Literal['en', 'fr'] = 'en') -> CallToolResult:
        body = zone_body(placement_id, template, user, spell, slot_level, range_feet, label, hidden, None, lang)
        return await call(ctx, 'POST', f'/api/v1/sessions/{session_id}/zones/check', body=body)

    @server.tool(description=('Placer une zone d’effet (mêmes champs que check_zone + operation_id stable). Refusé hors de portée. '
        'Un sort attend ensuite la liste confirmée (apply_zone). effect = zone du MJ sans sort, armée tout de suite : '
        '{triggers: [enter|turn_start|turn_end], save: {ability, dc, on_success: none|half}, damage: [{dice: "2d10", '
        'damage_type}] OU condition: "condition/poisoned", single_use}. Sans dégâts ni état, chaque déclenchement est seulement '
        'signalé au MJ. hidden=true + effect : piège caché, jamais envoyé aux joueurs avant sa découverte ou reveal_zone. '
        'Le MJ seul cache une zone ou fixe son effet.'))
    async def place_zone(session_id: UUID, placement_id: UUID, operation_id: UUID, template: dict, ctx: Context,
                         user: str | None = None, spell: str | None = None,
                         slot_level: Annotated[int, Field(ge=0, le=20, strict=True)] | None = None,
                         range_feet: Annotated[float, Field(ge=0, le=100000)] | None = None,
                         label: Annotated[str, Field(max_length=120, strict=True)] | None = None, hidden: bool = False,
                         effect: dict | None = None, lang: Literal['en', 'fr'] = 'en') -> CallToolResult:
        body = zone_body(placement_id, template, user, spell, slot_level, range_feet, label, hidden, effect, lang)
        return await call(ctx, 'POST', f'/api/v1/sessions/{session_id}/zones', body=body | {'operation_id': str(operation_id)})

    @server.tool(description=('Lister les zones d’effet. status=pending : gabarits à confirmer (créatures touchées calculées '
        'par rpg-rules dans check.touched) ; active : zones durables et pièges sur la carte (déclencheurs, fin, visibilité) ; '
        'applied, cancelled, ended. Le MJ voit tout, cachées comprises ; un joueur ne voit jamais une zone cachée. table:read.'))
    async def list_zones(session_id: UUID, ctx: Context,
                         status: Literal['pending', 'applied', 'cancelled', 'active', 'ended'] | None = None) -> CallToolResult:
        return await call(ctx, 'GET', f'/api/v1/sessions/{session_id}/zones', params={'status': status} if status else None)

    @server.tool(description=('Appliquer un gabarit en attente avec la liste corrigée par le MJ (ZE-10) : targets = jetons '
        'réellement touchés (ajouter un oublié, retirer un allié derrière un mur). L’effet est résolu par rpg-rules avec ces '
        'cibles. Un sort qui dure laisse une zone active. needs=confirmation : renvoyer avec confirm_consumption=true. '
        'MJ courant + table:write ; expected_version et operation_id stables.'))
    async def apply_zone(session_id: UUID, zone_id: str, operation_id: UUID, expected_version: Annotated[int, Field(ge=1, strict=True)],
                         targets: list[str], ctx: Context, confirm_consumption: bool = False,
                         lang: Literal['en', 'fr'] = 'en') -> CallToolResult:
        return await call(ctx, 'POST', f'/api/v1/sessions/{session_id}/zones/{zone_ref(zone_id)}/apply', body={
            'operation_id': str(operation_id), 'expected_version': expected_version, 'targets': targets,
            'confirm_consumption': confirm_consumption, 'lang': lang})

    @server.tool(description=('Annuler un gabarit en attente (rien n’est appliqué). Auteur ou MJ ; operation_id stable.'))
    async def cancel_zone(session_id: UUID, zone_id: str, operation_id: UUID, ctx: Context) -> CallToolResult:
        return await call(ctx, 'POST', f'/api/v1/sessions/{session_id}/zones/{zone_ref(zone_id)}/cancel',
                          body={'operation_id': str(operation_id)})

    @server.tool(description=('Déplacer une zone durable que les règles laissent déplacer (durable.moves), avec la même '
        'vérification de portée ; template = nouvelle origin et direction (la forme et la taille restent). Les créatures sur '
        'lesquelles elle passe subissent son effet selon les règles. Lanceur ou MJ ; operation_id stable.'))
    async def move_zone(session_id: UUID, zone_id: str, operation_id: UUID, template: dict, ctx: Context,
                        lang: Literal['en', 'fr'] = 'en') -> CallToolResult:
        return await call(ctx, 'POST', f'/api/v1/sessions/{session_id}/zones/{zone_ref(zone_id)}/move', body={
            'operation_id': str(operation_id), 'template': template, 'lang': lang})

    @server.tool(description=('Mettre fin à une zone durable ou à un piège (sort dissipé, piège désarmé). Une zone liée à la '
        'concentration finit aussi d’elle-même quand elle est rompue (end_concentration), ou à la fin de sa durée. '
        'Lanceur ou MJ ; operation_id stable.'))
    async def end_zone(session_id: UUID, zone_id: str, operation_id: UUID, ctx: Context) -> CallToolResult:
        return await call(ctx, 'POST', f'/api/v1/sessions/{session_id}/zones/{zone_ref(zone_id)}/end',
                          body={'operation_id': str(operation_id)})

    @server.tool(description=('Révéler une zone cachée aux joueurs : reason=discovered après un jet de Perception réussi '
        '(hidden_roll), revealed sinon. Un piège déclenché par un personnage visible est découvert d’office. '
        'MJ courant + table:write ; operation_id stable.'))
    async def reveal_zone(session_id: UUID, zone_id: str, operation_id: UUID, ctx: Context,
                          reason: Literal['revealed', 'discovered'] = 'revealed') -> CallToolResult:
        return await call(ctx, 'POST', f'/api/v1/sessions/{session_id}/zones/{zone_ref(zone_id)}/reveal',
                          body={'operation_id': str(operation_id), 'reason': reason})

    @server.tool(description=('Réglages de la partie fixés par l’hôte : return_delay_minutes = délai avant de ramener les joueurs '
        'au scénario principal quand ils en sont sortis (PS-16/PS-17) ; assistance = aide du joueur activée pour tous (all) '
        'et exceptions par joueur, effective = valeur appliquée à chaque joueur (CM-24). MJ courant seulement, lecture seule.'))
    async def get_game_settings(session_id: UUID, ctx: Context) -> CallToolResult:
        return await call(ctx, 'GET', f'/api/v1/sessions/{session_id}/console/settings')

    # ---- Préparation du scénario (lots 4 à 6) : contenu préparé, ajouts en direct, improvisation, hors scénario ----
    @server.tool(description=('Scènes du scénario de la partie avec leur état de préparation, scène en cours et hors scénario '
        '(off_script : active, since, minutes, return_delay_minutes, due = délai de retour atteint, PS-16). MJ courant ; lecture.'))
    async def get_prepared_scenes(session_id: UUID, ctx: Context, lang: Literal['en', 'fr'] = 'fr') -> CallToolResult:
        return await call(ctx, 'GET', f'/api/v1/sessions/{session_id}/scenes', params={'lang': lang})

    @server.tool(description=('Contenu préparé d’une scène (PS-11) : narration, image, musique, répliques des PNJ, avec id, '
        'texte et played. MJ seul, jamais montré aux joueurs ; à déclencher avec play_prepared_element, sans le regénérer.'))
    async def get_prepared_scene(session_id: UUID, scene_id: Annotated[str, Field(pattern=r'^scene/[a-z0-9]+(?:[_-][a-z0-9]+)*$')],
                                 ctx: Context, lang: Literal['en', 'fr'] = 'fr') -> CallToolResult:
        return await call(ctx, 'GET', f'/api/v1/sessions/{session_id}/scenes/{scene_id.removeprefix("scene/")}', params={'lang': lang})

    @server.tool(description=('Lancer une scène préparée (PS-9) : la table joue aussitôt sa narration, son image et sa musique, '
        'sans appel IA. MJ courant + table:write ; operation_id stable (un retry ne rejoue rien).'))
    async def launch_prepared_scene(session_id: UUID, operation_id: UUID,
                                    scene_id: Annotated[str, Field(pattern=r'^scene/[a-z0-9]+(?:[_-][a-z0-9]+)*$')],
                                    ctx: Context, lang: Literal['en', 'fr'] = 'fr') -> CallToolResult:
        return await call(ctx, 'POST', f'/api/v1/sessions/{session_id}/scenes/{scene_id.removeprefix("scene/")}/launch',
                          body={'operation_id': str(operation_id), 'lang': lang})

    @server.tool(description=('Déclencher un élément préparé de la scène en cours ou du stock de l’univers (réplique d’un PNJ, '
        'narration, image, musique ; PS-11). MJ courant + table:write ; operation_id stable.'))
    async def play_prepared_element(session_id: UUID, operation_id: UUID,
                                    element_id: Annotated[str, Field(pattern=r'^prepared/[a-z0-9]+(?:[_-][a-z0-9]+)*$')],
                                    ctx: Context, lang: Literal['en', 'fr'] = 'fr') -> CallToolResult:
        return await call(ctx, 'POST', f'/api/v1/sessions/{session_id}/scenes/play',
                          body={'operation_id': str(operation_id), 'element_id': element_id, 'lang': lang})

    @server.tool(description=('Ajouter en direct un texte du narrateur (kind=narration) ou une réplique d’un PNJ présent '
        '(kind=npc_line + npc_id) : diffusé à la table puis réintégré dans l’univers, marqué « improvisé » (PS-12, PS-13). '
        'MJ courant + table:write ; operation_id stable.'))
    async def add_live_content(session_id: UUID, operation_id: UUID, kind: Literal['narration', 'npc_line'],
                               text: Annotated[str, Field(min_length=1, max_length=4000)], ctx: Context,
                               npc_id: Annotated[str | None, Field(pattern=r'^npc/[a-z0-9]+(?:[_-][a-z0-9]+)*$')] = None,
                               lang: Literal['en', 'fr'] = 'fr') -> CallToolResult:
        body = {'operation_id': str(operation_id), 'kind': kind, 'text': text, 'lang': lang}
        if npc_id is not None:
            body['npc_id'] = npc_id
        return await call(ctx, 'POST', f'/api/v1/sessions/{session_id}/scenes/live', body=body)

    @server.tool(description=('Faire parler un PNJ (npc/<slug>) ou un type de créature (monster/<slug>) avec son portrait et sa '
        'voix (identité des PNJ, S-1 à S-6) : key = réplique fétiche enregistrée (greeting, farewell, threat, refusal, '
        'bargain, fear, thanks, anger, rumor, dont_know…), jouée sans délai ; ou text = réplique improvisée (voice=live : '
        'rattacher ensuite sa voix clonée par attach_npc_voice avant wait_ms, sinon voix du narrateur) ; une créature muette '
        'joue son cri. to = référence characters:character/<uuid> ou sujet d’un joueur : message privé, lu par lui seul. '
        'MJ courant + table:write ; operation_id stable.'))
    async def say_npc_line(session_id: UUID, operation_id: UUID,
                           npc_id: Annotated[str, Field(pattern=r'^(npc|monster)/[a-z0-9]+(?:[_-][a-z0-9]+)*$')], ctx: Context,
                           key: Annotated[str | None, Field(pattern=r'^[a-z0-9]+(?:[_-][a-z0-9]+)*$', max_length=60)] = None,
                           text: Annotated[str | None, Field(min_length=1, max_length=4000)] = None,
                           to: Annotated[str | None, Field(min_length=1, max_length=200)] = None,
                           lang: Literal['en', 'fr'] = 'fr') -> CallToolResult:
        body = {'operation_id': str(operation_id), 'npc_id': npc_id, 'lang': lang}
        body.update({name: value for name, value in (('key', key), ('text', text), ('to', to)) if value is not None})
        return await call(ctx, 'POST', f'/api/v1/sessions/{session_id}/npc/say', body=body)

    @server.tool(description=('Rattacher la voix clonée (asset rpg-media de type voice de la campagne) d’une réplique '
        'improvisée dite par say_npc_line (voice=live) ; après wait_ms, la table a déjà lu la réplique avec la voix du '
        'narrateur. MJ courant + table:write ; operation_id stable.'))
    async def attach_npc_voice(session_id: UUID, event_id: UUID, operation_id: UUID,
                               asset_ref: Annotated[str, Field(pattern=r'^media:asset/[0-9a-f-]{36}$')],
                               ctx: Context) -> CallToolResult:
        return await call(ctx, 'POST', f'/api/v1/sessions/{session_id}/npc/{event_id}/voice',
                          body={'operation_id': str(operation_id), 'asset_ref': asset_ref})

    @server.tool(description=('Improviser un PNJ, un lieu ou une scène (dans l’acte de la scène en cours) : créé dans la version '
        'de la campagne et marqué « improvisé en partie » avec la session (PS-13). MJ courant + table:write ; operation_id stable.'))
    async def improvise_element(session_id: UUID, operation_id: UUID, type: Literal['npc', 'location', 'scene'],
                                name: Annotated[str, Field(min_length=1, max_length=200)], ctx: Context,
                                description: Annotated[str, Field(max_length=4000)] = '',
                                lang: Literal['en', 'fr'] = 'fr') -> CallToolResult:
        return await call(ctx, 'POST', f'/api/v1/sessions/{session_id}/scenes/improvise', body={
            'operation_id': str(operation_id), 'type': type, 'name': name, 'description': description, 'lang': lang})

    @server.tool(description=('Noter un butin improvisé en partie (BU-9) dans la scène en cours : écrit dans la version de la '
        'campagne avec la session et l’auteur, jamais diffusé (il parvient aux joueurs par l’inventaire du groupe de '
        'rpg-characters). items : {name, description, quantity, weight_lb, price, ref rules:equipment/<slug>, identified, '
        'properties} ; un objet inconnu (identified=false) porte le nom montré aux joueurs. Renvoie element_id. '
        'MJ courant + table:write ; operation_id stable.'))
    async def improvise_loot(session_id: UUID, operation_id: UUID, title: Annotated[str, Field(min_length=1, max_length=200)],
                             ctx: Context, discovery: Annotated[str, Field(max_length=2000)] = '',
                             items: Annotated[list[dict], Field(max_length=100)] | None = None,
                             coins: dict[str, int] | None = None, lang: Literal['en', 'fr'] = 'fr') -> CallToolResult:
        return await call(ctx, 'POST', f'/api/v1/sessions/{session_id}/scenes/improvise-loot', body={
            'operation_id': str(operation_id), 'title': title, 'discovery': discovery, 'items': items or [],
            'coins': coins or {}, 'lang': lang})

    @server.tool(description=('Signaler que les joueurs sortent du scénario (off_script=true, PS-18) ou y reviennent (false) : '
        'le MJ humain est prévenu et reçoit les éléments inutilisés ; le délai de retour part de ce signal. '
        'MJ courant + table:write ; operation_id stable.'))
    async def set_off_script(session_id: UUID, operation_id: UUID, off_script: bool, ctx: Context) -> CallToolResult:
        return await call(ctx, 'POST', f'/api/v1/sessions/{session_id}/scenes/off-script',
                          body={'operation_id': str(operation_id), 'off_script': off_script})

    @server.tool(description=('Proposer au MJ humain un élément préparé de la scène en cours ou de ses suites (ART-16) : '
        'il apparaît dans son panneau « À venir » avec ta note, rien n\u2019est joué ni validé. Refusé (409 no_human_gm) '
        'sans MJ humain : joue alors toi-même. MJ IA + table:write ; operation_id stable.'))
    async def propose_upcoming_element(session_id: UUID, operation_id: UUID, element_id: str, ctx: Context,
                                       note: str = '') -> CallToolResult:
        return await call(ctx, 'POST', f'/api/v1/sessions/{session_id}/scenes/upcoming/propose',
                          body={'operation_id': str(operation_id), 'element_id': element_id, 'note': note})

    @server.tool(description=('Éléments de l’univers inutilisés dans le scénario (PNJ, lieux, scènes ; ceux du scénario d’abord), '
        'pour improviser hors scénario (PS-15). MJ courant ; lecture.'))
    async def get_unused_elements(session_id: UUID, ctx: Context, lang: Literal['en', 'fr'] = 'fr') -> CallToolResult:
        return await call(ctx, 'GET', f'/api/v1/sessions/{session_id}/scenes/suggestions', params={'lang': lang})

    @server.tool(description=('Relève du fournisseur de la partie (CDC Fournisseurs d’IA en production, lot 4), annoncée '
        'par le MJ IA interne (jeton de service gm-agents) : la table l’annonce à tous sans montant, l’écrit au journal de '
        'l’hôte et, sans fournisseur suivant (to_provider absent), donne la main à l’hôte. operation_id stable par relève.'))
    async def report_provider_relief(session_id: UUID, operation_id: UUID,
                                     reason: Literal['cap', 'withdrawn', 'key_refused', 'provider_error', 'host'],
                                     at: Annotated[str, Field(min_length=1, max_length=40, strict=True)], ctx: Context,
                                     from_provider: dict | None = None, to_provider: dict | None = None) -> CallToolResult:
        return await call(ctx, 'POST', f'/api/v1/sessions/{session_id}/console/ai/provider-relief', body={
            'operation_id': str(operation_id), 'reason': reason, 'at': at, 'from_provider': from_provider,
            'to_provider': to_provider})

    # ---- Claude comme MJ IA (YVE-71) : relais de la passerelle de gm-agents, pour le Claude désigné par l'hôte ----
    @server.tool(description=('Passerelle Claude MJ : tables de la campagne confiées par l’hôte au Claude de ce membre '
        '(operator_sub, vérifié par la passerelle). Jeton de service gm-agents, MJ de la campagne ; lecture seule.'))
    async def claude_find_sessions(campaign_ref: Annotated[str, Field(pattern=r'^campaign/[A-Za-z0-9_-]{1,191}$')],
                                   operator_sub: Operator, ctx: Context) -> CallToolResult:
        return await call(ctx, 'GET', '/api/v1/ai-gm/sessions', params={'campaign_ref': campaign_ref, 'operator_sub': operator_sub})

    @server.tool(description=('Passerelle Claude MJ (CM-9) : attendre le prochain événement de la table (action d’un joueur, '
        'jet demandé lancé, message, intervention de l’hôte) ou le délai (timeout_s, borné par la table). Les actions et '
        'les jets en attente sont redonnés à chaque appel tant que Claude n’y a pas répondu ; since_seq relit le journal.'))
    async def claude_wait_for_event(session_id: UUID, operator_sub: Operator, ctx: Context,
                                    timeout_s: Annotated[int, Field(ge=1, le=600, strict=True)] | None = None,
                                    since_seq: Annotated[int, Field(ge=0, strict=True)] | None = None) -> CallToolResult:
        from rpg_table.claude_gm import WAIT_MAX_S
        body = {'operator_sub': operator_sub}
        for key, value in (('timeout_s', timeout_s), ('since_seq', since_seq)):
            if value is not None:
                body[key] = value
        return await call(ctx, 'POST', f'/api/v1/sessions/{session_id}/ai-gm/wait', body=body, timeout=WAIT_MAX_S + 15)

    @server.tool(description='Passerelle Claude MJ (CM-10) : état courant de la table, vision MJ, et travaux en attente. Lecture seule.')
    async def claude_current_state(session_id: UUID, operator_sub: Operator, ctx: Context) -> CallToolResult:
        return await call(ctx, 'GET', f'/api/v1/sessions/{session_id}/ai-gm/state', params={'operator_sub': operator_sub})

    @server.tool(description='Passerelle Claude MJ (CM-10) : résumé de la session (résumés écrits, narrations, actions, jets récents).')
    async def claude_session_summary(session_id: UUID, operator_sub: Operator, ctx: Context) -> CallToolResult:
        return await call(ctx, 'GET', f'/api/v1/sessions/{session_id}/ai-gm/summary', params={'operator_sub': operator_sub})

    @server.tool(description=('Passerelle Claude MJ (CM-11) : narration publique, affichée et lue à voix haute par la table. '
        'in_reply_to = actions des joueurs auxquelles elle répond, resolves = jets lancés dont elle narre l’issue. '
        'Refusée si elle cite une difficulté (CM-8). operation_id stable : un retry ne publie rien deux fois.'))
    async def claude_narrate(session_id: UUID, operator_sub: Operator, operation_id: UUID,
                             text: Annotated[str, Field(min_length=1, max_length=8000, strict=True)], ctx: Context,
                             lang: Literal['fr', 'en'] = 'fr',
                             speaker: Annotated[str, Field(min_length=1, max_length=80, strict=True)] | None = None,
                             in_reply_to: Annotated[list[str], Field(max_length=6)] | None = None,
                             resolves: Annotated[list[str], Field(max_length=6)] | None = None) -> CallToolResult:
        body = {'operator_sub': operator_sub, 'operation_id': str(operation_id), 'text': text, 'lang': lang,
                'in_reply_to': in_reply_to or [], 'resolves': resolves or []}
        if speaker is not None:
            body['speaker'] = speaker
        return await call(ctx, 'POST', f'/api/v1/sessions/{session_id}/ai-gm/narrations', body=body)

    @server.tool(description=('Passerelle Claude MJ (CM-19) : note entre Claude MJ, jamais montrée aux joueurs. Un assistant '
        'propose au principal (kind npc : réplique de PNJ avec speaker, monster, rules) ; le principal y répond ou donne une consigne.'))
    async def claude_send_note(session_id: UUID, operator_sub: Operator, operation_id: UUID,
                               text: Annotated[str, Field(min_length=1, max_length=2000, strict=True)], ctx: Context,
                               kind: Literal['npc', 'monster', 'rules', 'note'] = 'note',
                               speaker: Annotated[str, Field(min_length=1, max_length=80, strict=True)] | None = None,
                               lang: Literal['fr', 'en'] = 'fr') -> CallToolResult:
        body = {'operator_sub': operator_sub, 'operation_id': str(operation_id), 'text': text, 'kind': kind, 'lang': lang}
        if speaker is not None:
            body['speaker'] = speaker
        return await call(ctx, 'POST', f'/api/v1/sessions/{session_id}/ai-gm/notes', body=body)

    @server.tool(description='Passerelle Claude MJ : écrire le résumé de session dans le journal (fin de session), réservé au MJ.')
    async def claude_write_summary(session_id: UUID, operator_sub: Operator, operation_id: UUID,
                                   text: Annotated[str, Field(min_length=1, max_length=8000, strict=True)], ctx: Context,
                                   lang: Literal['fr', 'en'] = 'fr') -> CallToolResult:
        return await call(ctx, 'POST', f'/api/v1/sessions/{session_id}/ai-gm/summaries', body={
            'operator_sub': operator_sub, 'operation_id': str(operation_id), 'text': text, 'lang': lang})

    @server.tool(description='Passerelle Claude MJ (CM-12) : journaliser pour l’hôte une lecture faite par Claude (outil, arguments, code).')
    async def claude_log_tool(session_id: UUID, operator_sub: Operator,
                              tool: Annotated[str, Field(pattern=r'^gm_[a-z_]{1,60}$')], ctx: Context,
                              arguments: Annotated[str, Field(max_length=300, strict=True)] = '',
                              code: Annotated[str, Field(pattern=r'^[a-z_]{1,60}$')] = 'ok') -> CallToolResult:
        return await call(ctx, 'POST', f'/api/v1/sessions/{session_id}/ai-gm/journal', body={
            'operator_sub': operator_sub, 'tool': tool, 'arguments': arguments, 'code': code})

    async def call(ctx, method, path, *, body=None, params=None, timeout=5):
        rid = request_id()
        try:
            if transport == 'stdio':
                filename = os.environ.get('RPG_TOKEN_FILE')
                if not filename:
                    raise TableError(401)
                try:
                    token = read_token_file(filename)
                except PrivateFileError:
                    raise TableError(401) from None
            else:
                try:
                    req = ctx.request_context.request
                except (ValueError, LookupError, AttributeError):
                    req = None
                if req is None or req.headers.get('cookie') or req.headers.get('origin') is not None:
                    raise TableError(401)
                scheme, _, token = req.headers.get('authorization', '').partition(' ')
                if scheme.lower() != 'bearer' or not token:
                    raise TableError(401)
                rid = request_id(req.headers.get('x-request-id'))
            if transport == 'stdio':
                origin = os.environ.get('TABLE_SERVICE_ORIGIN', 'https://table.jdr.yvenat.eu')
                trusted_url(origin, os.environ.get('TABLE_DEVELOPMENT') == 'true', origin=True)
                async with httpx.AsyncClient(base_url=origin, timeout=max(10, timeout), trust_env=False, follow_redirects=False) as client:
                    payload = await bounded_json(client, method, path, maximum=1048576,
                        headers={'Authorization': 'Bearer ' + token, 'X-Request-ID': rid}, json=body, params=params)
                return result(payload)
            async with httpx.AsyncClient(transport=httpx.ASGITransport(app=get_app()), base_url='http://localhost', trust_env=False,
                                         timeout=timeout) as client:
                response = await client.request(method, path,
                    headers={'Authorization': 'Bearer ' + token, 'X-Request-ID': rid},
                    json=body, params=params)
            return result(response.json(), response.status_code >= 400)
        except TableError as error:
            return result(envelope(error, rid), True)
        except Exception:
            return result(envelope(TableError(500), rid), True)


    return server
