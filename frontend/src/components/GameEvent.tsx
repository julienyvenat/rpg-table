import type {Event} from '../types';
import {reliefLabel,reliefText} from './AiProvider';
import {guidedText} from '../guided/messages';
import type {Lang,Tone} from '../guided/messages';
import type {Table} from '../hooks/useTable';
import {RollLine} from './RollDisplay';
const text=(value:unknown)=>typeof value==='string'?value:'';
const labels:Record<string,string>={
  'narration.published':'Récit du MJ', 'agent.narration':'Récit du MJ IA', 'recap.published':'Précédemment dans la campagne…',
  'agent.rule.cited':'Règle consultée', 'agent.effect.applied':'Effet confirmé',
  'roll.result':'Jet autoritaire', 'action.completed':'Action terminée',
  'action.failed':'Action interrompue', 'agent.error':'Le MJ IA est indisponible', 'agent.media.failed':'Média indisponible',
  'x_card.played':'Carte X', 'turn.undone':'Tour annulé'
};
const effects:Record<string,string>={spend_slot:'Emplacement de sort dépensé',heal:'Soin appliqué',damage:'Dégâts appliqués',condition_add:'État appliqué',condition_remove:'État retiré'};
export const visibleGameEvents=new Set(['action.queued','chat.message','narration.published','recap.published','roll.result','action.completed','action.failed','agent.narration','agent.rule.cited','agent.effect.applied','agent.error','agent.media.failed','ai.provider_relief','x_card.played','turn.undone']);
/** `host`: the GM/host console, which may relaunch the preparation; players only learn their message is kept. */
export function GameEvent({event,subject,onReply,host=false,lang='fr',tone,table}:{event:Event;subject:string;onReply?:()=>void;host?:boolean;lang?:Lang;tone?:Tone|null;table?:Table}){
  const payload=event.payload,data=payload.data||{};
  if(event.type==='roll.result'&&Array.isArray(payload.kept))return <RollLine event={event} table={table} subject={subject} host={host} lang={lang}/>;
  let body=text(payload.text)||text(payload.message)||text(payload.result?.narrative);
  if(event.type==='narration.published'&&payload.retracted)body='Narration retirée par l’hôte.';
  else if(event.type==='narration.published'&&typeof payload.speaker==='string'&&payload.speaker)body=`${payload.speaker} : ${body}`;
  if(event.type==='roll.result')body=`${text(payload.expression)} → ${payload.total}${payload.reason?' · '+text(payload.reason):''}`;
  // ME-3 : les échecs passent par le catalogue des messages guidés, jamais par le texte de l'événement.
  if(event.type==='agent.error')body=guidedText('gm_silent',lang,{host});
  if(event.type==='action.failed')body=guidedText(payload.error_code==='ai_gm_handed_over'?'gm_handed_over':'turn_interrupted',lang);
  if(event.type==='ai.provider_relief')body=reliefText(event,lang);
  if(event.type==='agent.media.failed')body=guidedText('media_missing',lang,{tone});
  if(event.type==='agent.narration')body=payload.retracted?'Récit repris par le MJ IA après une correction.':text(data.text);
  if(event.type==='x_card.played')body=lang==='en'?'An X card was played: the scene changes direction.':'Une carte X a été jouée : la scène change de direction.';
  if(event.type==='turn.undone')body=(lang==='en'?'The host undid the last turn: the game is back to its state before it.':'L’hôte a annulé le dernier tour : la partie revient à l’état d’avant.')
    +(payload.unrestored?(lang==='en'?' Some sheets could not be restored.':' Certaines fiches n’ont pas pu être remises à leur état.'):'');
  if(event.type==='agent.effect.applied')body=effects[data.kind]||'Un effet a été appliqué au personnage.';
  if(event.type==='agent.rule.cited')body=text(data.ref).split('/').at(-1)?.replaceAll('-',' ')||'Règle du catalogue';
  const secret=Boolean(payload.to);
  const author=payload.actor_sub===subject?'Vous':'À la table';
  return <article className={(event.type.includes('narration')||event.type==='recap.published'?'narration':secret?'event private':'event')+(payload.undone?' undone':'')}><small>{payload.undone?'Annulé · ':''}{secret?privateLabel(payload,subject):event.type==='ai.provider_relief'?reliefLabel(lang):event.type==='action.failed'&&payload.error_code==='ai_gm_handed_over'?reliefLabel(lang):labels[event.type]||author}</small><p>{body||'Action terminée.'}</p>{secret&&onReply&&payload.to===subject&&<button type="button" className="quiet small reply" onClick={onReply}>Répondre en privé</button>}{event.type==='agent.rule.cited'&&<p className="legal">{[data.attribution,data.license,data.modifications,data.content_lang?`Langue : ${text(data.content_lang)}`:''].map(text).filter(Boolean).join(' · ')}</p>}</article>;
}

/** COM-3: violet, padlock and an explicit audience on every private line. */
export function privateLabel(payload:any,subject:string){
  const from=String(payload.actor_sub||'').startsWith('service/')?'du MJ IA':'du MJ';
  // Chat vocal, lot 3 (CV-10) : un échange dit à la voix au MJ IA, retranscrit, reste un message privé comme un autre.
  const spoken=payload.spoken?' · 🎙️ dit à la voix':'';
  if(payload.to===subject)return `🔒 Message privé ${from} · Visible par toi seul`;
  if(payload.actor_sub===subject)return (payload.to==='gm'?'🔒 Message privé · envoyé au MJ seul':'🔒 Message privé · envoyé à ce joueur seul')+spoken;
  return (payload.to==='gm'?'🔒 Privé · d’un joueur au MJ':`🔒 Privé · message ${from} à un joueur`)+spoken;
}
