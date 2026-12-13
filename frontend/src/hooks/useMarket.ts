/** Étal du marchand (CDC Butin, lot 4) : étals ouverts et derniers fermés, relus en REST à chaque (re)connexion puis
 * suivis par `market.updated`. Un joueur ne reçoit ni stock caché, ni difficulté de marchandage, ni référence. */
import {useEffect,useMemo,useRef,useState} from 'react';
import {api} from '../api';
import type {Table} from './useTable';

export type MarketLine={line_id:string;name:string;description?:string;quantity:number;weight_lb?:number|null;price_cp:number|null;refused:boolean;hidden?:boolean};
export type MarketQuote={name:string;holder:string;quantity:number;price_cp:number|null;refused:boolean};
export type MarketHaggle={character_ref:string;side:'buy'|'sell';target:string;skill:string;total:number|null;success:boolean;price_cp:number;new_price_cp:number};
export type MarketTrade={operation_id:string;side:'buy'|'sell';target:string;name:string;character_ref:string|null;payer:'character'|'party';quantity:number;price_cp:number;status:'pending'|'done';created_at:string};
export type MarketStall={stall_id:string;merchant:string;status:'open'|'closed';buys:boolean;stock:MarketLine[];quotes:Record<string,MarketQuote>;
  haggles:MarketHaggle[];trades:MarketTrade[];lang:'en'|'fr';created_at:string;updated_at:string;haggle_dc?:number|null};

export function useMarket(table:Table){
  const {game,base}=table;
  const [stalls,setStalls]=useState<Record<string,MarketStall>>({});
  const seen=useRef(new WeakSet<object>());
  const merge=(items:MarketStall[])=>setStalls(old=>{const next={...old};for(const item of items){const known=next[item.stall_id];if(!known||known.updated_at<=item.updated_at)next[item.stall_id]=item;}return next;});
  useEffect(()=>{if(!game.connected)return;let active=true;
    api(base+'/market-stalls').then(page=>{if(active&&Array.isArray(page?.items))merge(page.items);}).catch(()=>{});
    return()=>{active=false;};
  },[game.connected,base]);
  useEffect(()=>{
    const items:MarketStall[]=[];
    for(const event of game.events){if(seen.current.has(event))continue;seen.current.add(event);if(event.type==='market.updated')items.push(event.payload);}
    if(items.length)merge(items);
  },[game.events]);
  const items=useMemo(()=>Object.values(stalls).sort((a,b)=>a.created_at.localeCompare(b.created_at)),[stalls]);
  return {items,open:items.filter(item=>item.status==='open'),merge};
}
export type Market=ReturnType<typeof useMarket>;
