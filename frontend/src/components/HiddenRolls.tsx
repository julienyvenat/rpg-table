/** Hidden rolls on screen (CDC « Jets cachés », lots 1-4).
 *
 * `TableRolls` (players, TV): « Le MJ lance les dés… », who is expected to roll, the player's own request with its
 * roll button and the « en attente de la décision du MJ » reminder, then the reveals. It only renders what the
 * server projected for this audience: difficulty and outcome never reach it before a reveal.
 * `GmHiddenRolls` (GM, host console): secret roll, roll requested against a hidden difficulty, full detail (JC-4),
 * « issue narrée », reveal and cancel with a mandatory redo (JC-8). The host of an AI GM may only reveal (IA-5).
 * A group roll (JC-10) lists its members under it: die, total and outcome per player, then the group outcome
 * computed with the rule from rpg-rules, cited under the group.
 * Jets en un clic, lot 3: a request answered with a real die (faces typed, JU-4), a request naming a sheet roll (its
 * button lights up on the sheet, JU-2), a secret request (the player taps, only the GM sees; with a real die the GM
 * types their own die, JU-3 / JU-7), and requests without a hidden difficulty (the GM decides with the totals).
 */
import {useState} from 'react';
import {op} from '../modes';
import type {GroupSummary,HiddenRoll,HiddenRolls} from '../hooks/useHiddenRolls';
import type {Table} from '../hooks/useTable';
import {checkName,gmRollsIt,NAMES} from './OneClick';
import {impossible,useDiceMode} from './RulesRolls';

const TEXT={
  fr:{rolling:'Le MJ lance les dés…',waitingFor:(who:string)=>`En attente du jet de ${who}…`,asked:'Le MJ te demande un jet',roll:'Lancer les dés',launch:(what:string)=>`Lancer ${what}`,
    decision:'En attente de la décision du MJ',yourRoll:'Ton jet',revealed:'Jet révélé',dc:'DD',success:'réussite',failure:'échec',against:'contre',
    group:'Jet de groupe',successes:(s:number,n:number)=>`${s}/${n} réussites`,die:'Ton dé',send:'Valider',sheet:'ou touche le bouton allumé de ta fiche',
    secret:'Jet secret',secretSent:'Jet secret envoyé au MJ',gmRolls:'Le MJ lance ton dé (jet secret au vrai dé).'},
  en:{rolling:'The GM is rolling the dice…',waitingFor:(who:string)=>`Waiting for ${who}’s roll…`,asked:'The GM asks you for a roll',roll:'Roll the dice',launch:(what:string)=>`Roll ${what}`,
    decision:'Waiting for the GM’s decision',yourRoll:'Your roll',revealed:'Roll revealed',dc:'DC',success:'success',failure:'failure',against:'against',
    group:'Group roll',successes:(s:number,n:number)=>`${s}/${n} successes`,die:'Your die',send:'Confirm',sheet:'or tap the lit button on your sheet',
    secret:'Secret roll',secretSent:'Secret roll sent to the GM',gmRolls:'The GM rolls your die (secret roll with a real die).'},
};
const STATUS:Record<HiddenRoll['status'],string>={requested:'Attendu',rolled:'À trancher',resolved:'Issue narrée',revealed:'Révélé',cancelled:'Annulé'};
const time=(value?:string|null)=>value?new Date(value).toLocaleTimeString('fr-FR',{hour:'2-digit',minute:'2-digit',second:'2-digit'}):'';
const signed=(value:number)=>(value>=0?'+':'')+value;
/** Sides of each die to read for an expression (two d20 with advantage or disadvantage). */
const diceOf=(expression='')=>{const both=/ (adv|dis)$/.test(expression),sides:number[]=[];
  for(const m of expression.matchAll(/(\d*)d(\d+)/g))for(let i=0;i<(both?2:Number(m[1]||1))&&sides.length<20;i++)sides.push(Number(m[2]));
  return sides;};
const what=(item:HiddenRoll,lang:'fr'|'en')=>item.label||(item.check?checkName(item.check,lang):'');
const wins=(outcome?:string|null)=>outcome==='success'||outcome==='critical_success';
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
      ?<RequestLine key={item.hidden_roll_id} table={table} item={item} sent={sent.includes(item.hidden_roll_id)}
        roll={(entered?:number[])=>{if(table.game.send('hidden_roll.roll',{operation_id:op(),hidden_roll_id:item.hidden_roll_id,...(entered?{entered}:{})}))setSent(old=>[...old,item.hidden_roll_id]);}}/>
      :<p key={item.hidden_roll_id} className="roll-pending" role="status"><strong>{item.secret&&!item.result?t.secretSent+(what(item,table.lang)?' · '+what(item,table.lang):'')
        :<>{t.yourRoll}{what(item,table.lang)?' · '+what(item,table.lang):''} : {item.result?.total}</>}</strong><span>⏳ {t.decision}</span></p>)}
    {others.map(item=><p key={item.hidden_roll_id} className="roll-waiting" role="status">⏳ {t.waitingFor(nameOf(item.target_sub||''))}{item.label?' · '+item.label:''}</p>)}
    {revealed.map(item=>item.kind==='group'
      ?<p key={item.hidden_roll_id} className="roll-revealed group"><strong>{t.revealed} · {t.group}{item.label?' · '+item.label:''}</strong>
        <span>{item.result?.successes!=null?t.successes(item.result.successes,item.result.members||0):'—'}{item.difficulty!=null?` ${t.against} ${t.dc} ${item.difficulty}`:''}{item.outcome?' · '+(item.result?.outcome_label||(wins(item.outcome)?t.success:t.failure)):''}</span></p>
      :<p key={item.hidden_roll_id} className="roll-revealed"><strong>{t.revealed}{item.label?' · '+item.label:''}</strong>
      <span>{item.kind==='requested'?nameOf(item.target_sub||'')+' : ':''}{item.result?.total??'—'}{item.difficulty!=null?` ${t.against} ${t.dc} ${item.difficulty}`:''}{item.outcome?' · '+(item.result?.outcome_label||(wins(item.outcome)?t.success:t.failure)):''}</span></p>)}
  </section>;
}

const ABILITIES=['strength','dexterity','constitution','intelligence','wisdom','charisma'];
const SKILLS=Object.keys(NAMES).filter(k=>!ABILITIES.includes(k));

/** JU-7: the human GM rolls their own real die for a player's secret request and types it; the player sees nothing. */
const TYPED={fr:{label:'Ton vrai dé pour ce jet secret',send:'Taper le dé'},en:{label:'Your real die for this secret roll',send:'Type the die'}};
function TypedDie({item,send,lang}:{item:HiddenRoll;send:(type:string,payload:Record<string,unknown>)=>boolean;lang:'fr'|'en'}){
  const t=TYPED[lang],sides=diceOf(item.expression),[typed,setTyped]=useState('');
  const faces=(typed.match(/\d+/g)||[]).map(Number);
  const wrong=faces.findIndex((v,i)=>v<1||v>(sides[i]||0));
  const ready=faces.length===sides.length&&wrong<0;
  return <form className="typed-die" onSubmit={e=>{e.preventDefault();if(ready&&send('hidden_roll.roll',{hidden_roll_id:item.hidden_roll_id,entered:faces}))setTyped('');}}>
    <label>{t.label} ({sides.map(s=>'d'+s).join(', ')})<input inputMode="numeric" value={typed} maxLength={60} placeholder={sides.length>1?'14 7':'14'} onChange={e=>setTyped(e.target.value)}/></label>
    {wrong>=0&&<p className="error" role="alert">{impossible(faces[wrong],1,sides[wrong]||0,lang)}</p>}
    <button className="secondary small" disabled={!ready}>{t.send}</button></form>;
}

/** The player's request: one tap (dice of the table), or the faces of their real die (JU-4, JU-8); a secret request is
 *  rolled by the table, or by the human GM with a real die (JU-7). */
function RequestLine({table,item,sent,roll}:{table:Table;item:HiddenRoll;sent:boolean;roll:(entered?:number[])=>void}){
  const t=TEXT[table.lang],dice=useDiceMode(table),sides=diceOf(item.expression);
  const [typed,setTyped]=useState<number[]>(()=>sides.map(()=>0));
  const head=<strong>{t.asked}{what(item,table.lang)?' · '+what(item,table.lang):''}{item.secret?' · '+t.secret:''}</strong>;
  if(gmRollsIt(item,dice.mode))return <div className="roll-request" role="status">{head}<small>{t.gmRolls}</small></div>;
  const manual=dice.mode==='manual'&&!item.secret&&sides.length>0;
  const wrong=typed.findIndex((v,i)=>v!==0&&(v<1||v>sides[i]));
  const ready=typed.every((v,i)=>v>=1&&v<=sides[i]);
  if(!manual)return <div className="roll-request">{head}<small>{item.expression}{item.check?' · '+t.sheet:''}</small>
    <button disabled={sent||!dice.loaded} onClick={()=>roll()}>{what(item,table.lang)?t.launch(what(item,table.lang)):t.roll}</button></div>;
  return <form className="roll-request manual" onSubmit={e=>{e.preventDefault();if(ready)roll(typed);}}>{head}<small>{item.expression}{item.check?' · '+t.sheet:''}</small>
    <div className="fields">{typed.map((value,i)=><label key={i}>{t.die}{typed.length>1?` ${i+1} (d${sides[i]})`:` (d${sides[i]})`}
      <input className="die-input" type="number" inputMode="numeric" pattern="[0-9]*" min={1} max={sides[i]} required value={value||''}
        onChange={e=>setTyped(old=>old.map((v,j)=>j===i?Number(e.target.value):v))}/></label>)}</div>
    {wrong>=0&&<p className="error" role="alert">{impossible(typed[wrong],1,sides[wrong],table.lang)}</p>}
    <button disabled={sent||!ready}>{t.send}</button></form>;
}

export function GmHiddenRolls({table,rolls,players,host=false}:{table:Table;rolls:HiddenRolls;players:{subject:string;label:string}[];host?:boolean}){
  const send=(type:string,payload:Record<string,unknown>)=>table.game.send(type,{operation_id:op(),...payload});
  const [kind,setKind]=useState<'secret'|'requested'|'group'>('secret');
  // Group roll: the players asked, each with an optional expression of their own (bonus of their sheet).
  const [chosen,setChosen]=useState<Record<string,string>>({});
  const [label,setLabel]=useState(''),[expression,setExpression]=useState('1d20'),[difficulty,setDifficulty]=useState(''),[target,setTarget]=useState(''),[reason,setReason]=useState('');
  const [cancelling,setCancelling]=useState(''),[why,setWhy]=useState('');
  // Jets en un clic, lot 3: the sheet roll asked for (its button lights up), a secret request, the GM's own real die.
  const [check,setCheck]=useState(''),[hidden,setHidden]=useState(false),[faces,setFaces]=useState('');
  const nameOf=(subject?:string|null)=>players.find(p=>p.subject===subject)?.label||'Joueur';
  const create=(e:React.FormEvent)=>{e.preventDefault();
    const members=Object.entries(chosen).map(([subject,own])=>({target:subject,...(own.trim()?{expression:own.trim()}:{})}));
    const entered=(faces.match(/\d+/g)||[]).map(Number);
    const payload:Record<string,unknown>={kind,expression,label,reason,lang:table.lang,...(difficulty!==''?{difficulty:Number(difficulty)}:{}),
      ...(kind==='requested'?{target:target||players[0]?.subject}:{}),...(kind==='group'?{members}:{}),
      ...(kind!=='secret'&&check?{check}:{}),...(kind!=='secret'&&hidden?{secret:true}:{}),...(kind==='secret'&&entered.length?{entered}:{})};
    if(send('hidden_roll.create',payload)){setReason('');setDifficulty('');setChosen({});setFaces('');}};
  // Members are shown under their group, not as rolls of their own.
  const items=[...rolls.items].filter(item=>!item.group_id).reverse();
  const membersOf=(group:HiddenRoll)=>rolls.items.filter(item=>item.group_id===group.hidden_roll_id);
  const memberLine=(item:HiddenRoll)=>{const open=['rolled','resolved','requested'].includes(item.status);
    return <li key={item.hidden_roll_id} className={'group-member '+item.status}><span>{nameOf(item.target_sub)}</span>
      {!host&&item.secret&&item.status==='requested'&&item.author_kind==='human'&&<TypedDie item={item} send={send} lang={table.lang}/>}
      <span>{item.result?<>{item.expression} → [{(item.result.dice||[]).join(', ')}] {signed(item.bonus??item.result.modifier??0)} = <b>{item.result.total}</b></>:<>{item.expression} · en attente du dé</>}
        {item.outcome&&<> · <b className={wins(item.outcome)?'ok':'ko'}>{item.result?.outcome_label||(wins(item.outcome)?'réussite':'échec')}</b>{item.result?.outcome_source==='fallback'&&<small title="Le moteur de règles n'a pas répondu : réussite ou échec seulement"> (repli)</small>}</>}</span>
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
        {kind!=='secret'&&<label>Jet de la fiche<select value={check} onChange={e=>{setCheck(e.target.value);if(e.target.value)setLabel(checkName(e.target.value,table.lang));}}>
          <option value="">Aucun (jet libre)</option>
          <optgroup label="Compétences">{SKILLS.map(k=><option key={k} value={'skill/'+k}>{NAMES[k][0]}</option>)}</optgroup>
          <optgroup label="Sauvegardes">{ABILITIES.map(k=><option key={k} value={'save/'+k}>Sauvegarde de {NAMES[k][0]}</option>)}</optgroup>
          <optgroup label="Caractéristiques">{ABILITIES.map(k=><option key={k} value={'ability/'+k}>{NAMES[k][0]}</option>)}</optgroup></select></label>}
        <label>Type de jet<input value={label} maxLength={120} placeholder="Perception, Discrétion…" onChange={e=>setLabel(e.target.value)}/></label>
        <label>{check&&kind!=='secret'?'Expression (si la fiche ne répond pas)':'Expression'}<input value={expression} maxLength={128} required onChange={e=>setExpression(e.target.value)}/></label>
        <label>Difficulté cachée (option)<input type="number" min={0} max={1000} value={difficulty} onChange={e=>setDifficulty(e.target.value)}/></label>
        {kind==='secret'&&<label>Ton vrai dé (option)<input inputMode="numeric" value={faces} maxLength={60} placeholder="17 — vide : la table lance" onChange={e=>setFaces(e.target.value)}/></label>}
        {kind==='requested'&&<label>Joueur<select value={target} onChange={e=>setTarget(e.target.value)}>{players.map(p=><option key={p.subject} value={p.subject}>{p.label}</option>)}</select></label>}
      </div>
      {kind!=='secret'&&<p className="muted small">{check?'Le bouton s’allume sur la fiche du joueur, avec le bonus de sa fiche. ':''}Sans difficulté, tu tranches avec le total.</p>}
      {kind!=='secret'&&<label className="check"><input type="checkbox" checked={hidden} onChange={e=>setHidden(e.target.checked)}/>Jet secret : le joueur touche, toi seul vois le résultat (au vrai dé, c’est toi qui lances)</label>}
      {kind==='group'&&<fieldset className="group-members"><legend>Joueurs concernés (au moins 2)</legend>
        <button type="button" className="quiet small" onClick={()=>setChosen(Object.fromEntries(players.map(p=>[p.subject,chosen[p.subject]||''])))}>Tous les joueurs</button>{players.map(p=><div key={p.subject} className="group-pick">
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
          <p className="hidden-roll-detail">{item.difficulty!=null?`DD ${item.difficulty}`:'Sans DD'}{item.secret?' · secret':''} · {counted(summary)||(item.status==='requested'?`${members.filter(m=>m.result).length}/${members.filter(m=>m.status!=='cancelled').length} jets`:'')}
            {item.outcome?<> · <b className={wins(item.outcome)?'ok':'ko'}>{wins(item.outcome)?'réussite du groupe':'échec du groupe'}</b></>:item.status!=='requested'&&!item.outcome?<> · le MJ tranche</>:null}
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
          {item.secret&&<span className="tag">secret</span>}
          <span className={'status-tag '+item.status}>{STATUS[item.status]}</span>{item.author_kind==='ai'&&<span className="tag">MJ IA</span>}</div>
        <p className="hidden-roll-detail">{item.result?<>{item.expression} → [{(item.result.dice||[]).join(', ')}] {signed(item.bonus??item.result.modifier??0)} = <b>{item.result.total}</b></>:<>{item.expression} · en attente du dé</>}
          {item.difficulty!=null&&<> · DD {item.difficulty}</>}{item.outcome&&<> · <b className={wins(item.outcome)?'ok':'ko'}>{item.result?.outcome_label||(wins(item.outcome)?'réussite':'échec')}</b>{item.result?.outcome_source==='fallback'&&<small title="Le moteur de règles n'a pas répondu : réussite ou échec seulement"> (repli)</small>}</>}
          <small> · {time(item.rolled_at||item.created_at)}</small></p>
        {(item.reason||item.rule_ref)&&<p className="muted small">{item.reason}{item.rule_ref?` · Règle : ${item.rule_ref}`:''}</p>}
        {item.status==='cancelled'&&<p className="muted small">Annulé{item.cancel_reason?' : '+item.cancel_reason:''} · à refaire{item.replaced_by?' (nouveau jet ci-dessus)':''}</p>}
        {item.replaces&&<p className="muted small">Remplace un jet annulé.</p>}
        {!host&&item.secret&&item.status==='requested'&&item.author_kind==='human'&&<TypedDie item={item} send={send} lang={table.lang}/>}
        {open&&<div className="controls">
          {!host&&item.status==='rolled'&&item.kind==='requested'&&<button className="secondary small" onClick={()=>send('hidden_roll.resolve',{hidden_roll_id:item.hidden_roll_id})}>Issue narrée</button>}
          {item.status!=='requested'&&<button className="secondary small" onClick={()=>send('hidden_roll.reveal',{hidden_roll_id:item.hidden_roll_id})}>Révéler à la table</button>}
          {!host&&<button className="quiet small" onClick={()=>{setCancelling(item.hidden_roll_id);setWhy('');}}>Annuler et refaire</button>}</div>}
        {cancelForm(item)}
      </li>;})}</ul>:<p className="muted small">Aucun jet caché pour l’instant.</p>}
  </section>;
}
