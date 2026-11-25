import type {Mode,Name} from './types';
/** PI-5: blue narration, green exploration, orange combat; violet (PI-6) is reserved for private content. */
export const MODES:Record<Mode,{label:string;hint:string}>={
  narration:{label:'Narration',hint:'Le MJ raconte'},
  exploration:{label:'Exploration',hint:'Le groupe explore'},
  combat:{label:'Combat',hint:'Initiative et tours'},
};
export const ORDER:Mode[]=['narration','exploration','combat'];
export const label=(name:Name|undefined|null,lang:'en'|'fr'='fr')=>name?.[lang]||name?.fr||name?.en||'';
/** Rules references (rules:item/long-rope) become readable text; unknown values stay as given. */
export const pretty=(ref:string)=>(ref.split('/').at(-1)||ref).replaceAll(/[-_]/g,' ');
export const op=()=>crypto.randomUUID();
