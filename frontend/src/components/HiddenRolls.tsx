/** Hidden rolls on screen (CDC « Jets cachés », lots 1-3).
 *
 * `TableRolls` (players, TV): « Le MJ lance les dés… », who is expected to roll, the player's own request with its
 * roll button and the « en attente de la décision du MJ » reminder, then the reveals. It only renders what the
 * server projected for this audience: difficulty and outcome never reach it before a reveal.
 * `GmHiddenRolls` (GM, host console): secret roll, roll requested against a hidden difficulty, full detail (JC-4),
 * « issue narrée », reveal and cancel with a mandatory redo (JC-8). The host of an AI GM may only reveal (IA-5).
 */
import {useState} from 'react';
import {op} from '../modes';
import type {HiddenRoll,HiddenRolls} from '../hooks/useHiddenRolls';
import type {Table} from '../hooks/useTable';

const TEXT={
  fr:{rolling:'Le MJ lance les dés…',waitingFor:(who:string)=>`En attente du jet de ${who}…`,asked:'Le MJ te demande un jet',roll:'Lancer les dés',
    decision:'En attente de la décision du MJ',yourRoll:'Ton jet',revealed:'Jet révélé',dc:'DD',success:'réussite',failure:'échec',against:'contre'},
  en:{rolling:'The GM is rolling the dice…',waitingFor:(who:string)=>`Waiting for ${who}’s roll…`,asked:'The GM asks you for a roll',roll:'Roll the dice',
    decision:'Waiting for the GM’s decision',yourRoll:'Your roll',revealed:'Roll revealed',dc:'DC',success:'success',failure:'failure',against:'against'},
};
const STATUS:Record<HiddenRoll['status'],string>={requested:'Attendu',rolled:'À trancher',resolved:'Issue narrée',revealed:'Révélé',cancelled:'Annulé'};
const time=(value?:string|null)=>value?new Date(value).toLocaleTimeString('fr-FR',{hour:'2-digit',minute:'2-digit',second:'2-digit'}):'';
const signed=(value:number)=>(value>=0?'+':'')+value;

export function TableRolls({table,rolls,nameOf,tv=false}:{table:Table;rolls:HiddenRolls;nameOf:(subject:string)=>string;tv?:boolean}){
  const t=TEXT[table.lang],subject=tv?'':table.me?.subject;
  // One tap, one die: the button waits for the server's answer (a second operation would be refused).
  const [sent,setSent]=useState<string[]>([]);
  const mine=rolls.items.filter(item=>item.kind==='requested'&&item.target_sub===subject&&['requested','rolled'].includes(item.status));
  const others=rolls.waiting.filter(item=>item.target_sub!==subject);
  const revealed=rolls.items.filter(item=>item.status==='revealed').slice(-3).reverse();
  if(!rolls.rolling&&!mine.length&&!others.length&&!revealed.length)return null;
  return <section className={'table-rolls'+(tv?' tv-rolls':'')} aria-label="Jets du MJ">
    {rolls.rolling&&<p className="gm-rolling" role="status" aria-live="polite"><span className="die-icon" aria-hidden="true">🎲</span>{t.rolling}</p>}
    {mine.map(item=>item.status==='requested'
      ?<div key={item.hidden_roll_id} className="roll-request"><strong>{t.asked}{item.label?' · '+item.label:''}</strong><small>{item.expression}</small>
        <button disabled={sent.includes(item.hidden_roll_id)} onClick={()=>{if(table.game.send('hidden_roll.roll',{operation_id:op(),hidden_roll_id:item.hidden_roll_id}))setSent(old=>[...old,item.hidden_roll_id]);}}>{t.roll}</button></div>
      :<p key={item.hidden_roll_id} className="roll-pending" role="status"><strong>{t.yourRoll}{item.label?' · '+item.label:''} : {item.result?.total}</strong><span>⏳ {t.decision}</span></p>)}
    {others.map(item=><p key={item.hidden_roll_id} className="roll-waiting" role="status">⏳ {t.waitingFor(nameOf(item.target_sub||''))}{item.label?' · '+item.label:''}</p>)}
    {revealed.map(item=><p key={item.hidden_roll_id} className="roll-revealed"><strong>{t.revealed}{item.label?' · '+item.label:''}</strong>
      <span>{item.kind==='requested'?nameOf(item.target_sub||'')+' : ':''}{item.result?.total??'—'}{item.difficulty!=null?` ${t.against} ${t.dc} ${item.difficulty}`:''}{item.outcome?' · '+t[item.outcome]:''}</span></p>)}
  </section>;
}

export function GmHiddenRolls({table,rolls,players,host=false}:{table:Table;rolls:HiddenRolls;players:{subject:string;label:string}[];host?:boolean}){
  const send=(type:string,payload:Record<string,unknown>)=>table.game.send(type,{operation_id:op(),...payload});
  const [kind,setKind]=useState<'secret'|'requested'>('secret');
  const [label,setLabel]=useState(''),[expression,setExpression]=useState('1d20'),[difficulty,setDifficulty]=useState(''),[target,setTarget]=useState(''),[reason,setReason]=useState('');
  const [cancelling,setCancelling]=useState(''),[why,setWhy]=useState('');
  const nameOf=(subject?:string|null)=>players.find(p=>p.subject===subject)?.label||'Joueur';
  const create=(e:React.FormEvent)=>{e.preventDefault();
    const payload:Record<string,unknown>={kind,expression,label,reason,lang:table.lang,...(difficulty!==''?{difficulty:Number(difficulty)}:{}),...(kind==='requested'?{target:target||players[0]?.subject}:{})};
    if(send('hidden_roll.create',payload)){setReason('');setDifficulty('');}};
  const items=[...rolls.items].reverse();
  return <section className="panel gm-hidden-rolls" aria-label="Jets cachés"><div className="section-title"><h2>Jets cachés</h2><span>Privé MJ · révélables</span></div>
    {!host&&<form onSubmit={create}>
      <div className="kind-switch" role="radiogroup" aria-label="Qui lance les dés ?">
        <label className="check"><input type="radio" name="hidden-kind" checked={kind==='secret'} onChange={()=>setKind('secret')}/>Jet secret du MJ</label>
        <label className="check"><input type="radio" name="hidden-kind" checked={kind==='requested'} onChange={()=>setKind('requested')}/>Jet demandé à un joueur</label></div>
      <div className="fields">
        <label>Type de jet<input value={label} maxLength={120} placeholder="Perception, Discrétion…" onChange={e=>setLabel(e.target.value)}/></label>
        <label>Expression<input value={expression} maxLength={128} required onChange={e=>setExpression(e.target.value)}/></label>
        <label>{kind==='requested'?'Difficulté cachée':'Difficulté cachée (option)'}<input type="number" min={0} max={1000} value={difficulty} required={kind==='requested'} onChange={e=>setDifficulty(e.target.value)}/></label>
        {kind==='requested'&&<label>Joueur<select value={target} onChange={e=>setTarget(e.target.value)}>{players.map(p=><option key={p.subject} value={p.subject}>{p.label}</option>)}</select></label>}
      </div>
      <label>Raison (MJ seul, jamais révélée)<input value={reason} maxLength={200} placeholder="Le gobelin tente de se cacher…" onChange={e=>setReason(e.target.value)}/></label>
      <button className="secondary" disabled={kind==='requested'&&!players.length}>{kind==='secret'?'Lancer en secret':'Demander le jet'}</button>
    </form>}
    {items.length?<ul className="list hidden-roll-log">{items.map(item=>{
      const open=['requested','rolled','resolved'].includes(item.status);
      return <li key={item.hidden_roll_id} className={'hidden-roll-entry '+item.status}>
        <div className="hidden-roll-head"><strong>{item.kind==='secret'?'Jet secret':'Jet de '+nameOf(item.target_sub)}{item.label?' · '+item.label:''}</strong>
          <span className={'status-tag '+item.status}>{STATUS[item.status]}</span>{item.author_kind==='ai'&&<span className="tag">MJ IA</span>}</div>
        <p className="hidden-roll-detail">{item.result?<>{item.expression} → [{(item.result.dice||[]).join(', ')}] {signed(item.bonus??item.result.modifier??0)} = <b>{item.result.total}</b></>:<>{item.expression} · en attente du dé</>}
          {item.difficulty!=null&&<> · DD {item.difficulty}</>}{item.outcome&&<> · <b className={item.outcome==='success'?'ok':'ko'}>{item.outcome==='success'?'réussite':'échec'}</b></>}
          <small> · {time(item.rolled_at||item.created_at)}</small></p>
        {(item.reason||item.rule_ref)&&<p className="muted small">{item.reason}{item.rule_ref?` · Règle : ${item.rule_ref}`:''}</p>}
        {item.status==='cancelled'&&<p className="muted small">Annulé{item.cancel_reason?' : '+item.cancel_reason:''} · à refaire{item.replaced_by?' (nouveau jet ci-dessus)':''}</p>}
        {item.replaces&&<p className="muted small">Remplace un jet annulé.</p>}
        {open&&<div className="controls">
          {!host&&item.status==='rolled'&&item.kind==='requested'&&<button className="secondary small" onClick={()=>send('hidden_roll.resolve',{hidden_roll_id:item.hidden_roll_id})}>Issue narrée</button>}
          {item.status!=='requested'&&<button className="secondary small" onClick={()=>send('hidden_roll.reveal',{hidden_roll_id:item.hidden_roll_id})}>Révéler à la table</button>}
          {!host&&<button className="quiet small" onClick={()=>{setCancelling(item.hidden_roll_id);setWhy('');}}>Annuler et refaire</button>}</div>}
        {cancelling===item.hidden_roll_id&&<form className="cancel-form" onSubmit={e=>{e.preventDefault();if(send('hidden_roll.cancel',{hidden_roll_id:item.hidden_roll_id,reason:why}))setCancelling('');}}>
          <label>Pourquoi l’annuler ? (MJ seul)<input value={why} maxLength={200} onChange={e=>setWhy(e.target.value)} placeholder="Mauvais dé, mauvais joueur…"/></label>
          <p className="muted small">{item.kind==='secret'?'Le serveur relance aussitôt le jet secret.':'Le joueur reçoit une nouvelle demande de jet.'} Le jet annulé reste dans le journal MJ.</p>
          <div className="controls"><button className="secondary small">Confirmer l’annulation</button><button type="button" className="quiet small" onClick={()=>setCancelling('')}>Garder ce jet</button></div></form>}
      </li>;})}</ul>:<p className="muted small">Aucun jet caché pour l’instant.</p>}
  </section>;
}
