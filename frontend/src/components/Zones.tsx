/** Zones d'effet (CDC Zones d'effet, lots 0 à 3): « Voir la carte », touch pad, live template, GM correction. */
import {useCallback,useEffect,useMemo,useRef,useState} from 'react';
import {api} from '../api';
import {BattleMap} from './BattleMap';
import type {MapElement} from './BattleMap';
import {label,op,pretty} from '../modes';
import type {Table} from '../hooks/useTable';
import type {Token} from '../types';

type Shape={geometry:string;width_ratio:number;default_width_feet:number|null;label:string};
type Catalog={available:boolean;shapes:Record<string,Shape>;grid:{snap:boolean;distance_per_cell:number;unit:string};coverage_threshold?:number|null};
type Spec={spell:string;available:boolean;reason?:string;area?:{shape:string;size_feet:number;width_feet?:number}|null;range?:{kind:string;feet?:number|null}|null;range_feet?:number|null;slot_level?:number|null};
type Check={status:'checked'|'unchecked';in_range:boolean|null;touched:string[];coverage:Record<string,number>;cells:number[][]|null;fallback:string|null;coverage_threshold:number|null;range_feet:number|null;house_rules?:string[]};
export type Zone={id:string;placement_id:string;status:string;actor_sub:string;user:string|null;spell:string|null;label:string|null;template:any;check:Check&{status:string};targets:string[]|null;outcome:string|null};

const REASONS:Record<string,string>={not_prepared:'Ce sort n’est pas préparé.',no_slot:'Plus d’emplacement de sort disponible.',no_slots:'Plus d’emplacement de sort disponible.',
  rules_unavailable:'Les règles ne répondent pas : tracez la zone du sort à la main, le MJ choisira les créatures touchées.',recipe_not_validated:'La recette de ce sort n’est pas encore validée : choisissez une forme libre, le MJ tranchera.'};
const FRAME_MS=40;

/** ZE-1: the same public view as the TV, on a phone or a tablet (backup TV, remote play). */
export function MapScreen({table,onClose}:{table:Table;onClose:()=>void}){
  const snapshot=table.game.snapshot!;
  return <div className="map-screen" role="dialog" aria-modal="true" aria-label="Carte de la table">
    <header className="bar"><h2>Carte de la table</h2><span className="muted small">Même vue que la télé</span><button className="quiet" onClick={onClose}>Fermer la carte</button></header>
    <BattleMap snapshot={snapshot} session={table.session} subject="" role="player" view="tv" readonly lang={table.lang} move={()=>{}} zones={table.game.zones}/>
  </div>;
}

function nameOf(tokens:Token[],id:string){const t=tokens.find(x=>x.id===id);return t?label(t.name):'Créature cachée';}

/** ZE-2 to ZE-9: touch pad with a mini-map. The table draws the template while the finger slides and asks the
 *  rules only when it stops; « Valider » stays disabled until the template is green. */
export function ZonePad({table,caster,spells,gm=false,onClose}:{table:Table;caster:string|null;spells:string[];gm?:boolean;onClose:()=>void}){
  const snapshot=table.game.snapshot!;
  const [catalog,setCatalog]=useState<Catalog|null>(null);
  const [placementId,setPlacementId]=useState(op);
  const [choice,setChoice]=useState(spells.length?'spell:'+spells[0]:'free');
  const [user,setUser]=useState<string|null>(caster);
  const [spec,setSpec]=useState<Spec|null>(null);
  const [shape,setShape]=useState(''),[size,setSize]=useState(20),[width,setWidth]=useState(5),[range,setRange]=useState('');
  const [check,setCheck]=useState<Check|null>(null),[checking,setChecking]=useState(false),[message,setMessage]=useState('');
  const [submitted,setSubmitted]=useState<Zone|null>(null);
  const handle=useRef<MapElement|null>(null);
  const draft=useRef<any>(null),checked=useRef(''),sent=useRef(0),timer=useRef<ReturnType<typeof setTimeout>|undefined>(undefined);
  const spell=choice.startsWith('spell:')?choice.slice(6):null;
  const [reload,setReload]=useState(0);
  useEffect(()=>{api(`${table.base}/zones/catalog?lang=${table.lang}`).then((value:Catalog)=>{setCatalog(value);const first=Object.keys(value.shapes)[0];if(first)setShape(s=>s&&s in value.shapes?s:first);}).catch(()=>setCatalog({available:false,shapes:{},grid:{snap:true,distance_per_cell:5,unit:'ft'}}));},[table.base,table.lang,reload]);
  // Rules down: fallback shapes for now; the system's own shapes come back as soon as the rules answer again.
  useEffect(()=>{if(catalog&&!catalog.available){const retry=setTimeout(()=>setReload(n=>n+1),15000);return()=>clearTimeout(retry);}},[catalog]);
  // A spell fixes the shape, the size and the range (read by rpg-rules in its recipe).
  useEffect(()=>{
    setSpec(null);setCheck(null);setMessage('');checked.current='';
    if(!spell||!user||!table.me)return;
    let active=true;
    api(table.base+'/zones/template',{method:'POST',body:JSON.stringify({user,spell,lang:table.lang})},table.me.csrf_token)
      .then((value:Spec)=>{if(!active)return;setSpec(value);if(!value.available)setMessage(REASONS[value.reason||'']||'Ce sort est indisponible pour l’instant.');else if(!value.area)setMessage('Ce sort n’a pas de zone d’effet : choisissez une forme libre ou une flèche.');})
      .catch(()=>{if(active){setSpec({spell,available:false,reason:'rules_unavailable'});setMessage(REASONS.rules_unavailable);}});
    return()=>{active=false;};
  },[spell,user,table.base,table.lang,table.me]);
  const free=shape?{shape,size_feet:size,...(catalog?.shapes[shape]?.geometry==='line'?{width_feet:width}:{})}:null;
  // Rules down: the caster draws the spell's zone by hand, unchecked, and the GM picks the creatures (never blocks the turn).
  const manual=Boolean(spell&&spec&&!spec.available&&spec.reason==='rules_unavailable');
  const area=spell?spec?.area||(manual?free:null):free;
  const geometry=area?catalog?.shapes[area.shape]?.geometry:undefined;
  const selfOrigin=spell?spec?.range?.kind==='self':!range&&Boolean(user)&&['cone','line','square_from_face'].includes(geometry||'');
  const placement=useMemo(()=>{
    if(choice==='arrow')return {placement_id:placementId,mode:'arrow'};
    if(!area||!geometry||submitted)return null;
    return {placement_id:placementId,mode:'template',shape:area.shape,geometry,size_feet:area.size_feet,width_feet:area.width_feet,
      width_ratio:catalog?.shapes[area.shape]?.width_ratio||1,self_origin:selfOrigin,caster:user};
  },[choice,placementId,area?.shape,area?.size_feet,area?.width_feet,geometry,selfOrigin,user,submitted,catalog]);
  const frame=(detail:any,state:string)=>{
    const template=detail.template&&geometry?{...detail.template,geometry,width_ratio:catalog?.shapes[detail.template.shape]?.width_ratio||1}:undefined;
    table.game.transient('zone.preview',{placement_id:placementId,state,...(template?{template}:{}),arrows:detail.arrows||[],...(user?{user}:{}),...(spell?{label:pretty(spell)}:{})});
  };
  const onDraft=useCallback((detail:any)=>{
    // A real change of the template (battlemap.js emits nothing for jitter): the previous verdict no longer holds.
    draft.current=detail;checked.current='';setCheck(null);setMessage('');
    // ZE-5b: one frame per 40 ms at most, the latest always wins; no rules call while sliding.
    const wait=FRAME_MS-(performance.now()-sent.current);
    clearTimeout(timer.current);
    if(wait<=0){sent.current=performance.now();frame(detail,'drag');}
    else timer.current=setTimeout(()=>{sent.current=performance.now();frame(draft.current,'drag');},wait);
  },[placementId,geometry,user,spell,catalog]);
  const body=(template:any)=>({placement_id:placementId,template:{shape:template.shape,...(template.size_feet?{size_feet:template.size_feet}:{}),...(template.width_feet?{width_feet:template.width_feet}:{}),
    ...(template.origin?{origin:template.origin}:{}),...(template.direction?{direction:template.direction}:{})},
    ...(user?{user}:{}),...(spell?{spell,label:pretty(spell)}:{}),...(!spell&&gm&&range?{range_feet:Number(range)}:{}),lang:table.lang});
  const onStop=useCallback(async(detail:any)=>{
    draft.current=detail;clearTimeout(timer.current);
    const key=detail.template?JSON.stringify(body(detail.template)):'';
    // Same template (finger rested, then lifted): the rules already answered and every screen shows it; no new frame.
    if(key&&key===checked.current)return;
    frame(detail,'idle');
    if(!detail.template||!table.me)return;
    checked.current=key;setChecking(true);
    try{
      const result:Check=await api(table.base+'/zones/check',{method:'POST',body:key},table.me.csrf_token);
      if(checked.current!==key)return;
      setCheck(result);
      handle.current?.zoneStatus({state:result.status,in_range:result.in_range,fallback:result.fallback,touched:result.touched,cells:result.cells});
      setMessage(result.in_range===false?'Hors de portée':result.fallback?'Les règles ne répondent pas : le MJ choisira les créatures touchées.':'');
    }catch(err){if(checked.current===key){checked.current='';setMessage('La vérification a échoué. Replacez le gabarit pour réessayer.');}}
    finally{setChecking(false);}
  },[placementId,user,spell,range,gm,table.base,table.me,table.lang,geometry,catalog]);
  const valid=Boolean(check&&check.in_range!==false&&draft.current?.template&&JSON.stringify(body(draft.current.template))===checked.current);
  const submit=async()=>{
    if(!valid||!table.me)return;
    try{
      const zone=await api(table.base+'/zones',{method:'POST',body:JSON.stringify({...body(draft.current.template),operation_id:op()})},table.me.csrf_token);
      setSubmitted(zone);setMessage('Envoyé au MJ : il confirme les créatures touchées avant d’appliquer l’effet.');
    }catch(err){setMessage((err as Error).message==='request_failed'?'Validation refusée : replacez le gabarit à portée.':'Validation refusée : replacez le gabarit à portée.');}
  };
  const cancel=async()=>{if(submitted&&table.me){await api(table.base+'/zones/'+submitted.id.replace('zone/','')+'/cancel',{method:'POST',body:JSON.stringify({operation_id:op()})},table.me.csrf_token).catch(()=>{});}};
  const close=async()=>{clearTimeout(timer.current);if(!submitted)table.game.transient('zone.preview',{placement_id:placementId,state:'clear'});onClose();};
  // A pending template disappears from the pad once the GM applied or cancelled it.
  const last=table.game.events.at(-1);
  useEffect(()=>{if(submitted&&last?.type==='zone.applied'&&last.payload?.id===submitted.id)setMessage('Le MJ a appliqué l’effet.');},[last,submitted]);
  const restart=()=>{setSubmitted(null);setCheck(null);setMessage('');checked.current='';draft.current=null;setPlacementId(op());};
  const tokens=snapshot.tokens;
  const touched=check?.touched||[];
  const casters=gm?tokens:tokens.filter(t=>t.id===caster);
  return <div className="zone-pad" role="dialog" aria-modal="true" aria-label="Placer une zone">
    <header className="bar"><h2>Placer une zone</h2><button className="quiet" onClick={close}>Fermer</button></header>
    <div className="zone-controls">
      {gm&&<label>Origine<select value={user||''} onChange={e=>setUser(e.target.value||null)}><option value="">Aucune créature</option>{casters.map(t=><option key={t.id} value={t.id}>{label(t.name)}</option>)}</select></label>}
      <label>Zone<select value={choice} disabled={Boolean(submitted)} onChange={e=>{setChoice(e.target.value);restart();}}>
        {spells.map(s=><option key={s} value={'spell:'+s}>{pretty(s)}</option>)}
        <option value="free">Forme libre</option><option value="arrow">Flèche (montrer une direction)</option></select></label>
      {(choice==='free'||manual)&&<div className="fields">
        <label>Forme<select value={shape} onChange={e=>setShape(e.target.value)}>{Object.entries(catalog?.shapes||{}).map(([key,value])=><option key={key} value={key}>{value.label}</option>)}</select></label>
        <label>Taille (pieds)<input type="number" min={1} max={1000} value={size} onChange={e=>setSize(Math.max(1,Number(e.target.value)||1))}/></label>
        {geometry==='line'&&<label>Largeur (pieds)<input type="number" min={1} max={100} value={width} onChange={e=>setWidth(Math.max(1,Number(e.target.value)||1))}/></label>}
        {gm&&!spell&&<label>Portée (pieds, option)<input type="number" min={0} max={10000} value={range} onChange={e=>setRange(e.target.value)}/></label>}
      </div>}
      {spec?.available&&spec.area&&<p className="muted small">{catalog?.shapes[spec.area.shape]?.label||spec.area.shape} de {spec.area.size_feet} pieds{spec.range_feet?` · portée ${spec.range_feet} pieds`:spec.range?.kind==='self'?' · depuis le lanceur':''}</p>}
      {catalog&&!catalog.available&&<p className="muted small">Formes indisponibles : les règles ne répondent pas.</p>}
      {catalog?.grid.snap===false&&<p className="muted small">Carte sans quadrillage : placement libre.</p>}
    </div>
    <BattleMap snapshot={snapshot} session={table.session} subject={table.me!.subject} role={gm?'gm':'player'} lang={table.lang} move={()=>{}} handle={handle}
      zones={table.game.zones} placement={placement} onDraft={onDraft} onStop={onStop}/>
    <div className="zone-result" aria-live="polite">
      {checking&&<p className="muted small" role="status">Vérification par les règles…</p>}
      {message&&<p className={check?.in_range===false?'out-of-range':''} role="status">{message}</p>}
      {check&&check.status==='checked'&&<p className="small">{touched.length?`Créatures touchées : ${touched.map(id=>nameOf(tokens,id)).join(', ')}`:'Aucune créature touchée.'}{check.coverage_threshold!=null?` · seuil ${Math.round(check.coverage_threshold*100)} %`:''}</p>}
    </div>
    <div className="controls">
      {choice==='arrow'?<button className="secondary" onClick={()=>handle.current?.clearArrows()}>Effacer les flèches</button>:
        submitted?<><button className="secondary" onClick={cancel}>Annuler la zone</button><button className="quiet" onClick={restart}>Nouvelle zone</button></>:
        <button disabled={!valid||checking} onClick={submit}>Valider</button>}
    </div>
  </div>;
}

/** Pending templates for the GM (ZE-10): add or remove creatures, then apply; the effect is resolved by the rules. */
export function GmZones({table,readonly=false}:{table:Table;readonly?:boolean}){
  const snapshot=table.game.snapshot!;
  const [zones,setZones]=useState<Zone[]>([]),[chosen,setChosen]=useState<Record<string,string[]>>({}),[notes,setNotes]=useState<Record<string,string>>({});
  const load=useCallback(()=>api(table.base+'/zones?status=pending').then(value=>setZones(Array.isArray(value?.items)?value.items:[])).catch(()=>{}),[table.base]);
  useEffect(()=>{load();},[load]);
  const last=table.game.events.at(-1);
  useEffect(()=>{if(last&&(last.type==='zone.pending'||last.type==='zone.applied'))load();},[last,load]);
  const targets=(zone:Zone)=>chosen[zone.id]??zone.check.touched;
  const toggle=(zone:Zone,id:string)=>setChosen(old=>{const current=old[zone.id]??zone.check.touched;return {...old,[zone.id]:current.includes(id)?current.filter(x=>x!==id):[...current,id]};});
  const apply=async(zone:Zone,confirm=false)=>{
    const result=await table.mutate('/zones/'+zone.id.replace('zone/','')+'/apply',{expected_version:snapshot.version,targets:targets(zone),confirm_consumption:confirm,lang:table.lang});
    if(!result)return;
    if(result.status==='pending')setNotes(old=>({...old,[zone.id]:result.needs==='confirmation'?'confirm':'Le sort est refusé par les règles (emplacement, préparation…).'}));
    else{setNotes(old=>({...old,[zone.id]:''}));load();}
  };
  const cancel=async(zone:Zone)=>{if(await table.mutate('/zones/'+zone.id.replace('zone/','')+'/cancel',{}))load();};
  if(!zones.length)return null;
  return <section className="panel zones-panel" aria-label="Zones à confirmer"><div className="section-title"><h2>Zones à confirmer</h2><span>{zones.length}</span></div>
    {zones.map(zone=>{const list=targets(zone);return <article key={zone.id} className="zone-entry">
      <h3>{zone.label||(zone.spell?pretty(zone.spell):zone.template?.shape)}{zone.user?` · ${nameOf(snapshot.tokens,zone.user)}`:''}</h3>
      {zone.check.status==='unchecked'?<p className="muted small">Règles indisponibles : choisissez vous-même les créatures touchées.</p>:
        <p className="muted small">Calculé par les règles{zone.check.coverage_threshold!=null?` · seuil ${Math.round(zone.check.coverage_threshold*100)} %`:''}{zone.check.house_rules?.length?' · règle maison':''}</p>}
      <fieldset className="targets"><legend>Créatures touchées</legend>{snapshot.tokens.map(t=><label key={t.id} className={'target'+(list.includes(t.id)?' chosen':'')}>
        <input type="checkbox" disabled={readonly} checked={list.includes(t.id)} onChange={()=>toggle(zone,t.id)}/>{label(t.name)}{zone.check.touched.includes(t.id)?'':' (ajout)'}{t.visibility==='gm'?' · caché':''}</label>)}</fieldset>
      {notes[zone.id]&&notes[zone.id]!=='confirm'&&<p role="alert">{notes[zone.id]}</p>}
      {!readonly&&<div className="controls">{notes[zone.id]==='confirm'?<button onClick={()=>apply(zone,true)}>Confirmer la composante et appliquer</button>:<button disabled={table.busy} onClick={()=>apply(zone)}>Appliquer l’effet</button>}
        <button className="quiet" onClick={()=>cancel(zone)}>Annuler</button></div>}
    </article>;})}
  </section>;
}
