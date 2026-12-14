/** Messages d'erreur guidés (CDC, lot 0) : un écran ne montre jamais un code, seulement un cas du catalogue (ME-3). */
import catalogue from './catalogue.json';

export type Lang='fr'|'en';
export type Text={fr:string;en:string};
export type HostAction=keyof typeof catalogue.actions;
export type CaseId=keyof typeof catalogue.cases;
type Case={register:'universe'|'clear';codes:string[];actions?:string[];text:Text;host_text?:Text};
/** ME-7 : ton de l'univers, cas par cas ; seuls les messages dans l'univers le suivent. */
export type Tone=Partial<Record<string,Partial<Text>>>;

const CASES=catalogue.cases as Record<CaseId,Case>;
const BY_CODE=new Map<string,CaseId>();
for(const [id,item] of Object.entries(CASES))for(const code of item.codes)BY_CODE.set(code,id as CaseId);

/** Code d'erreur (REST, WebSocket) vers son cas ; un code inconnu reste un message clair générique. */
export function caseFor(code:string):CaseId{return BY_CODE.get(code)||'action_unavailable';}

export function guidedCase(id:CaseId){
  const item=CASES[id];
  return {register:item.register,actions:(item.actions||[]) as HostAction[]};
}

/** Texte du cas pour un joueur ou pour l'hôte ; le ton de l'univers ne remplace que le registre « dans l'univers ». */
export function guidedText(id:CaseId,lang:Lang,{host=false,tone}:{host?:boolean;tone?:Tone|null}={}){
  const item=CASES[id];
  const custom=item.register==='universe'?tone?.[id]?.[lang]:undefined;
  if(typeof custom==='string'&&custom.trim()&&custom.length<=200)return custom.trim();
  return ((host&&item.host_text)||item.text)[lang];
}

export const actionLabel=(action:HostAction,lang:Lang)=>catalogue.actions[action][lang];

/** Texte simple d'un code pour les écrans qui n'affichent qu'une ligne (console, accueil). */
export const messageFor=(code:string,lang:Lang='fr',host=false)=>guidedText(caseFor(code),lang,{host});
