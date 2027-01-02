/** Mesure des distances, lot 2 (MD-7, MD-12 à MD-14) : la portée quand on vise, les cibles hors de portée grisées mais
 *  sélectionnables, « Demander au MJ », et la décision du MJ d'un clic. La table calcule les bandes avec rpg-rules, pour
 *  les seules créatures que le joueur voit ; moteur indisponible, la distance est approximative et rien n'est grisé. */
import {useCallback,useEffect,useMemo,useState} from 'react';
import {api} from '../api';
import {label,pretty} from '../modes';
import type {Table} from '../hooks/useTable';
import type {Character,Snapshot} from '../types';

export type RangeSource={item?:string;spell?:string};
export type Weapon={label:string;source?:RangeSource};
export type Band={target:string;band:'normal'|'long'|'out_of_range'|null;disadvantage:boolean;distance_meters:number|null;distance_cells?:number|null;
  normal_meters:number|null;long_meters:number|null};
export type Ranges={bands:Record<string,Band>;approximate:boolean};
export type RangeRequest={id:string;status:'pending'|'accepted'|'refused'|'used';actor_sub:string;user:string;target:string;
  source:RangeSource;label:string|null;range:Band&{approximate?:boolean};decided_by:'gm'|'ai'|null;reason:string|null};

const bare=(ref:string)=>ref.replace(/^rules:/,'');
const same=(a?:RangeSource,b?:RangeSource)=>Boolean(a&&b)&&a!.item===b!.item&&a!.spell===b!.spell;
const metres=(value:number|null)=>value==null?'?':`${(Math.round(value*10)/10).toLocaleString('fr')} m`;

/** Armes équipées et sorts de la fiche : chacun avec sa source de portée pour rpg-rules. */
export function weaponsOf(character?:Character):Weapon[]{
  const detail=character?.detail;
  const weapons=(detail?.inventory||[]).filter(i=>i.equipped&&bare(i.ref).startsWith('equipment/')).map(i=>({label:pretty(i.ref),source:{item:bare(i.ref)}}));
  const spells=(detail?.spells||[]).filter(s=>bare(s).startsWith('spell/')).map(s=>({label:pretty(s),source:{spell:bare(s)}}));
  return [...weapons,...spells];
}

/** Bandes de portée de chaque cible visible pour `user` avec `source` ; recalculées quand un jeton bouge. */
export function useRanges(table:Table,user:string|undefined,source:RangeSource|undefined):Ranges{
  const snapshot=table.game.snapshot;
  const positions=(snapshot?.tokens||[]).map(t=>`${t.id}:${t.x}:${t.y}`).join('|');
  const key=source?JSON.stringify(source):'';
  const [ranges,setRanges]=useState<Ranges>({bands:{},approximate:false});
  useEffect(()=>{
    if(!user||!key||!table.me){setRanges({bands:{},approximate:false});return;}
    let live=true;
    api(`${table.base}/ranges`,{method:'POST',body:JSON.stringify({user,source:JSON.parse(key),lang:table.lang})},table.me.csrf_token)
      .then((answer:any)=>{if(live)setRanges({approximate:Boolean(answer?.approximate),
        bands:Object.fromEntries((answer?.targets||[]).map((b:Band)=>[b.target,b]))});})
      .catch(()=>{if(live)setRanges({bands:{},approximate:true});});
    return()=>{live=false;};
  },[user,key,positions,table.base,table.me,table.lang]);// eslint-disable-line react-hooks/exhaustive-deps
  return ranges;
}

/** « 12 m · hors de portée (1,5 m) » : ce que la ligne d'une cible dit de sa portée. */
export function rangeNote(band:Band|undefined,approximate=false){
  if(!band)return '';
  const cells=band.distance_cells,squares=cells==null?'':` (${cells} ${cells===1?'case':'cases'})`;
  const distance=(approximate?'≈ ':'')+metres(band.distance_meters)+squares;
  if(band.band==='normal')return `${distance} · à portée`;
  if(band.band==='long')return `${distance} · portée longue : désavantage`;
  if(band.band==='out_of_range')return `${distance} · hors de portée (${metres(band.normal_meters)}${band.long_meters!=null?` / ${metres(band.long_meters)}`:''})`;
  return distance;
}

/** La portée de l'arme ou du sort choisi, en une ligne (MD-7). */
export function RangeLine({weapon,ranges}:{weapon?:Weapon;ranges:Ranges}){
  const band=Object.values(ranges.bands)[0];
  if(!weapon?.source)return null;
  if(ranges.approximate)return <p className="small muted range-line">Distances approximatives : le moteur de règles ne répond pas, rien n’est grisé.</p>;
  if(!band||band.normal_meters==null)return null;
  return <p className="small range-line">Portée {metres(band.normal_meters)}{band.long_meters!=null&&<> ; portée longue {metres(band.long_meters)} (désavantage)</>}</p>;
}

/** Mes demandes d'exception de portée, la plus récente par cible et source : relues au chargement, puis en direct. */
export function useRangeRequests(table:Table){
  const [loaded,setLoaded]=useState<RangeRequest[]>([]);
  useEffect(()=>{
    if(!table.me)return;
    let live=true;
    api(`${table.base}/range-requests`,{},table.me.csrf_token).then((answer:any)=>{if(live&&Array.isArray(answer?.items))setLoaded(answer.items);}).catch(()=>{});
    return()=>{live=false;};
  },[table.base,table.me]);
  return useMemo(()=>{
    const items=new Map<string,RangeRequest>();
    for(const item of [...loaded].reverse())items.set(item.id,item);
    for(const event of table.game.events)if(event.type==='range_request.updated'&&event.payload?.id)items.set(event.payload.id,event.payload);
    return [...items.values()];
  },[loaded,table.game.events]);
}

export function latestRequest(requests:RangeRequest[],user:string|undefined,target:string,source?:RangeSource){
  return requests.filter(r=>r.user===user&&r.target===target&&same(r.source,source)).at(-1);
}

/** MD-12 : la cible grisée reste choisie ; un bouton envoie la demande au MJ, puis la réponse s'affiche ici. */
export function AskGm({table,user,target,weapon,request}:{table:Table;user:string;target:string;weapon:Weapon;request?:RangeRequest}){
  const enabled=table.game.snapshot?.range_requests!==false;
  const ask=()=>table.mutate('/range-requests',{user,target,source:weapon.source,label:weapon.label,lang:table.lang});
  if(request?.status==='pending')return <p className="small range-ask" role="status">Demande envoyée au MJ : en attente de sa réponse…</p>;
  if(request?.status==='accepted')return <p className="small range-ask granted" role="status">Le MJ accorde l’exception de portée.{request.reason?` ${request.reason}`:''}</p>;
  return <div className="range-ask">
    {request?.status==='refused'&&<p className="small" role="status">Le MJ refuse : {request.reason||'la cible reste hors de portée.'}</p>}
    {enabled?<button type="button" className="secondary" disabled={table.busy} onClick={ask}>Demander au MJ</button>
      :<p className="small muted">Cible hors de portée ; le MJ a coupé les demandes d’exception pour cette séance.</p>}
  </div>;
}

function names(snapshot:Snapshot){return Object.fromEntries(snapshot.tokens.map(t=>[t.id,label(t.name)]));}

/** YVE-555, écran du MJ en combat : une carte « Demande de X » par demande en attente, « Refuser / Accorder » d'un clic
 *  (la raison reste facultative). Le réglage de séance et l'historique sont dans ☰ Règles (GmRangeRequests). L'hôte d'un MJ IA
 *  voit la demande et ce que le MJ IA en a décidé, sans boutons. */
export function RangeRequestCards({table,readonly=false}:{table:Table;readonly?:boolean}){
  const snapshot=table.game.snapshot!,requests=useRangeRequests(table),who=names(snapshot);
  const [reasons,setReasons]=useState<Record<string,string>>({});
  const decide=(item:RangeRequest,accepted:boolean)=>table.mutate(`/range-requests/${item.id.replace('range-request/','')}/decision`,
    {accepted,...(reasons[item.id]?.trim()?{reason:reasons[item.id].trim()}:{})});
  const shown=requests.filter(r=>r.status==='pending').concat(readonly?requests.filter(r=>r.status!=='pending').slice(-3):[]);
  return <>{shown.map(item=><section key={item.id} className="panel gold-card range-card" aria-label={`Demande de ${who[item.user]||'personnage'}`}>
    <h2>Demande de {who[item.user]||'personnage'}</h2>
    <p className="small">{item.label||'Attaque'} contre {who[item.target]||'cible'} : {rangeNote(item.range,item.range?.approximate)}.</p>
    {item.status==='pending'&&!readonly?<>
      <input aria-label="Raison (facultatif)" placeholder="Raison (facultatif)" maxLength={500} value={reasons[item.id]||''} onChange={event=>setReasons({...reasons,[item.id]:event.target.value})}/>
      <div className="controls"><button type="button" className="quiet" disabled={table.busy} onClick={()=>decide(item,false)}>Refuser</button>
        <button type="button" disabled={table.busy} onClick={()=>decide(item,true)}>Accorder</button></div></>
      :<small>{{pending:'en attente',accepted:'accordée',refused:'refusée',used:'utilisée'}[item.status]}{item.decided_by==='ai'?' par le MJ IA':''}{item.reason?` : ${item.reason}`:''}</small>}
  </section>)}</>;
}

/** MD-13 : le MJ humain accepte ou refuse d'un clic ; il peut couper les demandes pour la séance. Avec le MJ IA, l'hôte
 *  voit les demandes et ce que le MJ IA en a décidé (MD-14). */
export function GmRangeRequests({table,readonly=false}:{table:Table;readonly?:boolean}){
  const snapshot=table.game.snapshot!,requests=useRangeRequests(table),who=names(snapshot);
  const [reasons,setReasons]=useState<Record<string,string>>({});
  const enabled=snapshot.range_requests!==false;
  const decide=useCallback((item:RangeRequest,accepted:boolean)=>table.mutate(`/range-requests/${item.id.replace('range-request/','')}/decision`,
    {accepted,...(reasons[item.id]?.trim()?{reason:reasons[item.id].trim()}:{})}),[table,reasons]);
  const recent=requests.filter(r=>r.status==='pending').concat(requests.filter(r=>r.status!=='pending').slice(-3));
  return <section className="panel range-requests" aria-label="Demandes d’exception de portée">
    <h2>Demandes d’exception de portée</h2>
    {!readonly&&<label className="check"><input type="checkbox" checked={enabled}
      onChange={event=>table.mutate('/range-requests',{expected_version:snapshot.version,enabled:event.target.checked},'PATCH')}/>Les joueurs peuvent demander une exception (séance)</label>}
    {recent.length?<ul className="list">{recent.map(item=><li key={item.id}>
      <span>{who[item.user]||'Personnage'} → {who[item.target]||'cible'} : {item.label||'attaque'}, {rangeNote(item.range,item.range?.approximate)}</span>
      {item.status==='pending'&&!readonly?<div className="controls">
        <input aria-label="Raison (facultatif)" placeholder="Raison (facultatif)" maxLength={500} value={reasons[item.id]||''}
          onChange={event=>setReasons({...reasons,[item.id]:event.target.value})}/>
        <button type="button" disabled={table.busy} onClick={()=>decide(item,true)}>Accepter</button>
        <button type="button" className="secondary" disabled={table.busy} onClick={()=>decide(item,false)}>Refuser</button></div>
        :<small>{{pending:'en attente',accepted:'accordée',refused:'refusée',used:'utilisée'}[item.status]}{item.decided_by==='ai'?' par le MJ IA':''}{item.reason?` : ${item.reason}`:''}</small>}
    </li>)}</ul>:<p className="muted small">Aucune demande.</p>}
  </section>;
}
