/** Named characters (and, for the GM, campaign creatures) for forms, chat names and dice (NAS form choices). */
import {useCallback,useEffect,useRef,useState} from 'react';
import {api} from '../api';
import type {Table} from './useTable';

export type Choice={ref:string;label:string;kind:string};

export function useChoices(table:Table){
  const {base,lang,context}=table;
  const [choices,setChoices]=useState<Choice[]>([]),[error,setError]=useState(false),[more,setMore]=useState<number|null>(null);
  const epoch=useRef(0);
  const load=useCallback(async(offset=0)=>{const current=++epoch.current;if(!offset){setChoices([]);setMore(null);}
    try{const page=await api(base+'/form-choices?lang='+lang+'&offset='+offset);if(current!==epoch.current)return;
      setChoices(old=>[...new Map([...(offset?old:[]),...(page?.items||[])].map((item:Choice)=>[item.ref,item])).values()]);setMore(page?.next_offset??null);setError(false);}
    catch{if(current===epoch.current)setError(true);}},[base,lang]);
  const ready=Boolean(context?.table_ready&&context.presence_ready&&!context.tv);
  // YVE-539 : un personnage arrivé dans la partie (ou pendant que l'onglet était caché) entre dans la liste sans rafraîchir.
  const seated=(context?.participants||[]).map(p=>p.character_ref).filter(Boolean).sort().join(' ');
  useEffect(()=>{if(ready)void load();else{epoch.current++;setChoices([]);setMore(null);}return()=>{epoch.current++;};},[ready,context?.role,seated,load]);
  useEffect(()=>{if(!ready)return;const again=()=>void load();window.addEventListener('table-resync',again);return()=>window.removeEventListener('table-resync',again);},[ready,load]);
  const names=Object.fromEntries(choices.map(choice=>[choice.ref,choice.label]));
  return {choices,error,more,load,names};
}
