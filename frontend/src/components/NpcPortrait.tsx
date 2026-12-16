/** Portrait du PNJ qui parle (identité des PNJ, S-1). Le serveur ne le sert qu'à qui peut le voir : présence révélée
 * dans la campagne pour un joueur, toujours pour le MJ ; sinon il ne s'affiche pas. */
import {useEffect,useState} from 'react';
import type {Event} from '../types';
import {useSettled} from '../hooks/useSettled';

export function NpcPortrait({base,event,view='default',gm=false}:{base:string;event?:Event|null;view?:'default'|'tv';gm?:boolean}){
  const [failed,setFailed]=useState(false),settled=useSettled();
  useEffect(()=>setFailed(false),[event?.event_id]);
  const npc=event?.payload?.npc;
  if(!settled||!event?.event_id||!npc||failed||!(npc.portrait||gm&&view!=='tv'))return null;
  return <img className="npc-portrait" src={`${base}/npc/${event.event_id}/portrait${view==='tv'?'?view=tv':''}`}
    alt={`Portrait de ${event.payload?.speaker||'ce personnage'}`} decoding="async" fetchPriority="low" onError={()=>setFailed(true)}/>;
}

/** Dernière réplique publique d'un PNJ, si c'est la dernière narration diffusée. */
export function lastNpcLine(events:Event[]){
  const last=[...events].reverse().find(e=>e.type==='narration.published'&&!e.payload?.retracted);
  return last?.payload?.npc?last:null;
}
