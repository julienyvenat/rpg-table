/** Messages d'erreur guidés, lot 1 (ME-1, ME-11) : où en est un MJ IA qui tarde, lu dans le flux en direct.
 *  gm-agents signale l'attente puis le nouvel essai ; la table annonce la relève du fournisseur. Tant que les étapes
 *  avancent, la partie se débrouille seule ; un tour qui tarde depuis plus de CLEAR_AFTER_MS (compté depuis son premier
 *  signal, pas le dernier : gm-agents en émet toutes les ~15 s le long de sa chaîne) cache peut-être un vrai problème :
 *  il devient le message clair `gm_silent` (et l'hôte a ses boutons). */
import {useEffect,useState} from 'react';
import type {Event} from '../types';
import type {CaseId} from './messages';

export const CLEAR_AFTER_MS=45_000;
const STAGES:Record<string,CaseId>={'agent.provider.waiting':'gm_waiting','agent.provider.retrying':'gm_retrying'};
// Le tour a répondu, s'est terminé ou est arrêté (annulation demandée, par exemple par « Réessayer ») : plus rien à attendre.
const ENDS=/^(agent\.(narration|error|turn\.completed|turn\.cancelled)|action\.(completed|failed|cancelled|cancel_requested|uncertain))$/;

/** Étape du tour en cours (son dernier signal) et clé de son premier signal, d'où court le délai ; null si aucun tour ne
 *  tarde. */
export function stageOf(events:Event[]):{id:CaseId;key:string}|null{
  let id:CaseId|null=null,key='';
  for(let i=events.length-1;i>=0;i--){
    const e=events[i];
    if(ENDS.test(e.type))return null;
    if(e.type==='action.running')return id&&{id,key};  // une relève annoncée hors tour n'est pas une attente
    const stage=STAGES[e.type]||(e.type==='ai.provider_relief'&&e.payload?.outcome==='key'?'gm_relief':null);
    if(stage){id=id??stage;key=String(e.event_id??e.seq??i);}
  }
  return null;
}

/** Cas à afficher : attente, nouvel essai ou relève (dans l'univers), puis `gm_silent` passé le délai. */
export function useGmSilence(events:Event[]):CaseId|null{
  const stage=stageOf(events);
  const [since,setSince]=useState<{key:string;at:number}|null>(null),[now,setNow]=useState(()=>Date.now());
  const key=stage?.key;
  useEffect(()=>{if(key){const at=Date.now();setSince(old=>old?.key===key?old:{key,at});setNow(at);}},[key]);
  useEffect(()=>{if(!key)return;const timer=window.setInterval(()=>setNow(Date.now()),1000);return()=>window.clearInterval(timer);},[key]);
  if(!stage)return null;
  const start=since?.key===stage.key?since.at:now;
  return now-start>=CLEAR_AFTER_MS?'gm_silent':stage.id;
}
