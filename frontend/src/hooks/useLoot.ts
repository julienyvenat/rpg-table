/** Écran du butin (CDC Butin, lot 1) : partages en cours et derniers résultats, relus en REST à chaque (re)connexion
 * puis suivis par `loot.updated`. Le serveur n'envoie d'un objet que nom, description, quantité, poids et « identifié ». */
import {useEffect,useMemo,useRef,useState} from 'react';
import {api} from '../api';
import type {Table} from './useTable';

export type LootItem={item_id:string;name:string;description?:string;quantity:number;weight_lb?:number|null;identified:boolean;assigned_to?:string|null};
export type LootRoll={character_ref:string;total:number};
export type LootOutcome={to:string;rounds:LootRoll[][];status:'pending'|'done'|'skipped';encumbrance?:string};
export type LootShare={share_id:string;loot_id:string;title:string;status:'open'|'resolving'|'shared';coins:Record<string,number>;coin_mode:'purse'|'split';
  items:LootItem[];claims:Record<string,string[]>;ready:string[];outcome:Record<string,LootOutcome>|null;split:Record<string,{each:number;to:string[];paid:string[]}>|null;
  lang:'en'|'fr';created_at:string;updated_at:string;shared_at:string|null};

export function useLoot(table:Table){
  const {game,base}=table;
  const [shares,setShares]=useState<Record<string,LootShare>>({});
  const seen=useRef(new WeakSet<object>());
  const merge=(items:LootShare[])=>setShares(old=>{const next={...old};for(const item of items){const known=next[item.share_id];if(!known||known.updated_at<=item.updated_at)next[item.share_id]=item;}return next;});
  useEffect(()=>{if(!game.connected)return;let active=true;
    api(base+'/loot-shares').then(page=>{if(active&&Array.isArray(page?.items))merge(page.items);}).catch(()=>{});
    return()=>{active=false;};
  },[game.connected,base]);
  useEffect(()=>{
    const items:LootShare[]=[];
    for(const event of game.events){if(seen.current.has(event))continue;seen.current.add(event);if(event.type==='loot.updated')items.push(event.payload);}
    if(items.length)merge(items);
  },[game.events]);
  const items=useMemo(()=>Object.values(shares).sort((a,b)=>a.created_at.localeCompare(b.created_at)),[shares]);
  return {items,open:items.filter(item=>item.status!=='shared'),last:items.filter(item=>item.status==='shared').slice(-1)[0],merge};
}
export type Loot=ReturnType<typeof useLoot>;
