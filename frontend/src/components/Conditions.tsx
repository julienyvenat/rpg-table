/** États sur les jetons (CDC États, lot 2): picker, list with detail on tap, and the GM's reveal/remove.
 *  Nothing here knows a game system (ET-0): names, effects, abilities and round length come from rpg-rules
 *  through the table; players only ever receive the conditions they may see (filtered by the server). */
import {useEffect,useState} from 'react';
import {api} from '../api';
import {label} from '../modes';
import type {Table} from '../hooks/useTable';
import type {Snapshot,Token} from '../types';
import {RealDice,RollNotices} from './RulesRolls';

export type ConditionInfo={id:string;name:string;text_md:string;executable:boolean;effects:string[];end_triggers:string[]};
export type Catalog={available:boolean;byId:Record<string,ConditionInfo>;list:ConditionInfo[];abilities:{id:string;name:string}[];roundSeconds:number|null};
const EMPTY:Catalog={available:false,byId:{},list:[],abilities:[],roundSeconds:null};

export function useConditionCatalog(table:Table){
  const [catalog,setCatalog]=useState<Catalog>(EMPTY);
  useEffect(()=>{let live=true;
    api(`${table.base}/conditions/catalog?lang=${table.lang}`).then(value=>{if(!live||!value)return;
      const list=(value.conditions||[]) as ConditionInfo[];
      setCatalog({available:Boolean(value.available),list,byId:Object.fromEntries(list.map(c=>[c.id,c])),abilities:value.abilities||[],roundSeconds:value.round_seconds??null});
    }).catch(()=>{});
    return()=>{live=false;};},[table.base,table.lang]);
  return catalog;
}

type Active={id:string;level?:number|null;instance?:string;source?:string|null;parent?:string|null;expires_at?:number|null};
const keyOf=(c:Active)=>c.instance||`${c.id}#${c.source||''}`;
const nameOf=(catalog:Catalog,id:string)=>catalog.byId[id]?.name||id.split('/').at(-1)||id;

export function remaining(condition:Active,clock:number|null|undefined,round:number|null){
  if(condition.expires_at==null||clock==null)return null;
  const left=Math.max(0,condition.expires_at-clock);
  if(round&&left<=round*100){const n=Math.ceil(left/round);return `${n} round${n>1?'s':''} restant${n>1?'s':''}`;}
  return left>=3600?`${Math.round(left/360)/10} h restantes`:`${Math.ceil(left/60)} min restantes`;
}

/** Conditions of one token, each with its detail on tap (ET-13, ET-14). */
export function ConditionList({token,snapshot,catalog,empty}:{token?:Token;snapshot:Snapshot;catalog:Catalog;empty?:string}){
  const conditions=((token?.rules?.conditions||[]) as Active[]).filter(c=>!c.parent);
  if(!conditions.length)return empty?<p className="muted small">{empty}</p>:null;
  return <ul className="conditions-list" aria-label={`États de ${token?label(token.name):'?'}`}>{conditions.map(c=>{
    const info=catalog.byId[c.id],meta=(token!.rules as any)?.condition_meta?.[keyOf(c)]||{};
    const from=snapshot.tokens.find(t=>t.id===(meta.source||c.source));
    return <li key={keyOf(c)} className={'condition'+(meta.visibility==='hidden'?' hidden':'')}><details>
      <summary><b>{nameOf(catalog,c.id)}</b>{c.level?` · niveau ${c.level}`:''}{meta.visibility==='hidden'?' · caché aux joueurs':''}</summary>
      <p className="small effect">{info?.effects.join(' · ')||info?.text_md.replace(/[#*_>]/g,'').slice(0,300)||'Effet décrit par les règles du jeu.'}</p>
      <p className="small duration">Durée : {remaining(c,snapshot.clock?.seconds,catalog.roundSeconds)||info?.end_triggers.join(' · ')||'jusqu’à ce qu’il soit retiré'}</p>
      <p className="small source">Source : {from?label(from.name):c.source||(meta.posed_by==='player'?'un joueur':'le MJ')}</p>
    </details></li>;})}</ul>;
}

const OUTCOMES:Record<string,string>={saved:'Sauvegarde réussie : l’état n’est pas posé.',applied:'État posé.',immune:'La cible est immunisée.',
  referral:'Renvoyé au MJ : les règles ne peuvent pas trancher.',unavailable:'Moteur de règles injoignable : le MJ décide.',dice:'Lancez votre dé de sauvegarde.'};

function outcome(result:any){
  if(!result)return '';
  if(result.manual)return OUTCOMES.applied;
  const rules=result.rules||{};
  if(result.outcome==='roll_required')return OUTCOMES.dice;
  if(result.outcome==='gm_referral')return rules.referral?.reason==='rules_unavailable'?OUTCOMES.unavailable:OUTCOMES.referral;
  if((rules.notes||[]).some((n:any)=>n.code==='saved'))return OUTCOMES.saved;
  if((rules.effects||[]).some((e:any)=>e.brick==='effect.condition_immunity'))return OUTCOMES.immune;
  return OUTCOMES.applied;
}

/** « Poser un état » (ET-1): the GM on any token, a player from their own character (`source`). */
export function PoseCondition({table,catalog,gm,source}:{table:Table;catalog:Catalog;gm:boolean;source?:string}){
  const snapshot=table.game.snapshot!;
  const targets=snapshot.tokens.filter(t=>gm||t.visibility==='public');
  const choices=catalog.list.filter(c=>c.executable||gm);
  const [target,setTarget]=useState(''),[condition,setCondition]=useState(''),[ability,setAbility]=useState(''),[dc,setDc]=useState(10);
  const [hidden,setHidden]=useState(false),[from,setFrom]=useState(source||''),[message,setMessage]=useState(''),[pending,setPending]=useState<any>(null),[last,setLast]=useState<any>(null);
  const unavailable=!catalog.available||message===OUTCOMES.unavailable;
  const submit=async(extra:Record<string,unknown>={})=>{
    const body:Record<string,unknown>={expected_version:snapshot.version,target,condition,lang:table.lang,
      visibility:gm&&hidden?'hidden':'known',...(from||source?{source:source||from}:{}),...(ability?{save:{ability,dc}}:{}),...extra};
    const result=await table.mutate('/conditions',body);
    if(!result)return;
    setPending(result.outcome==='roll_required'?{body,rolls:result.rules?.rolls||[]}:null);
    setLast(result);
    setMessage(outcome(result));
  };
  if(!targets.length)return null;
  return <section className="panel pose-condition" aria-label="Poser un état">
    <h2>Poser un état</h2>
    <form className="fields" onSubmit={e=>{e.preventDefault();submit();}}>
      <label>Cible<select required value={target} onChange={e=>setTarget(e.target.value)}><option value="">Choisir…</option>
        {targets.map(t=><option key={t.id} value={t.id}>{label(t.name)}{t.visibility==='gm'?' (caché)':''}</option>)}</select></label>
      <label>État{choices.length?<select required value={condition} onChange={e=>setCondition(e.target.value)}><option value="">Choisir…</option>
        {choices.map(c=><option key={c.id} value={c.id}>{c.name}{c.executable?'':' (non traduit)'}</option>)}</select>
        :<input required placeholder="condition/…" pattern="[a-z0-9]+/[a-z0-9_-]+" value={condition} onChange={e=>setCondition(e.target.value)}/>}</label>
      {gm&&<label>Source<select value={from} onChange={e=>setFrom(e.target.value)}><option value="">Le MJ</option>
        {snapshot.tokens.map(t=><option key={t.id} value={t.id}>{label(t.name)}</option>)}</select></label>}
      {catalog.abilities.length>0&&<label>Sauvegarde<select value={ability} onChange={e=>setAbility(e.target.value)}><option value="">Aucune</option>
        {catalog.abilities.map(a=><option key={a.id} value={a.id}>{a.name}</option>)}</select></label>}
      {ability&&<label>DD<input type="number" min={0} max={100} value={dc} onChange={e=>setDc(Number(e.target.value))}/></label>}
      {gm&&<label className="check"><input type="checkbox" checked={hidden} onChange={e=>setHidden(e.target.checked)}/>Caché aux joueurs</label>}
      <div className="controls"><button disabled={table.busy||!target||!condition}>Poser</button>
        {gm&&unavailable&&<button type="button" className="secondary" disabled={table.busy||!target||!condition} onClick={()=>submit({manual:true,save:undefined})}>Poser sans les règles</button>}</div>
    </form>
    {pending&&<RealDice rolls={pending.rolls} notices={last?.notices} reroll={last?.reroll} busy={table.busy}
      onSubmit={rolls=>submit({...pending.body,dice:'manual',rolls})}/>}
    {!pending&&<RollNotices notices={last?.notices}/>}
    {message&&<p className="small" role="status">{message}</p>}
  </section>;
}

/** The GM's reveal and remove, sent by the map's condition detail (`condition-reveal`, `condition-remove`). */
export function useConditionActions(table:Table){
  const run=async(route:string,detail:any)=>{
    const result=await table.mutate('/conditions/'+route,{expected_version:detail.expected_version,token_id:detail.token_id,instance:detail.instance,lang:table.lang});
    if(route==='remove'&&result?.outcome==='gm_referral'&&result.rules?.referral?.reason==='rules_unavailable'){
      // rpg-rules cannot answer: the GM's decision is applied by hand (CDC États §7).
      await table.mutate('/conditions/remove',{expected_version:table.game.snapshot!.version,token_id:detail.token_id,instance:detail.instance,manual:true});
    }
  };
  return {reveal:(detail:any)=>run('reveal',detail),remove:(detail:any)=>run('remove',detail)};
}

/** Concentration of a caster (ET-7): the GM, or the caster's player, declares it broken; rpg-rules ends what depended on it. */
export function Concentration({table,token,pill=false}:{table:Table;token?:Token;pill?:boolean}){
  const spell=token?.rules?.concentrating_on;
  if(!token||!spell)return null;
  // Carte de tour (YVE-553) : une pastille, seulement si la concentration est active.
  if(pill)return <span className="chip concentration-pill" role="status">Concentration : {spell.split('/').at(-1)}{' '}
    <button type="button" className="quiet small" aria-label="Rompre la concentration" disabled={table.busy} onClick={()=>table.mutate('/concentration/end',
      {expected_version:table.game.snapshot!.version,token_id:token.id,lang:table.lang})}>✕</button></span>;
  return <p className="small concentration">Concentration : {spell.split('/').at(-1)}{' '}
    <button type="button" className="secondary" disabled={table.busy} onClick={()=>table.mutate('/concentration/end',
      {expected_version:table.game.snapshot!.version,token_id:token.id,lang:table.lang})}>Rompre la concentration</button></p>;
}

type Due={creature:string;condition:string;instance:string;expires_at:number|null;due:number;hidden:boolean};

/** Durations of an hour or more that ran out (ET-9): the GM is told and decides; nothing is removed on its own. */
export function DueConditions({table,catalog,remove}:{table:Table;catalog:Catalog;remove?:(detail:any)=>Promise<void>}){
  const snapshot=table.game.snapshot!;
  const [items,setItems]=useState<Due[]>([]),[kept,setKept]=useState<string[]>([]);
  const last=table.game.events.at(-1);
  useEffect(()=>{let live=true;
    if(!last||['conditions.due','state.updated'].includes(last.type))
      api(`${table.base}/conditions/due`).then(page=>{if(live&&Array.isArray(page?.items))setItems(page.items);}).catch(()=>{});
    return()=>{live=false;};},[last,table.base]);
  const shown=items.filter(i=>!kept.includes(i.instance));
  const casters=snapshot.tokens.filter(t=>t.rules?.concentrating_on);
  if(!shown.length&&!casters.length)return null;
  return <section className="panel due-conditions" aria-label="Durées écoulées">
    <h2>Durées et concentration</h2>
    {shown.length>0&&<ul className="list">{shown.map(item=>{const who=snapshot.tokens.find(t=>t.id===item.creature);
      return <li key={item.instance} className={item.hidden?'hidden':''}><span><b>{nameOf(catalog,item.condition)}</b> sur {who?label(who.name):'?'} : durée écoulée{item.hidden?' (caché)':''}. À vous de décider.</span>
        <span className="controls">{remove&&<button type="button" disabled={table.busy} onClick={()=>remove({expected_version:snapshot.version,token_id:item.creature,instance:item.instance})}>Retirer</button>}
          <button type="button" className="secondary" onClick={()=>setKept(old=>[...old,item.instance])}>Garder</button></span></li>;})}</ul>}
    {casters.map(t=><div key={t.id}><span className="small">{label(t.name)}</span><Concentration table={table} token={t}/></div>)}
  </section>;
}
