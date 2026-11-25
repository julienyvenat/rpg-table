/** Rules engine at the table (lot 9): game clock, active conditions and the effects referred to the GM (RM-31).
 *  Nothing here knows a game system: labels and texts come from rpg-rules through the table. */
import {useCallback,useEffect,useState} from 'react';
import {api} from '../api';
import {label} from '../modes';
import type {Table} from '../hooks/useTable';

type Referral={id:string;seq:number;status:'open'|'decided'|'dismissed';reason:string;label:string|null;subject:string|null;action_kind:string;
  referral:{rules?:{ref:string;title?:string;page?:number;text_md?:string}[]};decision:string|null;created_at:string};

const REASONS:Record<string,string>={recipe_not_validated:'Règle pas encore traduite',condition_not_encoded:'État non traduit',
  insufficient_context:'Contexte insuffisant',unsupported_action:'Action non prise en charge',rules_unavailable:'Moteur de règles injoignable',
  invalid_request:'Demande refusée par le moteur',rule_not_validated:'Durée non validée',activity_not_encoded:'Activité inconnue',
  duration_not_encoded:'Durée spéciale',house_rules_not_supported:'Règles maison',out_of_range:'Hors de portée',
  focus_unidentified:'Focaliseur à confirmer',material_unidentified:'Composante à confirmer',dice_not_supported:'Dés non pris en charge'};

/** Seconds of game time as days and hours, like a wall clock. */
export function clockText(seconds:number|null|undefined){
  if(seconds===null||seconds===undefined)return '—';
  const day=Math.floor(seconds/86400)+1,rest=seconds%86400;
  const pad=(n:number)=>String(n).padStart(2,'0');
  return `Jour ${day} · ${pad(Math.floor(rest/3600))}:${pad(Math.floor(rest%3600/60))}:${pad(rest%60)}`;
}

export function GameClock({table}:{table:Table}){
  const clock=table.game.snapshot?.clock;
  if(!clock||!clock.visible)return null;
  return <span className="game-clock" title="Horloge de jeu">🕰 {clockText(clock.seconds)}</span>;
}

export function RulesPanel({table,readonly=false}:{table:Table;readonly?:boolean}){
  const {game,base}=table;
  const snapshot=game.snapshot!;
  const [items,setItems]=useState<Referral[]>([]),[drafts,setDrafts]=useState<Record<string,string>>({}),[rest,setRest]=useState(false),[expired,setExpired]=useState<string[]>([]);
  const load=useCallback(()=>api(base+'/referrals?limit=50').then(value=>setItems(Array.isArray(value?.items)?value.items:[])).catch(()=>{}),[base]);
  const last=game.events.at(-1);
  useEffect(()=>{load();},[load]);
  useEffect(()=>{if(last?.type==='rules.referral')load();},[last,load]);
  const clock=async(body:Record<string,unknown>)=>{
    const result=await table.mutate('/clock',{expected_version:game.snapshot!.version,lang:table.lang,...body});
    if(result){setRest(Boolean(result.ask_rest));setExpired((result.expired||[]).map((e:any)=>`${names[e.creature]||'?'} : ${e.condition}`));}
  };
  const decide=async(item:Referral,status:'decided'|'dismissed')=>{
    if(await table.mutate(`/referrals/${item.id.replace('referral/','')}/decision`,{decision:drafts[item.id]||(status==='dismissed'?'Ignoré':'Tranché'),status}))load();
  };
  const names=Object.fromEntries(snapshot.tokens.map(t=>[t.id,label(t.name)]));
  const conditions=snapshot.tokens.flatMap(t=>(t.rules?.conditions||[]).map((c:any)=>({token:label(t.name),id:c.id as string,level:c.level as number|null})));
  const open=items.filter(i=>i.status==='open');
  return <section className="panel rules-panel" aria-label="Règles">
    <div className="section-title"><h2>Règles</h2><span>{clockText(snapshot.clock?.seconds)}{snapshot.clock&&!snapshot.clock.visible?' · cachée aux joueurs':''}</span></div>
    {!readonly&&<div className="controls clock-controls">
      {[['+1 round',{duration:{amount:1,unit:'round'}}],['+1 min',{duration:{amount:1,unit:'minute'}}],['+10 min',{duration:{amount:10,unit:'minute'}}],['+1 h',{duration:{amount:1,unit:'hour'}}],['+8 h',{duration:{amount:8,unit:'hour'}}]].map(([text,body])=>
        <button key={text as string} className="quiet" disabled={table.busy} onClick={()=>clock(body as Record<string,unknown>)}>{text as string}</button>)}
      <button className="quiet" disabled={table.busy} onClick={()=>clock({visible:!snapshot.clock?.visible})}>{snapshot.clock?.visible?'Cacher l’horloge':'Montrer l’horloge'}</button>
    </div>}
    {rest&&!readonly&&<aside className="advice"><strong>Du temps a passé : proposer un repos ?</strong>
      <div className="controls"><button onClick={()=>{setRest(false);clock({rest:'short'});}}>Repos court</button><button onClick={()=>{setRest(false);clock({rest:'long'});}}>Repos long</button><button className="quiet" onClick={()=>setRest(false)}>Non</button></div></aside>}
    {expired.length>0&&<p className="muted small">États terminés : {expired.join(', ')}</p>}
    {conditions.length>0&&<><h3>États actifs</h3><ul className="list">{conditions.map((c,i)=><li key={i}><span>{c.token}</span><small>{c.id.replace('condition/','')}{c.level?` (niveau ${c.level})`:''}</small></li>)}</ul></>}
    <h3>Renvoyé au MJ {open.length>0&&<b className="badge">{open.length}</b>}</h3>
    {items.length===0?<p className="muted small">Aucun effet renvoyé au MJ pour l’instant.</p>:
    <ul className="referrals">{items.map(item=><li key={item.id} className={'referral '+item.status}>
      <div><strong>{item.label||item.subject||item.action_kind}</strong> · <span>{REASONS[item.reason]||item.reason}</span>{item.status!=='open'&&<small> · {item.status==='decided'?'tranché':'ignoré'}</small>}</div>
      {(item.referral.rules||[]).slice(0,1).map(rule=><details key={rule.ref}><summary>{rule.title||rule.ref}{rule.page?` · p. ${rule.page}`:''}</summary><p className="rule-text">{rule.text_md}</p></details>)}
      {item.decision&&<p className="small">Décision : {item.decision}</p>}
      {!readonly&&item.status==='open'&&<div className="controls"><input aria-label="Décision du MJ" placeholder="Ce que vous décidez" maxLength={2000} value={drafts[item.id]||''} onChange={e=>setDrafts({...drafts,[item.id]:e.target.value})}/>
        <button disabled={table.busy} onClick={()=>decide(item,'decided')}>Tranché</button><button className="quiet" disabled={table.busy} onClick={()=>decide(item,'dismissed')}>Ignorer</button></div>}
    </li>)}</ul>}
    {readonly&&<p className="muted small">Ces effets n’ont pas de règle traduite ou n’ont pu être résolus : ils restent à traduire avant les prochaines parties.</p>}
  </section>;
}
