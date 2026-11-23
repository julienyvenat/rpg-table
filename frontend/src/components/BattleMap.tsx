/** React adapter of AIGM's BattleMap; reusable authoritative map component owns pan/zoom. */
import {createElement,useEffect,useRef} from 'react';
import type {Snapshot} from '../types';
type Element=HTMLElement&{snapshot:Snapshot;role:string;subject:string;sessionId:string;lang:string;view:string;confirm:(message:string)=>void};
export function BattleMap({snapshot,session,subject,role,lang,move,view='default',readonly=false}:{snapshot:Snapshot;session:string;subject:string;role:string;lang:'en'|'fr';move:(value:any)=>void;view?:'default'|'tv';readonly?:boolean}){
  const element=useRef<Element|null>(null);
  useEffect(()=>{const map=element.current;if(!map)return;map.role=role;map.subject=subject;map.sessionId=session;map.lang=lang;map.view=view;map.snapshot=snapshot;map.confirm(readonly?'':'État confirmé par la table');},[snapshot,role,subject,session,lang,view,readonly]);
  useEffect(()=>{const map=element.current;if(!map)return;const listener=(event:any)=>move(event.detail);map.addEventListener('token-move',listener);return()=>map.removeEventListener('token-move',listener);},[move]);
  return createElement('rpg-battlemap',{ref:element,...(readonly?{readonly:''}:{})});
}
