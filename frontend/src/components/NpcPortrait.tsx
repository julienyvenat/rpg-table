/** Portrait du PNJ qui parle (identité des PNJ, S-1). Le serveur ne le sert qu'à qui peut le voir : présence révélée
 * dans la campagne pour un joueur, toujours pour le MJ ; sinon il ne s'affiche pas.
 * Sur la TV, une réplique pré-générée qui a son portrait animé (ID-14, `npc.animated`) le joue, sans son : l'audio est
 * celui de la réplique. Appareil lent, mouvement réduit, vidéo absente ou finie : le portrait fixe. */
import {useEffect,useState} from 'react';
import type {Event} from '../types';
import {useSettled} from '../hooks/useSettled';

/** Mouvement réduit demandé, ou appareil trop faible pour décoder une vidéo à côté des effets. */
function still(){
  const nav=navigator as Navigator&{deviceMemory?:number};
  return typeof matchMedia==='function'&&matchMedia('(prefers-reduced-motion: reduce)').matches
    ||(nav.hardwareConcurrency||4)<=2||(nav.deviceMemory??4)<=2;
}

export function NpcPortrait({base,event,view='default',gm=false}:{base:string;event?:Event|null;view?:'default'|'tv';gm?:boolean}){
  const [failed,setFailed]=useState(false),[played,setPlayed]=useState(false),settled=useSettled();
  useEffect(()=>{setFailed(false);setPlayed(false);},[event?.event_id]);
  const npc=event?.payload?.npc;
  if(!settled||!event?.event_id||!npc||failed||!(npc.portrait||gm&&view!=='tv'))return null;
  const tv=view==='tv'?'?view=tv':'',src=`${base}/npc/${event.event_id}/portrait${tv}`;
  const alt=`Portrait de ${event.payload?.speaker||'ce personnage'}`;
  if(view==='tv'&&npc.animated===true&&!played&&!still())
    return <video className="npc-portrait" src={`${base}/npc/${event.event_id}/animation?view=tv`} poster={src} aria-label={alt}
      autoPlay muted playsInline preload="auto" onEnded={()=>setPlayed(true)} onError={()=>setPlayed(true)}/>;
  return <img className="npc-portrait" src={src} alt={alt} decoding="async" fetchPriority="low" onError={()=>setFailed(true)}/>;
}

/** Dernière réplique publique d'un PNJ, si c'est la dernière narration diffusée. */
export function lastNpcLine(events:Event[]){
  const last=[...events].reverse().find(e=>e.type==='narration.published'&&!e.payload?.retracted);
  return last?.payload?.npc?last:null;
}
