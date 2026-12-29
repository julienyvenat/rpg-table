/** Hidden rolls (CDC « Jets cachés », lots 1-4): the server sends each audience its own projection.
 *
 * Players and the TV only get what they may see (a secret GM roll is a bare « the GM is rolling »; a requested roll
 * shows the die and the total, never the difficulty nor the outcome before a reveal); the GM gets the full detail.
 * The list is read again over REST at each (re)connection, so a pending request survives a reconnection (JC-9).
 */
import {useEffect,useMemo,useRef,useState} from 'react';
import {api} from '../api';
import type {Table} from './useTable';

export type GroupRule={ref?:string;numerator?:number;denominator?:number;citation?:{title?:string;source?:string}};
export type GroupSummary={members:number;successes:number|null;required:number|null};
export type HiddenRoll={hidden_roll_id:string;kind:'secret'|'requested'|'group';group_id?:string|null;status:'requested'|'rolled'|'resolved'|'revealed'|'cancelled';
  label?:string;expression?:string;difficulty?:number|null;outcome?:string|null;  // as the rules engine names it: success, failure, or a degree (critical_success…)
  reason?:string;rule_ref?:string|null;
  author_kind:'human'|'ai';target_sub?:string|null;character_ref?:string|null;roll_id?:string|null;replaces?:string|null;replaced_by?:string|null;
  cancel_reason?:string|null;
  // Jets en un clic, lot 3: the sheet roll asked for (« skill/perception »), and a secret request (only the GM sees the die).
  check?:string|null;secret?:boolean;
  // A die for a secret or requested roll; {rule, summary} for a group (GM), its counts once revealed (players).
  result?:{total?:number;dice?:number[];modifier?:number;natural?:number|null;crit?:string|null;outcome_label?:string;outcome_source?:'rules'|'fallback'|'not_judged';rule?:GroupRule|null;summary?:GroupSummary|null}&Partial<GroupSummary>|null;bonus?:number|null;
  created_at:string;updated_at:string;rolled_at?:string|null;resolved_at?:string|null;revealed_at?:string|null;cancelled_at?:string|null};

// The indicator stays up long enough to be seen by the whole table (JC-3, IA-4).
const ROLLING_MS=4000;

export function useHiddenRolls(table:Table,tv=false){
  const {game,base}=table;
  const [rolls,setRolls]=useState<Record<string,HiddenRoll>>({});
  const [rollingAt,setRollingAt]=useState(0),[now,setNow]=useState(Date.now());
  const seen=useRef(new WeakSet<object>());
  const merge=(items:HiddenRoll[])=>setRolls(old=>{const next={...old};for(const item of items){const known=next[item.hidden_roll_id];if(!known||known.updated_at<=item.updated_at)next[item.hidden_roll_id]=item;}return next;});
  useEffect(()=>{if(!game.connected)return;let active=true;
    api(base+'/hidden-rolls?recent=true&limit=200'+(tv?'&view=tv':'')).then(page=>{if(active&&Array.isArray(page?.items))merge(page.items);}).catch(()=>{});
    return()=>{active=false;};
  },[game.connected,base,tv]);
  useEffect(()=>{
    const items:HiddenRoll[]=[];let rolling=false;
    for(const event of game.events){
      if(seen.current.has(event))continue;
      seen.current.add(event);
      if(event.type==='hidden_roll.updated'){items.push(event.payload);if(event.payload.kind==='secret'&&event.payload.status==='rolled')rolling=true;}
      else if(event.type==='hidden_rolls.snapshot'&&Array.isArray(event.payload?.items))items.push(...event.payload.items);
      // A GM-only roll outside the hidden-roll flow reaches the table as this bare signal.
      else if(event.type==='gm.rolling')rolling=true;
    }
    if(items.length)merge(items);
    if(rolling){setRollingAt(Date.now());setNow(Date.now());}
  },[game.events]);
  useEffect(()=>{if(!rollingAt)return;const timer=setTimeout(()=>setNow(Date.now()),ROLLING_MS+50);return()=>clearTimeout(timer);},[rollingAt]);
  const items=useMemo(()=>Object.values(rolls).sort((a,b)=>a.created_at.localeCompare(b.created_at)),[rolls]);
  return {items,rolling:now-rollingAt<ROLLING_MS,waiting:items.filter(item=>item.kind==='requested'&&item.status==='requested'),merge};
}
export type HiddenRolls=ReturnType<typeof useHiddenRolls>;
