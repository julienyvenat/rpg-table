import type {Event} from '../types';
import {reliefLabel,reliefText} from './AiProvider';
const text=(value:unknown)=>typeof value==='string'?value:'';
const labels:Record<string,string>={
  'narration.published':'Récit du MJ', 'agent.narration':'Récit du MJ IA', 'recap.published':'Précédemment dans la campagne…',
  'agent.rule.cited':'Règle consultée', 'agent.effect.applied':'Effet confirmé',
  'roll.result':'Jet autoritaire', 'action.completed':'Action terminée',
  'action.failed':'Action interrompue', 'agent.error':'Le MJ IA est indisponible', 'agent.media.failed':'Média indisponible'
};
const effects:Record<string,string>={spend_slot:'Emplacement de sort dépensé',heal:'Soin appliqué',damage:'Dégâts appliqués',condition_add:'État appliqué',condition_remove:'État retiré'};
export const visibleGameEvents=new Set(['action.queued','chat.message','narration.published','recap.published','roll.result','action.completed','action.failed','agent.narration','agent.rule.cited','agent.effect.applied','agent.error','agent.media.failed','ai.provider_relief']);
/** `host`: the GM/host console, which may relaunch the preparation; players only learn their message is kept. */
export function GameEvent({event,subject,onReply,host=false,lang='fr'}:{event:Event;subject:string;onReply?:()=>void;host?:boolean;lang?:'fr'|'en'}){
  const payload=event.payload,data=payload.data||{};
  let body=text(payload.text)||text(payload.message)||text(payload.result?.narrative);
  if(event.type==='narration.published'&&payload.retracted)body='Narration retirée par l’hôte.';
  else if(event.type==='narration.published'&&typeof payload.speaker==='string'&&payload.speaker)body=`${payload.speaker} : ${body}`;
  if(event.type==='roll.result')body=`${text(payload.expression)} → ${payload.total}${payload.reason?' · '+text(payload.reason):''}`;
  if(event.type==='agent.error')body='Le MJ IA ne peut pas répondre pour le moment. Votre message et la table sont conservés.';
  if(event.type==='action.failed')body='Le tour a été interrompu. Vérifiez son état avant de réessayer.';
  // Lot 4 (FIP-19) : le MJ IA a passé la main pendant le tour ; jamais présenté comme une erreur technique.
  if(event.type==='action.failed'&&payload.error_code==='ai_gm_handed_over')body=lang==='en'?'The AI GM handed over during your action: tell it again to the GM who takes over.':'Le MJ IA a passé la main pendant votre action : redites-la au MJ qui reprend la partie.';
  if(event.type==='ai.provider_relief')body=reliefText(event,lang);
  if(event.type==='agent.media.failed')body='La génération d’un média a échoué. Le récit reste disponible.';
  if(event.type==='agent.narration')body=text(data.text);
  if(event.type==='agent.effect.applied')body=effects[data.kind]||'Un effet a été appliqué au personnage.';
  if(event.type==='agent.error'&&host)body='Le tour du MJ IA a échoué : réessayez l’action, ou relancez la préparation depuis la console de l’hôte.';
  if(event.type==='agent.rule.cited')body=text(data.ref).split('/').at(-1)?.replaceAll('-',' ')||'Règle du catalogue';
  const secret=Boolean(payload.to);
  const author=payload.actor_sub===subject?'Vous':'À la table';
  return <article className={event.type.includes('narration')||event.type==='recap.published'?'narration':secret?'event private':'event'}><small>{secret?privateLabel(payload,subject):event.type==='ai.provider_relief'?reliefLabel(lang):event.type==='action.failed'&&payload.error_code==='ai_gm_handed_over'?reliefLabel(lang):labels[event.type]||author}</small><p>{body||'Action terminée.'}</p>{secret&&onReply&&payload.to===subject&&<button type="button" className="quiet small reply" onClick={onReply}>Répondre en privé</button>}{event.type==='agent.rule.cited'&&<p className="legal">{[data.attribution,data.license,data.modifications,data.content_lang?`Langue : ${text(data.content_lang)}`:''].map(text).filter(Boolean).join(' · ')}</p>}</article>;
}

/** COM-3: violet, padlock and an explicit audience on every private line. */
export function privateLabel(payload:any,subject:string){
  const from=String(payload.actor_sub||'').startsWith('service/')?'du MJ IA':'du MJ';
  if(payload.to===subject)return `🔒 Message privé ${from} · Visible par toi seul`;
  if(payload.actor_sub===subject)return payload.to==='gm'?'🔒 Message privé · envoyé au MJ seul':'🔒 Message privé · envoyé à ce joueur seul';
  return payload.to==='gm'?'🔒 Privé · d’un joueur au MJ':`🔒 Privé · message ${from} à un joueur`;
}
