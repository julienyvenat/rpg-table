/** Tour d'un joueur déconnecté mis en pause (messages guidés, lot 2, ME-14) : message dans l'univers et temps restant
 * avant que la table passe le tour ; l'hôte lit pourquoi. La table seule décide, l'écran ne fait qu'afficher. */
import {useEffect,useMemo,useState} from 'react';
import {GuidedMessage} from './GuidedMessage';
import type {Event,Snapshot} from '../types';
import type {Lang} from '../guided/messages';

export function currentPause(events:Event[],snapshot:Snapshot|null){
  const last=[...events].reverse().find(event=>event.type==='turn.paused'||event.type==='turn.resumed');
  if(last?.type!=='turn.paused')return null;
  // Un écran reconnecté peut garder une vieille annonce : le tour en cours fait foi.
  if(!snapshot?.combat||snapshot.combat.active_token_id&&snapshot.combat.active_token_id!==last.payload.token_id)return null;
  return last;
}

export function TurnPause({events,snapshot,lang,host=false}:{events:Event[];snapshot:Snapshot|null;lang:Lang;host?:boolean}){
  const pause=currentPause(events,snapshot);
  const since=useMemo(()=>Date.now(),[pause]);
  const [now,setNow]=useState(Date.now());
  useEffect(()=>{if(!pause)return;const timer=setInterval(()=>setNow(Date.now()),1000);return()=>clearInterval(timer);},[pause]);
  if(!pause)return null;
  const left=Math.max(0,Math.round(Number(pause.payload.remaining??pause.payload.seconds)-(now-since)/1000));
  return <div className="turn-pause da-card" data-token={pause.payload.token_id}>
    <GuidedMessage id="turn_paused" lang={lang} host={host}/>
    <p className="da-label" aria-hidden={left===0}>{lang==='en'?`The turn moves on in ${left} s`:`Le tour passe dans ${left} s`}</p>
  </div>;
}
