/** Rules engine at the table (lot 9): game clock, active conditions and the effects referred to the GM (RM-31).
 *  Nothing here knows a game system: labels and texts come from rpg-rules through the table. */
import {useCallback,useEffect,useState} from 'react';
import {api} from '../api';
import {label,pretty} from '../modes';
import type {Table} from '../hooks/useTable';
import {useRulesModule,type RulesModule} from '../hooks/useRulesModule';

type Referral={id:string;seq:number;status:'open'|'decided'|'dismissed';reason:string;label:string|null;subject:string|null;action_kind:string;
  referral:{rules?:{ref:string;title?:string;page?:number;text_md?:string}[]};decision:string|null;created_at:string};

const REASONS:Record<string,string>={recipe_not_validated:'Règle pas encore traduite',condition_not_encoded:'État non traduit',
  insufficient_context:'Contexte insuffisant',unsupported_action:'Action non prise en charge',rules_unavailable:'Moteur de règles injoignable',
  rules_absent:'Règles absentes de la plateforme',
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

/** Players only see a visible clock; the GM always keeps it at the top of the view (MJ-8). */
export function GameClock({table,gm=false}:{table:Table;gm?:boolean}){
  const clock=table.game.snapshot?.clock;
  if(!clock||!clock.visible&&!gm)return null;
  return <span className="game-clock" title="Horloge de jeu">🕰 {clockText(clock.seconds)}{gm&&!clock.visible?' · cachée aux joueurs':''}</span>;
}

/** One clock command at a time: ellipse, rest or round; keeps what the rules engine answered (expired states, rest question). */
export function useClock(table:Table){
  const {game}=table;
  const [ask,setAsk]=useState(false),[expired,setExpired]=useState<string[]|null>(null),[referral,setReferral]=useState(false);
  const names=Object.fromEntries((game.snapshot?.tokens||[]).map(t=>[t.id,label(t.name)]));
  const advance=async(body:Record<string,unknown>)=>{
    const result=await table.mutate('/clock',{expected_version:game.snapshot!.version,lang:table.lang,...body});
    if(!result)return null;
    setReferral(result.outcome==='gm_referral');
    setAsk(Boolean(result.ask_rest));
    setExpired([...(result.expired||[]),...(result.ended||[])].map((e:any)=>`${names[e.creature]||'?'} : ${pretty(String(e.condition||''))}`));
    return result;
  };
  return {advance,ask,dismiss:()=>setAsk(false),expired,referral};
}

export function RulesPanel({table,readonly=false,steps=true}:{table:Table;readonly?:boolean;steps?:boolean}){
  const {game,base}=table;
  const snapshot=game.snapshot!;
  const [items,setItems]=useState<Referral[]>([]),[drafts,setDrafts]=useState<Record<string,string>>({});
  const clock=useClock(table);
  const load=useCallback(()=>api(base+'/referrals?limit=50').then(value=>setItems(Array.isArray(value?.items)?value.items:[])).catch(()=>{}),[base]);
  const last=game.events.at(-1);
  useEffect(()=>{load();},[load]);
  useEffect(()=>{if(last?.type==='rules.referral')load();},[last,load]);
  const decide=async(item:Referral,status:'decided'|'dismissed')=>{
    if(await table.mutate(`/referrals/${item.id.replace('referral/','')}/decision`,{decision:drafts[item.id]||(status==='dismissed'?'Ignoré':'Tranché'),status}))load();
  };
  const conditions=snapshot.tokens.flatMap(t=>(t.rules?.conditions||[]).map((c:any)=>({token:label(t.name),id:c.id as string,level:c.level as number|null})));
  const open=items.filter(i=>i.status==='open'),rests=useRulesModule(table).rests;
  return <section className="panel rules-panel" aria-label="Règles">
    <div className="section-title"><h2>Règles</h2><span>{clockText(snapshot.clock?.seconds)}{snapshot.clock&&!snapshot.clock.visible?' · cachée aux joueurs':''}</span></div>
    {!readonly&&<div className="controls clock-controls">
      {steps&&[['+1 round',{duration:{amount:1,unit:'round'}}],['+1 min',{duration:{amount:1,unit:'minute'}}],['+10 min',{duration:{amount:10,unit:'minute'}}],['+1 h',{duration:{amount:1,unit:'hour'}}],['+8 h',{duration:{amount:8,unit:'hour'}}]].map(([text,body])=>
        <button key={text as string} className="quiet" disabled={table.busy} onClick={()=>clock.advance(body as Record<string,unknown>)}>{text as string}</button>)}
      <button className="quiet" disabled={table.busy} onClick={()=>clock.advance({visible:!snapshot.clock?.visible})}>{snapshot.clock?.visible?'Cacher l’horloge':'Montrer l’horloge'}</button>
    </div>}
    {!readonly&&<RestQuestion clock={clock} rests={rests}/>}
    {clock.expired!==null&&clock.expired.length>0&&<p className="muted small">États terminés : {clock.expired.join(', ')}</p>}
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

/** « À l'ellipse, question sur le repos » (décision du 24/11): the rest is taken within the time already passed. */
function RestQuestion({clock,rests}:{clock:ReturnType<typeof useClock>;rests:RulesModule['rests']}){
  if(!clock.ask||!rests.length)return null;
  return <aside className="advice" role="status"><strong>Du temps a passé : proposer un repos ?</strong>
    <div className="controls">{rests.map(rest=><button key={rest.id} onClick={()=>{clock.dismiss();clock.advance({rest:rest.id,seconds:0});}}>{rest.label}</button>)}<button className="quiet" onClick={clock.dismiss}>Non</button></div></aside>;
}

const ELLIPSES:[string,{amount:number;unit:string}][]=[['10 minutes',{amount:10,unit:'minute'}],['1 heure',{amount:1,unit:'hour'}],['8 heures',{amount:8,unit:'hour'}],['1 jour',{amount:1,unit:'day'}]];

/** PI-9: no extra mode. In narration the GM jumps time (ellipse) or lets the party rest; the clock moves through
 *  rpg-rules, which ends the expired states, and the view lists them. */
export function TimePanel({table}:{table:Table}){
  const snapshot=table.game.snapshot!;
  const clock=useClock(table),rests=useRulesModule(table).rests;
  const [amount,setAmount]=useState(2),[unit,setUnit]=useState('hour'),[span,setSpan]=useState<[number,number]|null>(null);
  const now=snapshot.clock?.seconds??0;
  const run=async(body:Record<string,unknown>)=>{const result=await clock.advance(body);if(result?.clock)setSpan([now,result.clock.seconds]);};
  return <section className="panel time-panel" aria-label="Repos et ellipse">
    <div className="section-title"><h2>Le temps passe</h2><span>{clockText(now)}</span></div>
    <h3>Ellipse</h3>
    <div className="controls clock-controls">{ELLIPSES.map(([text,duration])=><button key={text} className="secondary" disabled={table.busy} onClick={()=>run({duration})}>+ {text}</button>)}</div>
    <form className="fields ellipse-form" onSubmit={e=>{e.preventDefault();run({duration:{amount,unit}});}}>
      <label>Durée<input type="number" min={1} max={999} required value={amount} onChange={e=>setAmount(Number(e.target.value))}/></label>
      <label>Unité<select value={unit} onChange={e=>setUnit(e.target.value)}><option value="minute">minutes</option><option value="hour">heures</option><option value="day">jours</option></select></label>
      <button className="secondary" disabled={table.busy}>Faire l’ellipse</button></form>
    {rests.length>0&&<><h3>Repos</h3>
    <div className="controls">{rests.map(rest=><button key={rest.id} disabled={table.busy} onClick={()=>run({rest:rest.id})}>{rest.label}</button>)}</div></>}
    <RestQuestion clock={clock} rests={rests}/>
    {clock.referral&&<p role="alert">Le moteur de règles ne connaît pas cette durée : avancez l’horloge à la main.</p>}
    {clock.expired!==null&&!clock.referral&&<div className="time-result" role="status">
      {span&&<p className="small">{clockText(span[0])} → <strong>{clockText(span[1])}</strong></p>}
      {clock.expired.length?<><p className="small">États expirés :</p><ul className="list">{clock.expired.map((e,i)=><li key={i}><span>{e}</span></li>)}</ul></>:<p className="muted small">Aucun état n’a expiré.</p>}
    </div>}
    <p className="muted small">Commerce : il passe par l’inventaire et la bourse de la fiche de chaque joueur.</p>
  </section>;
}
