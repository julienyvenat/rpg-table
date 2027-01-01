import type {Tone} from './guided/messages';
export type Mode='narration'|'exploration'|'combat';
export type Context={session_id:string;subject:string;role:'gm'|'player';gm_type:'human'|'ai';session_state:string;voice_enabled:boolean;name:string;presence_ready:boolean;table_ready:boolean;agents_ready:boolean;agents_pending:boolean;character_ref:string|null;seated?:boolean;participants:{subject:string;role:string;character_ref:string|null}[];tv?:boolean;
  // CDC Rôle observateur (OB-1, OB-2) : ni place ni action ; la table le mène à la vue de la télé (/tv).
  observer?:boolean;
  // YVE-544 : la table est terminée (« La partie est terminée » sur chaque écran), même si le hub n'a pas encore clos la séance.
  table_ended?:boolean;
  // Chat des observateurs (OB-9) : vrai aux joueurs et au MJ quand la séance est terminée et que des observateurs y ont écrit.
  observer_chat_readable?:boolean;
  // Univers sur un système de règles absent de la plateforme (texte seul) : la table n'applique aucune règle.
  rules?:{absent:boolean;system:string|null};
  // ME-7 : messages dans l'univers au ton de l'univers (fiche de direction artistique, partie voix), par cas du catalogue.
  guided_tone?:Tone};
export type Me={subject:string;expires_at:number;csrf_token:string;hub_origin:string};
export type Name={en?:string|null;fr?:string|null};
export type Token={id:string;source_ref:string;name:Name;x:number;y:number;size:number;visibility:'public'|'gm';asset_ref:string|null;owner_sub?:string|null;through_walls?:boolean;
  // CB-DA-4: false for a spotted creature not identified yet; players then receive « Créature inconnue » and no portrait.
  identified?:boolean;
  // HA-1: metres above the map, absent on the ground; never sent for a creature the audience does not see.
  altitude_m?:number;
  // MV-12 (CDC Murs, portes, vision) on a map with walls: seen clearly, or only spotted (silhouette, nothing else).
  perception?:'seen'|'spotted';
  // MV-14: a light carried by the token (the GM gives it; its player switches it on or off).
  light?:{bright:number;dim:number;color?:string|null;on:boolean}|null;
  // Rules engine data kept by the table (lot 9): conditions as returned by rpg-rules, NPC hit points, limited uses.
  rules?:{conditions:{id:string;level?:number|null;instance?:string;source?:string|null;parent?:string|null;expires_at?:number|null}[];
    // Who posed each condition and who sees it (CDC États §9); hidden ones never reach players.
    condition_meta?:Record<string,{condition:string;source?:string|null;visibility:'known'|'hidden'|'revealed';posed_by:'gm'|'player'|'rules';round?:number|null;clock:number}>;hit_points?:{current:number;max:number;temp:number}|null;usages?:Record<string,{used:number;limit:any}>;concentrating_on?:string|null}};
export type Element={id:string;kind:'clue'|'item'|'trap'|'door'|'place'|'note';label:Name;detail:string;x:number|null;y:number|null;visibility:'public'|'gm';visited?:boolean};
export type Rect={x:number;y:number;w:number;h:number};
export type Combatant={token_id:string;initiative:number;bonus:number;walk_speed_ft:number;source_ref:string};
export type Snapshot={version:number;last_seq:number;phase:string;mode:Mode;map:{width:number;height:number;cell_size:number;asset_ref:string|null;distance_per_cell:number;unit:string;grid?:boolean;kind?:'world'|'region'|'place';path?:string[];world_map?:string};tokens:Token[];vision?:PlayerVision|{walls:number|null;status:'ok'|'failed';ambiance?:Ambiance;ambiance_setting?:AmbianceSetting|null};combat:{round:number;active_token_id:string|null;order:Combatant[];moved_ft:number;spent?:Record<string,('action'|'bonus'|'reaction')[]>}|null;fog:{enabled:boolean;revealed:Rect[];hidden?:Rect[]};elements:Element[];difficult_terrain?:{cells:string;zones?:{id:string;c:number[]}[]};notes?:{scenario:string;next_step:string;goal:string;current_scene?:string;off_script?:boolean};scene:{title:string};clock?:{seconds:number|null;visible:boolean};effects?:{enabled:boolean;reduced:boolean};range_requests?:boolean;player_drawing?:boolean;screen?:ScreenState;[key:string]:any};
/** Écran salle (lot 1) : suivi de la table, image imposée par le MJ ou pause ; zoom en fraction de l'affichage. */
export type ScreenState={mode:'follow'|'show'|'pause';content:{kind:'image'|'map'|'document';asset_ref:string;title:string}|null;zoom:{x:number;y:number;scale:number}|null};
// CDC Murs, portes, vision et éclairage, lots 4 et 5: light perceived per cell (0 dark, 1 dim, 2 bright), the doors known.
export type Ambiance='day'|'dusk'|'night'|'underground';
export type AmbianceSetting=Ambiance|'clock';
export type KnownDoor={id:string;c:[number,number,number,number];door:'open'|'closed'};
export type PlayerVision={cells:string;light?:string;ambiance?:Ambiance;doors?:KnownDoor[]};
export type Event={type:string;event_id?:string;seq?:number;payload:any;request_id?:string;[key:string]:any};
export type Hp={current:number|null;max:number|null;temp:number};
export type Character={ref:string;name?:string|null;owner_sub?:string|null;hp?:Hp;ac?:number|null;speed_ft?:number|null;conditions?:string[];level?:number|null;unavailable?:boolean;
  detail?:{spell_slots:{level:number;remaining:number|null;max:number|null}[];class_resources:Record<string,number>;hit_dice:Record<string,number>;inventory:{ref:string;quantity:number;equipped:boolean}[];spells:string[];initiative_bonus:number|null;spell_attack:number|null;spell_save_dc:number|null}};
export type Npc={token_id:string;ref:string;visibility?:'public'|'gm';name?:Name;stats?:Record<string,any>;unavailable?:boolean};
export type Party={characters:Character[];npcs:Npc[]};
export type PendingImage={pending_id:string;kind:string;visibility:string;status:string;event_id:string|null;seq:number};
export type Publication={event_id:string;seq:number;visibility:string;media:{asset_ref:string;kind:string;mime:string;sources:any}};
