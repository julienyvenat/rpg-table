/** Écrans simplifiés, lot 2 (YVE-547, maquette écran 4) : le combat sur téléphone tient en une carte.
 *  À son tour : « C'est ton tour » (PV, CA), 1 · qui ? 2 · avec quoi ?, un seul bouton doré « Attaquer <cible> », l'économie du tour
 *  sur une ligne. Hors de son tour : qui joue, dans combien de tours vient le sien, ses PV, ses états, sa réaction.
 *  La table ne calcule rien : le jet part par les mêmes routes qu'avant (`/resolve`, `/range-requests`, `/zones/template`). */
import {useEffect,useRef,useState} from 'react';
import {api} from '../api';
import {label,op,pretty} from '../modes';
import type {Table} from '../hooks/useTable';
import type {Character,Token} from '../types';
import {Concentration,ConditionList} from './Conditions';
import type {Catalog} from './Conditions';
import {HpBar} from './Common';
import {InitiativeBar,tokenName} from './InitiativeBar';
import {RollFlow,useRoller} from './OneClick';
import {AskGm,RangeLine,latestRequest,rangeNote,useRangeRequests,useRanges} from './Ranges';
import type {RangeSource} from './Ranges';
import {TurnEconomy,reactionLeft} from './TurnEconomy';
import {useRulesModule} from '../hooks/useRulesModule';

type Choice={kind:'weapon';key:string}|{kind:'spell';ref:string};

export function CombatCards({table,character,catalog,onZone}:{table:Table;character?:Character;catalog:Catalog;onZone:(spell:string)=>void}){
  const snapshot=table.game.snapshot!,combat=snapshot.combat;
  const own=snapshot.tokens.find(t=>t.source_ref===character?.ref||t.owner_sub===table.me!.subject&&t.source_ref.startsWith('characters:'));
  const active=Boolean(combat&&own&&combat.active_token_id===own.id);
  return <>
    {combat&&<InitiativeBar snapshot={snapshot} subject={table.me!.subject} lang={table.lang} session={table.session} compact/>}
    {active&&own?<MyTurn table={table} character={character} catalog={catalog} own={own} onZone={onZone}/>:<NotMyTurn table={table} character={character} catalog={catalog} own={own}/>}
  </>;
}

/** Hors de son tour : qui joue, dans combien de tours vient le sien, mes PV, mes états, ma réaction. */
function NotMyTurn({table,character,catalog,own}:{table:Table;character?:Character;catalog:Catalog;own?:Token}){
  const snapshot=table.game.snapshot!,combat=snapshot.combat,module=useRulesModule(table);
  if(!combat)return <section className="panel turn-card" aria-label="Combat"><h2>Combat en préparation</h2>{character&&<HpBar character={character} compact/>}</section>;
  const order=combat.order.map(e=>e.token_id),from=order.indexOf(combat.active_token_id||''),me=order.indexOf(own?.id||'');
  const turns=from>=0&&me>=0?(me-from+order.length)%order.length:null;
  const who=tokenName(snapshot.tokens.find(t=>t.id===combat.active_token_id),table.lang);
  const reaction=reactionLeft(snapshot,own,module);
  return <section className="panel turn-card waiting" aria-label="Combat">
    <div className="turn-head"><h2>Au tour de {who}</h2>{turns!==null&&<span className="small muted">toi : dans {turns} tour{turns>1?'s':''}</span>}</div>
    {character&&<HpBar character={character} compact/>}
    <ConditionList token={own} snapshot={snapshot} catalog={catalog}/>
    <TurnEconomy snapshot={snapshot} token={own} lang={table.lang} module={module} compact editable
      send={(type,payload)=>table.game.send(type,{operation_id:op(),expected_version:snapshot.version,...payload})}/>
    {reaction&&<p className="small reaction-left" role="status">{reaction.left>0?`${reaction.label} disponible`:`${reaction.label} utilisée`}</p>}
  </section>;
}

function MyTurn({table,character,catalog,own,onZone}:{table:Table;character?:Character;catalog:Catalog;own:Token;onZone:(spell:string)=>void}){
  const snapshot=table.game.snapshot!,combat=snapshot.combat!,module=useRulesModule(table);
  const targets=snapshot.tokens.filter(t=>!t.source_ref.startsWith('characters:')&&combat.order.some(e=>e.token_id===t.id));
  const [target,setTarget]=useState(''),[choice,setChoice]=useState<Choice|null>(null),[other,setOther]=useState(false);
  const [said,setSaid]=useState<{weapon:string;target:string}|null>(null);
  const requests=useRangeRequests(table);
  // One visible enemy or more: the first is already aimed at, as in the mockup; a target that left is replaced.
  useEffect(()=>{if(!targets.some(t=>t.id===target))setTarget(targets[0]?.id||'');},[targets.map(t=>t.id).join('|')]);// eslint-disable-line react-hooks/exhaustive-deps
  const chosen=snapshot.tokens.find(t=>t.id===target);
  const exceptionFor=(source:RangeSource)=>{const granted=chosen&&latestRequest(requests,own.id,chosen.id,source);return granted?.status==='accepted'?granted.id:undefined;};
  const r=useRoller({table,catalog,token:own,attacks:true,target,exceptionFor});
  const {t}=r,weapons=r.weapons.filter(w=>w.kind==='weapon'),spellAttack=r.weapons.find(w=>w.kind==='spell');
  const spells=(character?.detail?.spells||[]).map(s=>s.replace(/^rules:/,'')).filter(s=>s.startsWith('spell/'));
  const first=weapons.find(w=>w.equipped)||weapons[0];
  // The roll the gold button throws: the weapon picked (the first one by default) or the spell attack with the spell's own range.
  const noSpellAttack=choice?.kind==='spell'&&!spellAttack;
  const roll=noSpellAttack?undefined:choice?.kind==='spell'&&spellAttack?{...spellAttack,label:pretty(choice.ref),title:pretty(choice.ref),range:{spell:choice.ref}}
    :weapons.find(w=>choice?.kind==='weapon'&&w.key===choice.key)||first;
  const ranges=useRanges(table,own.id,roll?.range);
  const band=chosen?ranges.bands[chosen.id]:undefined,source=roll?.range,request=chosen&&source?latestRequest(requests,own.id,chosen.id,source):undefined;
  const blocked=band?.band==='out_of_range'&&request?.status!=='accepted';
  const manual=r.dice.mode==='manual',slots=character?.detail?.spell_slots||[];
  const attack=()=>{if(!roll||!chosen||noSpellAttack)return;setSaid({weapon:roll.label,target:label(chosen.name)});void r.start(roll);};
  // MD-13 : l'exception accordée pendant que le joueur attend lance le jet tout de suite, comme s'il avait touché « Attaquer ».
  // Seul ce changement en direct : une exception déjà accordée (après un rechargement) attend le bouton.
  const seen=useRef<{id?:string;status?:string}>({});
  useEffect(()=>{const before=seen.current;seen.current={id:request?.id,status:request?.status};
    if(request?.status==='accepted'&&before.id===request.id&&before.status==='pending')attack();},[request?.status,request?.id]);// eslint-disable-line react-hooks/exhaustive-deps
  const probe=async(spell:string)=>{
    // A spell of area opens its template at once (ZE-2); any other spell is the attack the gold button throws.
    try{const spec=await api(table.base+'/zones/template',{method:'POST',body:JSON.stringify({user:own.id,spell,lang:table.lang})},table.me!.csrf_token);
      if(spec?.available&&spec.area)return onZone(spell);}catch{/* rules down: taken as an attack spell */}
    setChoice({kind:'spell',ref:spell});
  };
  return <>
    {r.current&&<section className="panel gold attack-result" aria-label="Résultat de l’attaque">
      {said&&<p className="small muted">Attaque · {said.weapon} contre {said.target}</p>}
      <RollFlow table={table} token={own} r={r} auto/></section>}
    <section className="panel gold turn-card active" aria-label="C’est ton tour">
      <div className="turn-head"><h2>C’est ton tour</h2><span className="small muted">CA {character?.ac??'—'}</span></div>
      {character&&<HpBar character={character} compact/>}
      <ConditionList token={own} snapshot={snapshot} catalog={catalog}/>
      <Concentration table={table} token={own} pill/>
      <h3 className="step">{t.whoTarget}</h3>
      {targets.length?<div className="chips targets" role="radiogroup" aria-label="Cible">{targets.map(x=>{const b=ranges.bands[x.id],away=b?.band==='out_of_range';
        return <button key={x.id} type="button" role="radio" aria-checked={target===x.id} className={'chip target'+(target===x.id?' on chosen':'')+(away?' out-of-range':'')}
          onClick={()=>setTarget(x.id)}>{label(x.name)}{b?.distance_meters!=null&&<small> · {rangeNote(b,ranges.approximate)}</small>}</button>;})}</div>
        :<p className="muted small">{t.noTarget}</p>}
      {chosen&&<ConditionList token={chosen} snapshot={snapshot} catalog={catalog}/>}
      <RangeLine weapon={roll?{label:roll.label,source}:undefined} ranges={ranges}/>
      {blocked&&chosen&&roll&&<AskGm table={table} user={own.id} target={chosen.id} weapon={{label:roll.label,source}} request={request}/>}
      <h3 className="step">{t.withWhat}</h3>
      {r.options&&!weapons.length&&!spells.length&&<p className="muted small">{t.noWeapon}</p>}
      <div className="chips weapons" role="radiogroup" aria-label="Arme">{weapons.map(w=>{const on=choice?.kind!=='spell'&&roll?.key===w.key&&!other;
        return <button key={w.key} type="button" role="radio" aria-checked={on} className={'chip weapon'+(on?' on':'')} onClick={()=>{setChoice({kind:'weapon',key:w.key});setOther(false);}}>{w.label} <small>{w.bonus<0?'−':'+'}{Math.abs(w.bonus)}</small></button>;})}
        {(spells.length>0||slots.length>0)&&<button type="button" className={'chip'+(other?' on':'')} aria-expanded={other} onClick={()=>setOther(!other)}>{t.other}</button>}</div>
      {other&&<div className="other-spells">
        {slots.length>0&&<p className="small slots">{t.slotsLeft} : {slots.map(s=>`Niv. ${s.level} : ${s.remaining??'?'} / ${s.max}`).join(' · ')}</p>}
        {spells.length?<div className="chips" role="group" aria-label="Sorts">{spells.map(s=><button key={s} type="button" className={'chip'+(choice?.kind==='spell'&&choice.ref===s?' on':'')}
          onClick={()=>void probe(s)}>{pretty(s.replace('spell/',''))}</button>)}</div>:<p className="muted small">{t.noSpell}</p>}</div>}
      <button type="button" className="primary attack-button" disabled={r.busy||!chosen||!roll||blocked||noSpellAttack} onClick={attack}>
        {manual?t.tapMine:chosen?`${t.attack} ${label(chosen.name)}`:t.attack}</button>
      {noSpellAttack&&<p className="small muted" role="status">Ce sort ne demande pas de jet d’attaque : décris-le au MJ.</p>}
      <TurnEconomy snapshot={snapshot} token={own} lang={table.lang} module={module} compact editable
        send={(type,payload)=>table.game.send(type,{operation_id:op(),expected_version:snapshot.version,...payload})}
        onEndTurn={()=>table.game.send('combat.end_turn',{operation_id:op(),expected_version:snapshot.version})}/>
    </section>
  </>;
}

