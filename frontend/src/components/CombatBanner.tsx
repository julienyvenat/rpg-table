/** Full-width announcements when the fight starts, a round begins, it is your turn, or the fight ends. */
import {useEffect,useRef,useState} from 'react';
import type {Snapshot} from '../types';
import {playCue} from '../fx';

type Banner={id:number;title:string;subtitle:string;tone:'combat'|'round'|'turn'|'end'};

export function CombatBanner({snapshot,subject,lang,sound}:{snapshot:Snapshot|null;subject:string;lang:'en'|'fr';sound:boolean}){
  const previous=useRef<{phase:string;round:number;active:string|null}|null>(null),[banner,setBanner]=useState<Banner|null>(null),counter=useRef(0);
  useEffect(()=>{
    if(!snapshot)return;
    const current={phase:snapshot.phase,round:snapshot.combat?.round||0,active:snapshot.combat?.active_token_id||null};
    const before=previous.current;previous.current=current;
    if(!before)return; // first snapshot: the page opens on the current state, without fanfare
    const token=snapshot.tokens.find(item=>item.id===current.active);
    const name=token?(token.name?.[lang]||token.name?.fr||token.name?.en||''):'';
    const mine=Boolean(token&&token.owner_sub===subject&&token.source_ref.startsWith('characters:'));
    let next:Omit<Banner,'id'>|null=null;
    if(before.phase!=='combat'&&current.phase==='combat'){next={title:'Combat !',subtitle:name?`Initiative lancée · ${name} ouvre le bal`:'Initiative lancée',tone:'combat'};playCue('combat',sound);}
    else if(before.phase==='combat'&&current.phase!=='combat'){next={title:'Fin du combat',subtitle:'Le calme retombe sur la table',tone:'end'};playCue('scene',sound);}
    else if(current.phase==='combat'&&current.round>before.round){next={title:`Round ${current.round}`,subtitle:mine?'À vous de jouer !':name?`${name} joue`:'',tone:'round'};playCue('turn',sound);}
    else if(current.phase==='combat'&&current.active!==before.active&&mine){next={title:'À vous de jouer !',subtitle:name,tone:'turn'};playCue('turn',sound);}
    if(next)setBanner({...next,id:++counter.current});
  },[snapshot,subject,lang,sound]);
  useEffect(()=>{if(!banner)return;const timer=setTimeout(()=>setBanner(null),banner.tone==='combat'?2600:1900);return()=>clearTimeout(timer);},[banner]);
  if(!banner)return null;
  return <div key={banner.id} className={'combat-banner '+banner.tone} role="status" aria-live="assertive">
    <div className="banner-band"><strong>{banner.title}</strong>{banner.subtitle&&<span>{banner.subtitle}</span>}</div>
  </div>;
}
