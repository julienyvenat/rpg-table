/** Hidden rolls on screen (CDC « Jets cachés », lots 1-4).
 *
 * `TableRolls` (players, TV): « Le MJ lance les dés… », who is expected to roll, the player's own request with its
 * roll button and the « en attente de la décision du MJ » reminder, then the reveals. It only renders what the
 * server projected for this audience: difficulty and outcome never reach it before a reveal.
 * `GmHiddenRolls` (GM, host console): secret roll, roll requested against a hidden difficulty, full detail (JC-4),
 * « issue narrée », reveal and cancel with a mandatory redo (JC-8). The host of an AI GM may only reveal (IA-5).
 * A group roll (JC-10) lists its members under it: die, total and outcome per player, then the group outcome
 * computed with the rule from rpg-rules, cited under the group.
 */
import {useState} from 'react';
import {op} from '../modes';
import type {GroupSummary,HiddenRoll,HiddenRolls} from '../hooks/useHiddenRolls';
import type {Table} from '../hooks/useTable';

const TEXT={
  fr:{rolling:'Le MJ lance les dés…',waitingFor:(who:string)=>`En attente du jet de ${who}…`,asked:'Le MJ te demande un jet',roll:'Lancer les dés',
    decision:'En attente de la décision du MJ',yourRoll:'Ton jet',revealed:'Jet révélé',dc:'DD',success:'réussite',failure:'échec',against:'contre',
    group:'Jet de groupe',successes:(s:number,n:number)=>`${s}/${n} réussites`},
  en:{rolling:'The GM is rolling the dice…',waitingFor:(who:string)=>`Waiting for ${who}’s roll…`,asked:'The GM asks you for a roll',roll:'Roll the dice',
    decision:'Waiting for the GM’s decision',yourRoll:'Your roll',revealed:'Roll revealed',dc:'DC',success:'success',failure:'failure',against:'against',
    group:'Group roll',successes:(s:number,n:number)=>`${s}/${n} successes`},
};
const STATUS:Record<HiddenRoll['status'],string>={requested:'Attendu',rolled:'À trancher',resolved:'Issue narrée',revealed:'Révélé',cancelled:'Annulé'};
const time=(value?:string|null)=>value?new Date(value).toLocaleTimeString('fr-FR',{hour:'2-digit',minute:'2-digit',second:'2-digit'}):'';
const signed=(value:number)=>(value>=0?'+':'')+value;
const counted=(summary?:Partial<GroupSummary>|null)=>summary&&summary.successes!=null?`${summary.successes}/${summary.members} réussites (requis ${summary.required})`:'';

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
    {revealed.map(item=>item.kind==='group'
      ?<p key={item.hidden_roll_id} className="roll-revealed group"><strong>{t.revealed} · {t.group}{item.label?' · '+item.label:''}</strong>
        <span>{item.result?.successes!=null?t.successes(item.result.successes,item.result.members||0):'—'}{item.difficulty!=null?` ${t.against} ${t.dc} ${item.difficulty}`:''}{item.outcome?' · '+t[item.outcome]:''}</span></p>
      :<p key={item.hidden_roll_id} className="roll-revealed"><strong>{t.revealed}{item.label?' · '+item.label:''}</strong>
      <span>{item.kind==='requested'?nameOf(item.target_sub||'')+' : ':''}{item.result?.total??'—'}{item.difficulty!=null?` ${t.against} ${t.dc} ${item.difficulty}`:''}{item.outcome?' · '+t[item.outcome]:''}</span></p>)}
  </section>;
}

export function GmHiddenRolls({table,rolls,players,host=false}:{table:Table;rolls:HiddenRolls;players:{subject:string;label:string}[];host?:boolean}){
  const send=(type:string,payload:Record<string,unknown>)=>table.game.send(type,{operation_id:op(),...payload});
  const [kind,setKind]=useState<'secret'|'requested'|'group'>('secret');
  // Group roll: the players asked, each with an optional expression of their own (bonus of their sheet).
  const [chosen,setChosen]=useState<Record<string,string>>({});
  const [label,setLabel]=useState(''),[expression,setExpression]=useState('1d20'),[difficulty,setDifficulty]=useState(''),[target,setTarget]=useState(''),[reason,setReason]=useState('');
  const [cancelling,setCancelling]=useState(''),[why,setWhy]=useState('');
  const nameOf=(subject?:string|null)=>players.find(p=>p.subject===subject)?.label||'Joueur';
  const create=(e:React.FormEvent)=>{e.preventDefault();
    const members=Object.entries(chosen).map(([subject,own])=>({target:subject,...(own.trim()?{expression:own.trim()}:{})}));
    const payload:Record<string,unknown>={kind,expression,label,reason,lang:table.lang,...(difficulty!==''?{difficulty:Number(difficulty)}:{}),
      ...(kind==='requested'?{target:target||players[0]?.subject}:{}),...(kind==='group'?{members}:{})};
    if(send('hidden_roll.create',payload)){setReason('');setDifficulty('');setChosen({});}};
  // Members are shown under their group, not as rolls of their own.
  const items=[...rolls.items].filter(item=>!item.group_id).reverse();
  const membersOf=(group:HiddenRoll)=>rolls.items.filter(item=>item.group_id===group.hidden_roll_id);
  const memberLine=(item:HiddenRoll)=>{const open=['rolled','resolved','requested'].includes(item.status);
    return <li key={item.hidden_roll_id} className={'group-member '+item.status}><span>{nameOf(item.target_sub)}</span>
      <span>{item.result?<>{item.expression} → [{(item.result.dice||[]).join(', ')}] {signed(item.bonus??item.result.modifier??0)} = <b>{item.result.total}</b></>:<>{item.expression} · en attente du dé</>}
        {item.outcome&&<> · <b className={item.outcome==='success'?'ok':'ko'}>{item.outcome==='success'?'réussite':'échec'}</b></>}</span>
      <span className={'status-tag '+item.status}>{STATUS[item.status]}</span>
      {!host&&open&&<span className="controls">{item.status==='rolled'&&<button className="secondary small" onClick={()=>send('hidden_roll.resolve',{hidden_roll_id:item.hidden_roll_id})}>Issue narrée</button>}
        <button className="quiet small" onClick={()=>{setCancelling(item.hidden_roll_id);setWhy('');}}>Refaire ce jet</button></span>}
      {cancelForm(item)}</li>;};
  const cancelForm=(item:HiddenRoll)=>cancelling===item.hidden_roll_id&&<form className="cancel-form" onSubmit={e=>{e.preventDefault();if(send('hidden_roll.cancel',{hidden_roll_id:item.hidden_roll_id,reason:why}))setCancelling('');}}>
    <label>Pourquoi l’annuler ? (MJ seul)<input value={why} maxLength={200} onChange={e=>setWhy(e.target.value)} placeholder="Mauvais dé, mauvais joueur…"/></label>
    <p className="muted small">{item.kind==='secret'?'Le serveur relance aussitôt le jet secret.':item.kind==='group'?'Chaque joueur reçoit une nouvelle demande de jet.':'Le joueur reçoit une nouvelle demande de jet.'} Le jet annulé reste dans le journal MJ.</p>
    <div className="controls"><button className="secondary small">Confirmer l’annulation</button><button type="button" className="quiet small" onClick={()=>setCancelling('')}>Garder ce jet</button></div></form>;
  return <section className="panel gm-hidden-rolls" aria-label="Jets cachés"><div className="section-title"><h2>Jets cachés</h2><span>Privé MJ · révélables</span></div>
    {!host&&<form onSubmit={create}>
      <div className="kind-switch" role="radiogroup" aria-label="Qui lance les dés ?">
        <label className="check"><input type="radio" name="hidden-kind" checked={kind==='secret'} onChange={()=>setKind('secret')}/>Jet secret du MJ</label>
        <label className="check"><input type="radio" name="hidden-kind" checked={kind==='requested'} onChange={()=>setKind('requested')}/>Jet demandé à un joueur</label>
        <label className="check"><input type="radio" name="hidden-kind" checked={kind==='group'} onChange={()=>setKind('group')}/>Jet de groupe</label></div>
      <div className="fields">
        <label>Type de jet<input value={label} maxLength={120} placeholder="Perception, Discrétion…" onChange={e=>setLabel(e.target.value)}/></label>
        <label>Expression<input value={expression} maxLength={128} required onChange={e=>setExpression(e.target.value)}/></label>
        <label>{kind==='secret'?'Difficulté cachée (option)':'Difficulté cachée'}<input type="number" min={0} max={1000} value={difficulty} required={kind!=='secret'} onChange={e=>setDifficulty(e.target.value)}/></label>
        {kind==='requested'&&<label>Joueur<select value={target} onChange={e=>setTarget(e.target.value)}>{players.map(p=><option key={p.subject} value={p.subject}>{p.label}</option>)}</select></label>}
      </div>
      {kind==='group'&&<fieldset className="group-members"><legend>Joueurs concernés (au moins 2)</legend>{players.map(p=><div key={p.subject} className="group-pick">
        <label className="check"><input type="checkbox" checked={p.subject in chosen} onChange={e=>setChosen(old=>{const next={...old};if(e.target.checked)next[p.subject]='';else delete next[p.subject];return next;})}/>{p.label}</label>
        {p.subject in chosen&&<input aria-label={'Expression de '+p.label} value={chosen[p.subject]} maxLength={128} placeholder={expression} onChange={e=>setChosen(old=>({...old,[p.subject]:e.target.value}))}/>}</div>)}
        <p className="muted small">La table voit chaque dé et chaque total, jamais la difficulté ni les issues. L’issue de groupe suit la règle de rpg-rules.</p></fieldset>}
      <label>Raison (MJ seul, jamais révélée)<input value={reason} maxLength={200} placeholder="Le gobelin tente de se cacher…" onChange={e=>setReason(e.target.value)}/></label>
      <button className="secondary" disabled={(kind==='requested'&&!players.length)||(kind==='group'&&Object.keys(chosen).length<2)}>{kind==='secret'?'Lancer en secret':kind==='group'?'Demander le jet de groupe':'Demander le jet'}</button>
    </form>}
    {items.length?<ul className="list hidden-roll-log">{items.map(item=>{
      const open=['requested','rolled','resolved'].includes(item.status);
      if(item.kind==='group'){const members=membersOf(item),summary=item.result?.summary,rule=item.result?.rule;
        return <li key={item.hidden_roll_id} className={'hidden-roll-entry group '+item.status}>
          <div className="hidden-roll-head"><strong>Jet de groupe{item.label?' · '+item.label:''}</strong>
            <span className={'status-tag '+item.status}>{STATUS[item.status]}</span>{item.author_kind==='ai'&&<span className="tag">MJ IA</span>}</div>
          <p className="hidden-roll-detail">DD {item.difficulty} · {counted(summary)||(item.status==='requested'?`${members.filter(m=>m.result).length}/${members.filter(m=>m.status!=='cancelled').length} jets`:'')}
            {item.outcome?<> · <b className={item.outcome==='success'?'ok':'ko'}>{item.outcome==='success'?'réussite du groupe':'échec du groupe'}</b></>:item.status!=='requested'&&!item.outcome?<> · le MJ tranche</>:null}
            <small> · {time(item.rolled_at||item.created_at)}</small></p>
          <ul className="group-member-list">{members.map(memberLine)}</ul>
          <p className="muted small">{item.reason}{rule?` · Règle : ${rule.citation?.title||rule.ref}${rule.citation?.source?' ('+rule.citation.source+')':''}`:' · Règle de groupe indisponible : le MJ tranche'}{item.rule_ref?` · DD : ${item.rule_ref}`:''}</p>
          {item.status==='cancelled'&&<p className="muted small">Annulé{item.cancel_reason?' : '+item.cancel_reason:''} · à refaire{item.replaced_by?' (nouveau jet ci-dessus)':''}</p>}
          {open&&<div className="controls">
            {!host&&item.status!=='resolved'&&<button className="secondary small" onClick={()=>send('hidden_roll.resolve',{hidden_roll_id:item.hidden_roll_id})}>{item.status==='requested'?'Avancer sans les absents':'Issue narrée'}</button>}
            {item.status!=='requested'&&<button className="secondary small" onClick={()=>send('hidden_roll.reveal',{hidden_roll_id:item.hidden_roll_id})}>Révéler à la table</button>}
            {!host&&<button className="quiet small" onClick={()=>{setCancelling(item.hidden_roll_id);setWhy('');}}>Annuler et refaire</button>}</div>}
          {cancelForm(item)}
        </li>;}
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
        {cancelForm(item)}
      </li>;})}</ul>:<p className="muted small">Aucun jet caché pour l’instant.</p>}
  </section>;
}
