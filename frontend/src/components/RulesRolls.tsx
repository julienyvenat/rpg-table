/** Jets résolus par les règles (CDC États, lot 3): the effect of conditions said on each roll (ET-4), and real dice with
 *  the extra die asked when a condition imposes it (ET-5). The table only shows what rpg-rules decided: mode, causes and
 *  the die kept come from the server (`notices`), never from a list of conditions coded here (ET-0). */
import {useEffect,useMemo,useRef,useState} from 'react';
import {label} from '../modes';
import type {Table} from '../hooks/useTable';
import type {Token} from '../types';
import type {Catalog} from './Conditions';
import {AskGm,latestRequest,rangeNote} from './Ranges';
import type {RangeRequest,Ranges,Weapon} from './Ranges';

export type RollNotice={roll:string;creature?:string|null;mode?:string|null;message:string;reroll:boolean;entered?:number[];kept?:number;
  dice:{count:number;keep?:string|null}};
type Required={id:string;creature?:string;dice?:{count?:number;faces?:number;keep?:string}};

/** What the rules did to the roll, as the server says it (« Désavantage appliqué : Empoisonné »). */
export function RollNotices({notices}:{notices?:RollNotice[]}){
  if(!notices?.length)return null;
  return <ul className="roll-notices" role="status" aria-label="Effets des états sur le jet">
    {notices.map(n=><li key={n.roll} className={n.reroll?'reroll':''}>{n.message}</li>)}</ul>;
}

/** One field per die rpg-rules asks for; the dice already entered stay, the missing one is asked with its reason. */
export function RealDice({rolls,notices,reroll,busy,onSubmit}:{rolls:Required[];notices?:RollNotice[];reroll?:{id:string;entered:number[]}[];busy:boolean;
  onSubmit:(rolls:{id:string;dice:number[]}[])=>void}){
  const initial=()=>Object.fromEntries(rolls.map(r=>{const count=Math.max(1,r.dice?.count||1),entered=reroll?.find(x=>x.id===r.id)?.entered||[];
    return [r.id,Array.from({length:count},(_,i)=>entered[i]??0)];}));
  const [dice,setDice]=useState<Record<string,number[]>>(initial);
  useEffect(()=>setDice(initial()),[JSON.stringify(rolls),JSON.stringify(reroll)]);// eslint-disable-line react-hooks/exhaustive-deps
  const ready=rolls.every(r=>(dice[r.id]||[]).every(d=>d>=1&&d<=(r.dice?.faces||20)));
  return <form className="fields real-dice" onSubmit={e=>{e.preventDefault();if(ready)onSubmit(rolls.map(r=>({id:r.id,dice:dice[r.id]})));}}>
    {rolls.map(r=>{const faces=r.dice?.faces||20,notice=notices?.find(n=>n.roll===r.id),values=dice[r.id]||[];
      return <fieldset key={r.id}><legend>{values.length>1?`${values.length} dés (d${faces})`:`Votre dé (d${faces})`}</legend>
        {notice&&<p className="small notice">{notice.message}</p>}
        {values.map((value,i)=><label key={i}>{values.length>1?(i?'Second résultat':'Premier résultat'):'Résultat'}
          <input type="number" min={1} max={faces} required value={value||''} autoFocus={Boolean(notice?.entered)&&i===(notice?.entered?.length||0)}
            onChange={e=>setDice(old=>({...old,[r.id]:values.map((v,j)=>j===i?Number(e.target.value):v)}))}/></label>)}
      </fieldset>;})}
    <div className="controls"><button disabled={busy||!ready}>Valider les dés</button></div>
  </form>;
}

const DICE_KEY='rpg-table.dice-mode';
export function useDiceMode(){
  const [mode,setMode]=useState<'server'|'manual'>(()=>localStorage.getItem(DICE_KEY)==='manual'?'manual':'server');
  return [mode,(next:'server'|'manual')=>{localStorage.setItem(DICE_KEY,next);setMode(next);}] as const;
}

function summary(result:any,kind:string){
  if(!result)return '';
  if(result.outcome==='gm_referral')return result.rules?.referral?.reason==='rules_unavailable'?'Moteur de règles injoignable : le MJ tranche.':'Renvoyé au MJ : les règles ne peuvent pas trancher.';
  if(result.outcome==='roll_required')return result.server_rolls?.length?'':'Lancez vos dés.';
  const tests=(result.rules?.effects||[]).filter((e:any)=>e.brick==='outcome.d20_test');
  return tests.map((t:any)=>t.automatic==='fail'?'Échec automatique.':`Total ${t.total} : ${t.success?(kind==='attack_roll'?'touché':'réussite'):(kind==='attack_roll'?'raté':'échec')}${t.critical?' (critique)':''}.`).join(' ');
}

const KINDS:[string,string][]=[['attack_roll','Attaque'],['saving_throw','Sauvegarde'],['ability_check','Test de caractéristique']];

/** A roll the rules resolve with the table's context, conditions included: attack, save or check (ET-4 to ET-6).
 *  A player rolls for their character; the GM picks who rolls. Damage and narration stay with the GM. */
export function RulesRoll({table,catalog,rollers,targets,kinds=KINDS.map(k=>k[0]),title='Jet avec les règles',range}:{table:Table;catalog:Catalog;rollers:Token[];targets:Token[];
  kinds?:string[];title?:string;range?:{weapon:Weapon;ranges:Ranges;requests:RangeRequest[]}}){
  const snapshot=table.game.snapshot!;
  const [kind,setKind]=useState(kinds[0]),[roller,setRoller]=useState(rollers[0]?.id||''),[target,setTarget]=useState(''),[bonus,setBonus]=useState(0);
  const [ability,setAbility]=useState(''),[dc,setDc]=useState(10),[mode,setMode]=useDiceMode(),[result,setResult]=useState<any>(null);
  const body=useRef<Record<string,unknown>|null>(null);
  useEffect(()=>{if(!rollers.some(t=>t.id===roller))setRoller(rollers[0]?.id||'');},[rollers,roller]);
  const others=useMemo(()=>targets.filter(t=>t.id!==roller),[targets,roller]);
  // CDC Mesure des distances, lot 2: the weapon's range checked by the table (MD-7), an exception granted by the GM (MD-13).
  const source=kind==='attack_roll'?range?.weapon.source:undefined,band=source&&target?range!.ranges.bands[target]:undefined;
  const request=source&&target?latestRequest(range!.requests,roller,target,source):undefined;
  const blocked=band?.band==='out_of_range'&&request?.status!=='accepted';
  const send=async(extra:Record<string,unknown>={})=>{
    const action:Record<string,unknown>={kind,user:roller,label:source?range!.weapon.label:KINDS.find(k=>k[0]===kind)?.[1],
      rollers:[kind==='attack_roll'?{creature:roller,modifier:bonus}:roller],
      ...(kind==='attack_roll'?{target}:{ability,dc})};
    body.current={action,dice:mode,lang:table.lang,...(source?{range:source}:{}),...(request?.status==='accepted'?{range_exception:request.id}:{})};
    const answer=await table.mutate('/resolve',{expected_version:table.game.snapshot!.version,...body.current,...extra});
    if(answer)setResult(answer);
  };
  const ready=Boolean(roller)&&(kind==='attack_roll'?Boolean(target):Boolean(ability));
  // MD-13: granted by the GM while the player waits, the roll goes at once, as if they had just pressed « Lancer ».
  // Only that live change: an exception already granted (after a reload) waits for « Lancer ».
  const seen=useRef<{id?:string;status?:string}>({});
  useEffect(()=>{const before=seen.current;seen.current={id:request?.id,status:request?.status};
    if(request?.status==='accepted'&&before.id===request.id&&before.status==='pending'&&ready){setResult(null);send();}},[request?.status,request?.id]);// eslint-disable-line react-hooks/exhaustive-deps
  if(!rollers.length)return null;
  const asked=result?.outcome==='roll_required'&&mode==='manual'?(result.rules?.rolls||[]) as Required[]:[];
  return <section className="panel rules-roll" aria-label={title}>
    <h2>{title}</h2>
    <form className="fields" onSubmit={e=>{e.preventDefault();setResult(null);send();}}>
      {kinds.length>1&&<label>Jet<select value={kind} onChange={e=>setKind(e.target.value)}>{KINDS.filter(k=>kinds.includes(k[0])).map(([id,name])=><option key={id} value={id}>{name}</option>)}</select></label>}
      {rollers.length>1&&<label>Qui lance<select value={roller} onChange={e=>setRoller(e.target.value)}>{rollers.map(t=><option key={t.id} value={t.id}>{label(t.name)}</option>)}</select></label>}
      {kind==='attack_roll'?<>
        <label>Cible<select required value={target} onChange={e=>setTarget(e.target.value)}><option value="">Choisir…</option>
          {others.map(t=>{const b=source?range!.ranges.bands[t.id]:undefined;
            return <option key={t.id} value={t.id} className={b?.band==='out_of_range'?'out-of-range':undefined}>{label(t.name)}{b?` — ${rangeNote(b,range!.ranges.approximate)}`:''}</option>;})}</select></label>
        <label>Bonus d’attaque<input type="number" min={-20} max={30} value={bonus} onChange={e=>setBonus(Number(e.target.value))}/></label>
      </>:<>
        <label>Caractéristique<select required value={ability} onChange={e=>setAbility(e.target.value)}><option value="">Choisir…</option>
          {catalog.abilities.map(a=><option key={a.id} value={a.id}>{a.name}</option>)}</select></label>
        <label>DD annoncé<input type="number" min={0} max={40} value={dc} onChange={e=>setDc(Number(e.target.value))}/></label>
      </>}
      <fieldset className="dice-mode"><legend>Dés</legend>
        <label className="check"><input type="radio" name={'dice-'+title} checked={mode==='server'} onChange={()=>setMode('server')}/>Dés de la table</label>
        <label className="check"><input type="radio" name={'dice-'+title} checked={mode==='manual'} onChange={()=>setMode('manual')}/>Vrais dés</label></fieldset>
      {blocked?<AskGm table={table} user={roller} target={target} weapon={range!.weapon} request={request}/>
        :<div className="controls"><button disabled={table.busy||!ready||snapshot.version<1}>Lancer</button></div>}
    </form>
    {asked.length>0&&<RealDice rolls={asked} notices={result.notices} reroll={result.reroll} busy={table.busy} onSubmit={rolls=>send({rolls})}/>}
    {asked.length===0&&<RollNotices notices={result?.notices}/>}
    {result&&summary(result,kind)&&<p className="small" role="status">{summary(result,kind)}</p>}
  </section>;
}

/** The last effects of conditions on rolls at the table, as broadcast with each resolution (`rules.resolved`). */
export function useRollNotices(table:Table){
  return useMemo(()=>{
    const items:RollNotice[]=[];
    for(const event of table.game.events)if(event.type==='rules.resolved'&&Array.isArray(event.payload?.notices))items.push(...event.payload.notices);
    return items.slice(-3).reverse();
  },[table.game.events]);
}
