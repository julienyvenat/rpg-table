/** Jets en un clic, lots 1 et 2 (JU-1, JU-4 à JU-6, JU-8 à JU-12, JU-14) : les jets de la fiche en un geste, dé de la table
 *  ou vrai dé ; une attaque qui touche allume le bouton des dégâts, appliqués à la cible.
 *  Lot 3 (JU-2, JU-3) : le bouton du jet demandé par le MJ s'allume ; le toucher répond à la demande (même mode proposé,
 *  même saisie du vrai dé), et le dé reste chez le MJ pour une demande secrète.
 *  La fiche (rpg-characters) dit ce qui se lance et avec quel bonus ; rpg-rules propose l'avantage avec sa raison, garde le
 *  bon dé et dit le résultat. La table ne calcule aucune règle : elle demande d'abord le jet sans dé (mode proposé),
 *  puis l'envoie avec le mode gardé ou corrigé. Moteur injoignable : total brut tiré par la table, le MJ tranche. */
import {useEffect,useState} from 'react';
import {api} from '../api';
import {label} from '../modes';
import type {Table} from '../hooks/useTable';
import type {Token} from '../types';
import type {Catalog} from './Conditions';
import type {HiddenRoll} from '../hooks/useHiddenRolls';
import {impossible,RollNotices,useDiceMode} from './RulesRolls';
import {useRulesModule} from '../hooks/useRulesModule';
import type {RulesModule} from '../hooks/useRulesModule';
import type {RollNotice} from './RulesRolls';
import type {RangeSource,Weapon} from './Ranges';

type Mode='normal'|'advantage'|'disadvantage';
type Check={check:string;ability:string|null;bonus:number|null};
type Part={dice:string;bonus:number;damage_type:string};
type Attack={id:string;kind:'weapon'|'spell';ref?:string;name?:string;class?:string;attack_bonus:number|null;damage?:Part[]};
type Options={available:boolean;checks:Check[];attacks:Attack[]};
type Roll={key:string;label:string;title:string;bonus:number;action:Record<string,unknown>;range?:{item:string};damage?:Part[]};
type Proposal={id:string;mode:Mode;notice?:RollNotice};

const TEXT={
  fr:{saves:'Sauvegardes',skills:'Compétences',abilities:'Caractéristiques',attacks:'Attaques',dice:'Dés',server:'Dés de la table',manual:'Vrai dé',
    campaign:'Réglage de la campagne',back:'Revenir au réglage de la campagne',normal:'Normal',advantage:'Avantage',disadvantage:'Désavantage',
    proposed:'proposé',roll:'Lancer',send:'Valider',die:'Votre d20',first:'Premier d20',second:'Second d20',target:'Cible',choose:'Choisir…',
    hit:'Touché',miss:'Raté',success:'Réussite',failure:'Échec',gm:'Le MJ tranche',critical:'critique !',down:'Moteur de règles injoignable : total brut, le MJ tranche.',
    sheet:'Fiche injoignable : jets indisponibles pour le moment.',damage:'Dégâts',throw:'Lance {dice}',total:'Total de vos dés',
    asked:'Le MJ demande',lit:'touche le bouton allumé',secret:'Jet secret',sent:'Jet secret envoyé au MJ : lui seul voit le résultat.',gmRolls:'Jet secret au vrai dé : le MJ lance ton dé.',
    dealt:'Dégâts infligés :',critDice:'Critique : lance {dice}.',rawDamage:'Dégâts bruts, le MJ les applique :',unavailable:'Bonus indisponible (effet non modélisé) :',raw:'Jet brut',bonus:'Bonus',rawNote:'Le MJ tranche avec ce total.',spell:'Attaque de sort',weapon:'2. Arme : le jet part au toucher',noWeapon:'Aucune arme sur la fiche : « Autre jet d’attaque » ou « Décrire mon action au MJ ».',referral:'Renvoyé au MJ : les règles ne peuvent pas trancher.'},
  en:{saves:'Saving throws',skills:'Skills',abilities:'Abilities',attacks:'Attacks',dice:'Dice',server:'Table dice',manual:'Real die',
    campaign:'Campaign setting',back:'Back to the campaign setting',normal:'Normal',advantage:'Advantage',disadvantage:'Disadvantage',
    proposed:'proposed',roll:'Roll',send:'Confirm',die:'Your d20',first:'First d20',second:'Second d20',target:'Target',choose:'Choose…',
    hit:'Hit',miss:'Miss',success:'Success',failure:'Failure',gm:'The GM decides',critical:'critical!',down:'Rules engine unreachable: raw total, the GM decides.',
    sheet:'Sheet unreachable: rolls unavailable for now.',damage:'Damage',throw:'Roll {dice}',total:'Total of your dice',
    asked:'The GM asks for',lit:'tap the lit button',secret:'Secret roll',sent:'Secret roll sent to the GM: only the GM sees the result.',gmRolls:'Secret roll with a real die: the GM rolls your die.',
    dealt:'Damage dealt:',critDice:'Critical: roll {dice}.',rawDamage:'Raw damage, the GM applies it:',unavailable:'Bonus unavailable (effect not modelled):',raw:'Raw roll',bonus:'Bonus',rawNote:'The GM decides with this total.',spell:'Spell attack',weapon:'2. Weapon: tapping it rolls',noWeapon:'No weapon on the sheet: « Autre jet d’attaque » or « Décrire mon action au MJ ».',referral:'Referred to the GM: the rules cannot decide.'},
};
// Display names only: which roll exists and its bonus come from the sheet.
export const NAMES:Record<string,[string,string]>={strength:['Force','Strength'],dexterity:['Dextérité','Dexterity'],constitution:['Constitution','Constitution'],
  intelligence:['Intelligence','Intelligence'],wisdom:['Sagesse','Wisdom'],charisma:['Charisme','Charisma'],acrobatics:['Acrobaties','Acrobatics'],
  animal_handling:['Dressage','Animal Handling'],arcana:['Arcanes','Arcana'],athletics:['Athlétisme','Athletics'],deception:['Tromperie','Deception'],
  history:['Histoire','History'],insight:['Intuition','Insight'],intimidation:['Intimidation','Intimidation'],investigation:['Investigation','Investigation'],
  medicine:['Médecine','Medicine'],nature:['Nature','Nature'],perception:['Perception','Perception'],performance:['Représentation','Performance'],
  persuasion:['Persuasion','Persuasion'],religion:['Religion','Religion'],sleight_of_hand:['Escamotage','Sleight of Hand'],stealth:['Discrétion','Stealth'],
  survival:['Survie','Survival']};
const signed=(n:number)=>(n<0?'−':'+')+Math.abs(n);
/** YVE-542 : « Sauvegarde de Force » et « Test de Force », jamais un « Force » seul qui ne dit pas lequel des deux. */
export const rollTitle=(kind:string,name:string,lang:'fr'|'en')=>kind==='skill'?name:lang==='en'?`${name} ${kind==='save'?'saving throw':'check'}`
  :`${kind==='save'?'Sauvegarde':'Test'} ${/^[AEIOUÉH]/.test(name)?'d’':'de '}${name}`;
/** « skill/perception » → « Perception » (display only). */
export const checkName=(check:string,lang:'fr'|'en')=>{const key=check.split('/')[1]||check;return NAMES[key]?.[lang==='fr'?0:1]||key.replace(/_/g,' ');};
/** A secret request with a real die and a human GM: the GM rolls the die (JU-7), the player has nothing to do. */
export const gmRollsIt=(request:HiddenRoll,mode:'server'|'manual')=>!!request.secret&&mode==='manual'&&request.author_kind==='human';

/** The sheet's rolls for this token, relayed by the table (owner or GM only). */
export function useRollOptions(table:Table,token?:string){
  const [options,setOptions]=useState<Options|null>(null);
  useEffect(()=>{if(!token)return;let live=true;
    api(`${table.base}/roll-options?token=${encodeURIComponent(token)}&lang=${table.lang}`).then(v=>{if(live)setOptions(v?.checks?v:{available:false,checks:[],attacks:[]});}).catch(()=>{if(live)setOptions({available:false,checks:[],attacks:[]});});
    return()=>{live=false;};},[table.base,table.lang,token]);
  return options;
}

/** Table dice or real die, for me; the campaign's setting stays visible and one tap goes back to it (JU-6). */
export function DiceModeChoice({table,dice}:{table:Table;dice:ReturnType<typeof useDiceMode>}){
  const t=TEXT[table.lang];
  return <fieldset className="dice-mode"><legend>{t.dice}</legend>
    {(['server','manual'] as const).map(m=><button key={m} type="button" className={dice.mode===m?'toggle on':'toggle'} aria-pressed={dice.mode===m} onClick={()=>dice.setMine(m)}>{t[m]}</button>)}
    <p className="muted small">{t.campaign} : {t[dice.campaign]}{dice.mine&&<> · <button type="button" className="link" onClick={()=>dice.setMine(null)}>{t.back}</button></>}</p>
  </fieldset>;
}

/** The GM sets the campaign's dice (JU-6); each player may still change it for themselves. */
export function CampaignDiceMode({table}:{table:Table}){
  const dice=useDiceMode(table),t=TEXT[table.lang];
  return <fieldset className="dice-mode one-click"><legend>{t.campaign} · {t.dice}</legend>
    {(['server','manual'] as const).map(m=><button key={m} type="button" className={dice.campaign===m?'toggle on':'toggle'} aria-pressed={dice.campaign===m} onClick={()=>dice.setCampaign(m)}>{t[m]}</button>)}
  </fieldset>;
}

function rollsOf(options:Options|null,catalog:Catalog,token:Token,lang:'fr'|'en',target:string){
  const name=(key:string)=>NAMES[key]?.[lang==='fr'?0:1]||key.replace(/_/g,' ');
  const engine=(ability:string)=>catalog.abilities.find(a=>ability.startsWith(a.id))?.id||ability;
  const roller=(extra={})=>({user:token.id,rollers:[{creature:token.id,...extra}]});
  const checks:Roll[]=[],attacks:Roll[]=[],unavailable:string[]=[];
  for(const c of options?.checks||[]){
    const [kind,key]=c.check.split('/');
    if(!c.ability||!key)continue;
    if(c.bonus===null){unavailable.push(name(key));continue;}
    const action=kind==='save'?{kind:'saving_throw',ability:engine(c.ability)}:{kind:'ability_check',ability:engine(c.ability),...(kind==='skill'?{skill:key}:{})};
    // The sheet's bonus is declared: the engine keeps it (Jack of All Trades, order grants, exhaustion included).
    const title=rollTitle(kind,name(key),lang);
    checks.push({key:c.check,label:name(key),title,bonus:c.bonus,action:{...action,label:title,...roller({modifier:c.bonus})}});
  }
  for(const a of options?.attacks||[]){
    if(a.attack_bonus===null){unavailable.push(a.kind==='spell'?TEXT[lang].spell:a.name||a.id);continue;}
    const text=a.kind==='spell'?TEXT[lang].spell:a.name||a.ref||a.id;
    attacks.push({key:a.id,label:text,title:text,bonus:a.attack_bonus,damage:a.damage?.length?a.damage:undefined,range:a.kind==='weapon'&&a.ref?.startsWith('equipment/')?{item:a.ref}:undefined,
      action:{kind:'attack_roll',label:text,target,...roller({modifier:a.attack_bonus})}});
  }
  return {checks,attacks,unavailable};
}

/** « Perception +5 » : one tap. Advantage proposed with its reason, kept or changed in one tap; real dice typed. */
/** Attacks: `target` given by the combat screen (YVE-537: one target list) hides the own choice; `onWeapon` learns the
 *  weapon tapped (its range), `exceptionFor` gives the range exception the GM granted for it (MD-13). */
export function OneClickRolls({table,catalog,token,targets,attacks=false,requests=[],target:given,onWeapon,exceptionFor,rangeKey=0}:{table:Table;catalog:Catalog;token?:Token;targets?:Token[];attacks?:boolean;requests?:HiddenRoll[];
  target?:string;onWeapon?:(weapon:Weapon)=>void;exceptionFor?:(source:RangeSource)=>string|undefined;rangeKey?:number}){
  const t=TEXT[table.lang],dice=useDiceMode(table),options=useRollOptions(table,token?.id);
  const [own,setTarget]=useState(''),target=given??own,[current,setCurrent]=useState<Roll|null>(null),[proposal,setProposal]=useState<Proposal|null>(null);
  const [chosen,setChosen]=useState<Mode>('normal'),[typed,setTyped]=useState<number[]>([0]),[result,setResult]=useState<any>(null),[raw,setRaw]=useState<any>(null);
  const [request,setRequest]=useState<HiddenRoll|null>(null),[done,setDone]=useState('');
  // The campaign's rules module says which modes exist (no advantage in Starfinder 2e) and the die's faces (SR-12);
  // not read yet: the modes and the die of the contract.
  const module=useRulesModule(table);
  const modes:Mode[]=module.modes.length?module.modes.map(m=>m.id as Mode):['normal','advantage','disadvantage'];
  const sides=module.dice?.faces||20,dieText=(text:string)=>text.replace('d20','d'+sides);
  // The first weapon gives the range shown before any tap (MD-7): an out-of-range target is greyed at once.
  const first=attacks&&!current?options?.attacks.find(a=>a.kind==='weapon'&&a.attack_bonus!==null&&a.ref?.startsWith('equipment/')):undefined;
  // `rangeKey` changes when « Autre jet d'attaque » closes: the weapon tapped last, or the first one, gives the range again.
  useEffect(()=>{if(current&&attacks)onWeapon?.({label:current.label,source:current.range});
    else if(first)onWeapon?.({label:first.name||first.ref!,source:{item:first.ref!}});},[first?.id,rangeKey]);// eslint-disable-line react-hooks/exhaustive-deps
  if(!token)return null;
  const {checks,attacks:weapons,unavailable}=rollsOf(options,catalog,token,table.lang,target);
  // Lot 3: the GM's open requests for a roll of this sheet light their button up (JU-2).
  const requestOf=(roll:Roll)=>attacks?undefined:requests.find(r=>r.status==='requested'&&r.check===roll.key&&!gmRollsIt(r,dice.mode));
  const respond=async(ask:HiddenRoll,mode:Mode,faces?:number[])=>{
    const reply=await table.mutate(`/hidden-rolls/${ask.hidden_roll_id.replace(/^hidden-roll\//,'')}/roll`,{mode,...(faces?{entered:faces}:{})});
    if(!reply)return;
    setProposal(null);setRequest(null);setDone(ask.hidden_roll_id);
    // The table answers with the die and the total, or nothing for a secret request (JU-3).
    if(reply.result)setResult({outcome:'effects',rules:{effects:[{brick:'outcome.d20_test',dice:reply.result.dice,kept:reply.result.natural??reply.result.kept?.[0],
      modifier:reply.result.modifier,total:reply.result.total,success:null}]}});
  };
  const resolve=(roll:Roll,extra:Record<string,unknown>)=>{const granted=roll.range&&exceptionFor?.(roll.range);
    return table.mutate('/resolve',{expected_version:table.game.snapshot!.version,action:roll.action,lang:table.lang,
      ...(roll.range?{range:roll.range}:{}),...(granted?{range_exception:granted}:{}),...extra});};
  const withMode=(roll:Roll,mode:Mode)=>({...roll,action:{...roll.action,rollers:[{...(roll.action.rollers as any[])[0],roll_mode:mode}]}});
  // Rules engine unreachable or unable to decide: the table rolls the raw total (server dice, or the faces typed).
  const fallback=async(roll:Roll,mode:Mode,entered?:number[])=>{
    if(request)return respond(request,mode,entered);
    const expression=`1d${sides}${signed(roll.bonus).replace('−','-')}${mode==='normal'?'':mode==='advantage'?' adv':' dis'}`;
    const answer=await table.mutate('/rolls',{expression,reason:roll.title,lang:table.lang,...(entered?{entered}:{})});
    if(answer)setRaw(answer);
  };
  const finish=async(roll:Roll,mode:Mode,id?:string,faces?:number[])=>{
    if(request)return respond(request,mode,faces);  // the table rolls the request, with the sheet's bonus the GM asked for
    const sent=withMode(roll,mode);
    const answer=faces&&id?await resolve(sent,{dice:'manual',rolls:[{id,dice:faces}]}):await resolve(sent,{dice:'server'});
    if(!answer)return;
    if(answer.outcome==='gm_referral'&&['rules_unavailable','invalid_request'].includes(answer.rules?.referral?.reason))return fallback(roll,mode,faces);
    setProposal(null);setResult(answer);
  };
  const start=async(roll:Roll)=>{
    const ask=requestOf(roll)||null;
    setCurrent(roll);setProposal(null);setResult(null);setRaw(null);setRequest(ask);setDone('');
    if(attacks)onWeapon?.({label:roll.label,source:roll.range});
    const preview=await resolve(roll,{dice:'manual',apply:false});  // a look at the proposal: nothing applied nor queued
    if(!preview)return;
    // Secret request (JU-3): one tap, the table rolls with the engine's proposed mode and only the GM sees the die.
    const proposed=preview.outcome==='roll_required'?((preview.rules?.rolls||[])[0]?.mode||'normal') as Mode:'normal';
    if(ask?.secret)return respond(ask,proposed);
    if(preview.outcome==='gm_referral'){
      if(['rules_unavailable','invalid_request'].includes(preview.rules?.referral?.reason)){setProposal({id:'',mode:'normal'});setChosen('normal');setTyped([0]);
        if(dice.mode==='server')await(ask?respond(ask,'normal'):fallback(roll,'normal'));return;}
      return setResult(preview);
    }
    const asked=(preview.rules?.rolls||[])[0];
    if(preview.outcome!=='roll_required'||!asked)return setResult(preview);
    const mode=(asked.mode||'normal') as Mode,notice=(preview.notices as RollNotice[]|undefined)?.find(n=>n.roll===asked.id);
    setProposal({id:asked.id,mode,notice});setChosen(mode);setTyped(mode==='normal'?[0]:[0,0]);
    // Nothing proposed and the table rolls: the single tap was enough.
    if(dice.mode==='server'&&mode==='normal'&&!notice)await(ask?respond(ask,'normal'):finish(roll,'normal'));
  };
  const pick=(mode:Mode)=>{setChosen(mode);setTyped(mode==='normal'?[0]:[0,0]);};
  const wrong=typed.find(v=>v&&(v<1||v>sides));
  const ready=typed.every(v=>v>=1&&v<=sides);
  const busy=table.busy||!dice.loaded||!table.game.snapshot||table.game.snapshot.version<1;
  const list=attacks?weapons:checks;
  return <section className="panel one-click" aria-label={attacks?t.attacks:t.skills}>
    <h2>{attacks?(given===undefined?t.attacks:t.weapon):'🎲 '+t.skills}</h2>
    <DiceModeChoice table={table} dice={dice}/>
    {options&&!options.available&&<p className="muted small" role="status">{t.sheet}</p>}
    {unavailable.length>0&&<p className="muted small">{t.unavailable} {unavailable.join(', ')}</p>}
    {!attacks&&requests.filter(r=>r.status==='requested'&&r.check).map(r=><p key={r.hidden_roll_id} className="roll-asked" role="status">
      🎲 <strong>{t.asked} : {r.label||checkName(r.check!,table.lang)}</strong>{r.secret?` · ${t.secret}`:''} — {gmRollsIt(r,dice.mode)?t.gmRolls:t.lit}</p>)}
    {!attacks&&options&&(!options.available||unavailable.length>0)&&<RawRoll table={table} busy={busy} manual={dice.mode==='manual'}/>}
    {attacks&&given===undefined&&<label>{t.target}<select value={target} onChange={e=>setTarget(e.target.value)}><option value="">{t.choose}</option>
      {(targets||[]).filter(x=>x.id!==token.id).map(x=><option key={x.id} value={x.id}>{label(x.name)}</option>)}</select></label>}
    {attacks&&options&&!list.length&&<p className="muted small">{t.noWeapon}</p>}
    {attacks?<div className="roll-buttons">{list.map(r=><button key={r.key} type="button" className={current?.key===r.key?'roll-button chosen':'roll-button'}
        disabled={busy||!target} onClick={()=>start(r)}>{r.label} <strong>{signed(r.bonus)}</strong></button>)}</div>
      :(['save','skill','ability'] as const).map(kind=>{const items=list.filter(r=>r.key.startsWith(kind+'/'));
        return items.length>0&&<details key={kind} open={kind==='skill'||items.some(r=>!!requestOf(r))}><summary>{kind==='save'?t.saves:kind==='skill'?t.skills:t.abilities}</summary>
          <div className="roll-buttons">{items.map(r=><button key={r.key} type="button" className={'roll-button'+(current?.key===r.key?' chosen':'')+(requestOf(r)?' requested':'')}
            aria-describedby={requestOf(r)?'asked-'+r.key:undefined} disabled={busy} onClick={()=>start(r)}>{r.title} <strong>{signed(r.bonus)}</strong>
            {requestOf(r)&&<span id={'asked-'+r.key} className="sr-only">{t.asked}</span>}</button>)}</div></details>;})}
    {current&&proposal&&<form className="fields proposal" onSubmit={e=>{e.preventDefault();
        if(dice.mode==='server')finish(current,chosen);else if(ready)(proposal.id?finish(current,chosen,proposal.id,typed):fallback(current,chosen,typed));}}>
      <p className="eyebrow">{current.title} {signed(current.bonus)}</p>
      {proposal.notice&&<p className="small notice" role="status">{proposal.notice.message}</p>}
      {modes.length>1&&<div className="roll-modes" role="group">{modes.map(m=><button key={m} type="button"
        className={chosen===m?'toggle on':'toggle'} aria-pressed={chosen===m} onClick={()=>pick(m)}>{t[m]}{proposal.mode===m&&proposal.id?` (${t.proposed})`:''}</button>)}</div>}
      {dice.mode==='manual'&&typed.map((value,i)=><label key={i}>{dieText(typed.length>1?(i?t.second:t.first):t.die)}
        <input className="die-input" type="number" inputMode="numeric" pattern="[0-9]*" min={1} max={sides} required autoFocus={i===0} value={value||''}
          onChange={e=>setTyped(old=>old.map((v,j)=>j===i?Number(e.target.value):v))}/></label>)}
      {wrong!==undefined&&<p className="error" role="alert">{impossible(wrong,1,sides,table.lang)}</p>}
      <div className="controls"><button disabled={busy||dice.mode==='manual'&&!ready}>{dice.mode==='manual'?t.send:t.roll}</button></div>
    </form>}
    {current&&result&&<OneClickResult result={result} roll={current} attack={attacks} lang={table.lang} module={module}/>}
    {attacks&&current?.damage&&hit(result)&&<DamageRoll key={result.resolution_id} table={table} token={token} roll={current} attack={result}
      manual={dice.mode==='manual'} busy={busy}/>}
    {current&&raw&&<p className="roll-total" role="status">{t.down} {raw.total}</p>}
    {done&&!result&&<p className="roll-total" role="status">{t.sent}</p>}
  </section>;
}

const hit=(result:any)=>Boolean(result?.resolution_id&&(result.rules?.effects||[]).some((e:any)=>e.brick==='outcome.d20_test'&&e.success===true));
type Ask={id:string;dice:{count:number;faces:number}};

/** JU-10, JU-14: the hit lights the damage button. The table names the target and the critical of the recorded attack;
 *  rpg-rules says how many dice to roll for each part (doubled on a critical), real dice give their total per part.
 *  Rules engine unreachable: the table rolls the raw damage (real dice: each die typed), the GM applies it. */
function DamageRoll({table,token,roll,attack,manual,busy}:{table:Table;token:Token;roll:Roll;attack:any;manual:boolean;busy:boolean}){
  const t=TEXT[table.lang];
  const [asks,setAsks]=useState<Ask[]|null>(null),[typed,setTyped]=useState<number[]>([]);
  const [done,setDone]=useState<any>(null),[raw,setRaw]=useState<number|null>(null);
  const critical=(attack.rules?.effects||[]).some((e:any)=>e.brick==='outcome.d20_test'&&e.critical);
  const parts=roll.damage||[],expression=parts.map(p=>p.dice+(p.bonus?signed(p.bonus).replace('−','-'):'')).join('+');
  const action={kind:'damage',user:token.id,label:roll.label,damage:parts};
  const send=(extra:Record<string,unknown>)=>table.mutate('/resolve',{expected_version:table.game.snapshot!.version,action,attack:attack.resolution_id,
    lang:table.lang,...extra});
  const down=(answer:any)=>answer?.outcome==='gm_referral'&&['rules_unavailable','invalid_request'].includes(answer.rules?.referral?.reason);
  // Engine down: the raw damage goes through `/rolls` (journal, GM), each real die typed.
  const rawRoll=async(entered?:number[])=>{
    const answer=await table.mutate('/rolls',{expression,reason:`${roll.label} · ${t.damage}`,lang:table.lang,...(entered?{entered}:{})});
    if(answer)setRaw(answer.total);
  };
  const ask=(list:Ask[])=>{setAsks(list);setTyped(list.map(()=>0));};
  const dice=parts.flatMap(p=>{const [n,f]=p.dice.split('d').map(Number);return Array.from({length:n||0},()=>({id:'',dice:{count:1,faces:f}}));});
  const start=async()=>{
    if(!manual){const answer=await send({dice:'server'});if(!answer)return;return down(answer)?rawRoll():setDone(answer);}
    const preview=await send({dice:'manual',apply:false});
    if(!preview)return;
    const asked=(preview.rules?.rolls||[]).filter((r:any)=>r?.dice?.count&&r.dice.faces);
    if(preview.outcome==='roll_required'&&asked.length)return ask(asked.map((r:any)=>({id:r.id,dice:r.dice})));
    return down(preview)?ask(dice):setDone(preview);
  };
  const bounds=(a:Ask)=>[a.dice.count,a.dice.count*a.dice.faces];
  const wrong=asks?typed.map((v,i)=>v&&(v<bounds(asks[i])[0]||v>bounds(asks[i])[1])?i:-1).find(i=>i>=0):undefined;
  const ready=Boolean(asks&&typed.every(v=>v>0)&&wrong===undefined);
  const total=(done?.rules?.effects||[]).filter((e:any)=>e.brick==='outcome.damage').reduce((n:number,e:any)=>n+(e.total||0),0);
  const engine=Boolean(asks?.[0]?.id);
  return <div className="damage-roll">
    {!asks&&!done&&raw===null&&<div className="controls"><button type="button" className="roll-button lit" disabled={busy} onClick={start}>
      {t.damage} {parts.map(p=>p.dice).join(' + ')}</button></div>}
    {asks&&!done&&raw===null&&<form className="fields" onSubmit={async e=>{e.preventDefault();if(!ready)return;
        if(!engine)return rawRoll(typed);
        const answer=await send({dice:'manual',rolls:asks.map((a,i)=>({id:a.id,total:typed[i]}))});if(!answer)return;
        return down(answer)?ask(dice):setDone(answer);}}>
      {!engine&&<p className="small" role="status">{t.down}</p>}
      {asks.map((a,i)=>{const text=(engine?(critical?t.critDice:t.throw):t.throw).replace('{dice}',`${a.dice.count}d${a.dice.faces}`);
        return <label key={i}><span className="eyebrow">{text}</span>{engine?t.total:t.die.replace('d20','d'+a.dice.faces)}
          <input className="die-input" type="number" inputMode="numeric" pattern="[0-9]*" min={bounds(a)[0]} max={bounds(a)[1]} required autoFocus={i===0}
            value={typed[i]||''} onChange={e=>setTyped(old=>old.map((v,j)=>j===i?Number(e.target.value):v))}/></label>;})}
      {asks&&wrong!==undefined&&<p className="error" role="alert">{impossible(typed[wrong],bounds(asks[wrong])[0],bounds(asks[wrong])[1],table.lang)}</p>}
      <div className="controls"><button disabled={busy||!ready}>{t.send}</button></div>
    </form>}
    {done&&(done.outcome==='effects'?<p className="roll-total" role="status">{t.dealt} <strong data-field="damage">{total}</strong>{critical?` — ${t.critical}`:''}</p>
      :<p className="small" role="status">{t.referral}</p>)}
    {raw!==null&&<p className="roll-total" role="status">{t.rawDamage} {raw}. {t.rawNote}</p>}
  </div>;
}

/** Sheet unreachable or bonus unavailable: d20 plus the bonus the player says, rolled by the table; the GM decides. */
function RawRoll({table,busy,manual}:{table:Table;busy:boolean;manual:boolean}){
  const t=TEXT[table.lang];
  const [bonus,setBonus]=useState(0),[face,setFace]=useState(0),[total,setTotal]=useState<number|null>(null);
  const wrong=manual&&face&&(face<1||face>20)?face:undefined;
  return <form className="fields raw-roll" onSubmit={async e=>{e.preventDefault();
      const answer=await table.mutate('/rolls',{expression:`1d20${bonus<0?'-':'+'}${Math.abs(bonus)}`,reason:t.raw,lang:table.lang,...(manual?{entered:[face]}:{})});
      if(answer)setTotal(answer.total);}}>
    <label>{t.bonus}<input type="number" inputMode="numeric" min={-20} max={30} value={bonus} onChange={e=>setBonus(Number(e.target.value))}/></label>
    {manual&&<label>{t.die}<input className="die-input" type="number" inputMode="numeric" min={1} max={20} required value={face||''} onChange={e=>setFace(Number(e.target.value))}/></label>}
    {wrong!==undefined&&<p className="error" role="alert">{impossible(wrong,1,20,table.lang)}</p>}
    <div className="controls"><button className="secondary" disabled={busy||manual&&!(face>=1&&face<=20)}>{t.raw}</button></div>
    {total!==null&&<p className="roll-total" role="status">{t.raw} : {total}. {t.rawNote}</p>}
  </form>;
}

function OneClickResult({result,roll,attack,lang,module}:{result:any;roll:Roll;attack:boolean;lang:'fr'|'en';module:RulesModule}){
  const t=TEXT[lang];
  if(result.outcome==='gm_referral')return <p className="small" role="status">{t.referral}</p>;
  const test=(result.rules?.effects||[]).find((e:any)=>e.brick==='outcome.d20_test');
  if(!test)return <RollNotices notices={result.notices}/>;
  // A degree of success given by the rules (four in Starfinder 2e) is said with the module's name, critical included.
  const degree=test.degree?module.degrees.find(d=>d.id===test.degree)?.label||test.degree:null;
  const verdict=degree||(attack?(test.success?t.hit:t.miss):test.success===null||test.success===undefined?t.gm:test.success?t.success:t.failure);
  return <div className="roll-result" role="status">
    <p className="eyebrow">{roll.title}</p>
    <p className="die">{test.kept}{Array.isArray(test.dice)&&test.dice.length>1&&<small> ({test.dice.join(', ')})</small>}</p>
    <p>{typeof test.modifier==='number'&&<>{signed(test.modifier)} = </>}<strong data-field="total">{test.total}</strong></p>
    <p className="verdict"><strong>{verdict}</strong>{test.critical&&!degree?` — ${t.critical}`:''}</p>
    <RollNotices notices={result.notices}/>
  </div>;
}
