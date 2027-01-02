import type {Mode,Name} from './types';
/** DA-2b (CDC Direction artistique) : plus de couleur par mode, l'or partout ; violet (PI-6) pour le privé. */
export const MODES:Record<Mode,{label:string;hint:string}>={
  narration:{label:'Narration',hint:'Le MJ raconte'},
  exploration:{label:'Exploration',hint:'Le groupe explore'},
  combat:{label:'Combat',hint:'Initiative et tours'},
};
export const ORDER:Mode[]=['narration','exploration','combat'];
export const label=(name:Name|undefined|null,lang:'en'|'fr'='fr')=>name?.[lang]||name?.fr||name?.en||'';
/** Rules references (rules:item/long-rope) become readable text; unknown values stay as given. */
export const pretty=(ref:string)=>(ref.split('/').at(-1)||ref).replaceAll(/[-_]/g,' ');
// YVE-568 : libellés français des ressources de classe du SRD (clés `class/<classe>/<aptitude>` déclarées par rpg-rules,
// ingest/game_state.py) ; une clé inconnue reste lisible par `pretty`.
const RESOURCES:Record<string,string>={rage:'Rage',bardic_inspiration:'Inspiration bardique',channel_divinity:'Conduit divin',wild_shape:'Forme sauvage',
  second_wind:'Second souffle',action_surge:'Fougue',focus_points:'Points de concentration',lay_on_hands:'Imposition des mains',
  favored_enemy:'Ennemi juré',tireless:'Infatigable',natures_veil:'Voile de la nature',innate_sorcery:'Sorcellerie innée',
  sorcery_points:'Points de sorcellerie'};
export const resourceLabel=(ref:string)=>{
  const key=ref.split('/').at(-1)||ref,arcanum=/^mystic_arcanum_(\d)$/.exec(key);
  return arcanum?`Arcanum mystique (niveau ${arcanum[1]})`:RESOURCES[key]||pretty(ref);
};
export const op=()=>crypto.randomUUID();
