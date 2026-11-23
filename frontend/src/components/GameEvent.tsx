import type {Event} from '../types';
const text=(value:unknown)=>typeof value==='string'?value:'';
const labels:Record<string,string>={
  'narration.published':'Récit du MJ', 'agent.narration':'Récit du MJ IA',
  'agent.rule.cited':'Règle consultée', 'agent.effect.applied':'Effet confirmé',
  'roll.result':'Jet autoritaire', 'action.completed':'Action terminée',
  'action.failed':'Action interrompue', 'agent.error':'Le MJ IA est indisponible'
};
const effects:Record<string,string>={spend_slot:'Emplacement de sort dépensé',heal:'Soin appliqué',damage:'Dégâts appliqués',condition_add:'État appliqué',condition_remove:'État retiré'};
export const visibleGameEvents=new Set(['chat.message','narration.published','roll.result','action.completed','action.failed','agent.narration','agent.rule.cited','agent.effect.applied','agent.error']);
export function GameEvent({event,subject}:{event:Event;subject:string}){
  const payload=event.payload,data=payload.data||{};
  let body=text(payload.text)||text(payload.message)||text(payload.result?.narrative);
  if(event.type==='roll.result')body=`${text(payload.expression)} → ${payload.total}${payload.reason?' · '+text(payload.reason):''}`;
  if(event.type==='agent.narration')body=text(data.text);
  if(event.type==='agent.effect.applied')body=effects[data.kind]||'Un effet a été appliqué au personnage.';
  if(event.type==='agent.rule.cited')body=text(data.ref).split('/').at(-1)?.replaceAll('-',' ')||'Règle du catalogue';
  const secret=Boolean(payload.to);
  const author=payload.actor_sub===subject?'Vous':'À la table';
  return <article className={event.type.includes('narration')?'narration':secret?'event private':'event'}><small>{secret?`Message privé · ${payload.actor_sub===subject?'envoyé':'reçu'}`:labels[event.type]||author}</small><p>{body||'Action terminée.'}</p>{event.type==='agent.rule.cited'&&<p className="legal">{[data.attribution,data.license,data.modifications,data.content_lang?`Langue : ${text(data.content_lang)}`:''].map(text).filter(Boolean).join(' · ')}</p>}</article>;
}
