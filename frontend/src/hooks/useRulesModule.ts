/** Module de règles de la campagne (CDC Systèmes de règles multiples, SR-3 et SR-12), lu par la table dans rpg-rules :
 *  pastilles d'action, repos, dés, caractéristiques, compétences et pièces. Rien ici ne connaît un système de jeu ;
 *  tant que le module n'est pas lu (ou en texte seul), les listes sont vides. */
import {useEffect,useState} from 'react';
import {api} from '../api';
import type {Table} from './useTable';

type Labelled={id:string;label:string};
export type Pip=Labelled&{count:number;timing:'own_turn'|'any_time'};
export type RulesModule={available:boolean;per_turn:Pip[];movement:{label:string}|null;rests:(Labelled&{unit:string})[];
  dice:{count:number;faces:number}|null;modes:Labelled[];degrees:Labelled[];natural_results:Record<string,Record<string,Labelled>>;
  natural_always:Record<string,Labelled>;abilities:(Labelled&{abbreviation:string})[];saves:Labelled[];skills:(Labelled&{ability:string})[];
  coins:{id:string;value:number;name:string;abbreviation:string}[];change:string[];meters_per_foot:number|null};
export const NO_MODULE:RulesModule={available:false,per_turn:[],movement:null,rests:[],dice:null,modes:[],degrees:[],natural_results:{},
  natural_always:{},abilities:[],saves:[],skills:[],coins:[],change:[],meters_per_foot:null};
// One read per table and language, shared by every panel; a failed read is asked again next time.
const reads=new Map<string,Promise<any>>();

export function useRulesModule(table:Pick<Table,'base'|'lang'>){
  const [module,setModule]=useState<RulesModule>(NO_MODULE),[attempt,setAttempt]=useState(0);
  useEffect(()=>{let live=true;
    const url=`${table.base}/rules/module?lang=${table.lang}`;
    if(!reads.has(url))reads.set(url,api(url).then(value=>{if(!value?.available)reads.delete(url);return value;},error=>{reads.delete(url);throw error;}));
    reads.get(url)!.then(value=>{if(live&&value)setModule({...NO_MODULE,...value});}).catch(()=>{});
    return()=>{live=false;};},[table.base,table.lang,attempt]);
  // Not readable yet (rpg-rules down at page load): ask again every 30 s while the panel is shown.
  useEffect(()=>{if(module.available)return;const timer=setTimeout(()=>setAttempt(n=>n+1),30000);return()=>clearTimeout(timer);},[module.available,attempt]);
  return module;
}
