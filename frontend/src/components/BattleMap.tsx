/** React adapter of AIGM's BattleMap; reusable authoritative map component owns pan/zoom, effects and fog drawing. */
import {createElement,useEffect,useRef} from 'react';
import type {MutableRefObject} from 'react';
import type {Snapshot} from '../types';
export type MapElement=HTMLElement&{snapshot:Snapshot;role:string;subject:string;sessionId:string;lang:string;fx:boolean;confirm:(message:string)=>void;flash:(tokenId:string,text:string,tone?:string)=>boolean};
export function BattleMap({snapshot,session,subject,role,lang,move,fog,fx,handle}:{snapshot:Snapshot;session:string;subject:string;role:string;lang:'en'|'fr';move:(value:any)=>void;fog?:(value:any)=>void;fx:boolean;handle?:MutableRefObject<MapElement|null>}){
  const element=useRef<MapElement|null>(null);
  useEffect(()=>{const map=element.current;if(!map)return;map.role=role;map.subject=subject;map.sessionId=session;map.lang=lang;map.snapshot=snapshot;map.confirm('État confirmé par la table');},[snapshot,role,subject,session,lang]);
  useEffect(()=>{const map=element.current;if(map)map.fx=fx;},[fx]);
  useEffect(()=>{if(handle)handle.current=element.current;return()=>{if(handle)handle.current=null;};},[handle]);
  useEffect(()=>{const map=element.current;if(!map)return;const listener=(event:any)=>move(event.detail);map.addEventListener('token-move',listener);return()=>map.removeEventListener('token-move',listener);},[move]);
  useEffect(()=>{const map=element.current;if(!map||!fog)return;const listener=(event:any)=>fog(event.detail);map.addEventListener('fog-change',listener);return()=>map.removeEventListener('fog-change',listener);},[fog]);
  return createElement('rpg-battlemap',{ref:element});
}
