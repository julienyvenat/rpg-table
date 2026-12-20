/** Voyages sur la carte du monde (CDC Carte du monde et voyages, lot 2, MO-6 à MO-8) : épingle dorée du groupe, trajet
 *  passé en pointillés, itinéraire tracé par un joueur ou le MJ, validé par le MJ seul, durée estimée par les règles et
 *  « jour suivant » qui avance l'horloge. Le serveur ne relaie pas aux joueurs l'itinéraire du MJ avant sa validation.
 *  Lot 3 (MO-10, MO-11) : le MJ arrête le voyage pour une rencontre (tirée dans ses tables ou prévue par le scénario) à
 *  un moment de la journée, puis le reprend ; ce qui a été tiré ou prévu n'arrive qu'au MJ. */
import {useEffect,useMemo,useState} from 'react';
import {api} from '../api';
import {op} from '../modes';
import type {Table} from '../hooks/useTable';

type Lang='en'|'fr';
export type Pt=[number,number];
type Estimate={days:number;seconds:number;elapsed_seconds:number;pace?:string;requested_pace?:string;max_pace?:string;miles_per_day?:number};
type Encounter={source:'table'|'scenario'|'gm';label?:string;ref?:string;day:number;at:number};
export type Route={id:string;status:'proposed'|'validated'|'halted'|'arrived';by:'player'|'gm'|'ai';map_id:string;points:Pt[];pace:string;terrain:string|null;road:boolean;mounted:boolean;distance_miles:number;estimate:Estimate|null;referral:string|null;days:number|null;day:number;reason?:string|null;halt_reason?:string|null;encounter?:Encounter;planned?:{day:number;at:number;label:string}[]};
export type TravelView={map_id:string|null;position:Pt|null;trail:Pt[];scales:Record<string,number>;route:Route|null;decision?:{route_id:string;status:'refused'|'stopped';reason:string|null}|null;revision:number};

const PACES=['slow','normal','fast'] as const;
const MOMENTS=[0.25,0.5,0.75] as const;
const TERRAINS=['arctic','coastal','desert','forest','grassland','hill','mountain','swamp','underdark','urban','waterborne'] as const;
export const TRAVEL_TEXT={
  fr:{trace:'Tracer un itinéraire',place:'Placer le groupe',cancel:'Annuler',propose:'Proposer',proposeGm:'Proposer l’itinéraire',hint:'Cliquez les étapes sur la carte, jusqu’à l’arrivée.',placeHint:'Cliquez où se trouve le groupe.',
    pace:'Rythme',paces:{slow:'Lent',normal:'Normal',fast:'Rapide'} as Record<string,string>,terrain:'Terrain',anyTerrain:'Sans précision',
    terrains:{arctic:'Arctique',coastal:'Littoral',desert:'Désert',forest:'Forêt',grassland:'Plaine',hill:'Collines',mountain:'Montagnes',swamp:'Marais',underdark:'Outreterre',urban:'Urbain',waterborne:'Voie d’eau'} as Record<string,string>,
    road:'Bonne route',mounted:'À cheval ou sur des montures',distance:'Distance (miles)',scale:'Échelle : largeur de la carte (miles)',saveScale:'Enregistrer',
    validate:'Valider',refuse:'Refuser',next:'Jour suivant',stop:'Arrêter le voyage',days:'Durée décidée (jours)',
    proposed:(who:string)=>`Itinéraire proposé par ${who}`,who:{player:'un joueur',gm:'le MJ',ai:'le MJ IA'} as Record<string,string>,waiting:'En attente de la décision du MJ.',
    summary:(miles:number,days:number|null)=>`${miles.toLocaleString('fr')} miles${days?` · ${days} jour${days>1?'s':''}`:''}`,
    onRoad:(day:number,days:number)=>`En route : jour ${day} sur ${days}`,arrived:'Le groupe est arrivé.',capped:(pace:string)=>`Rythme ramené à « ${pace} » par le terrain.`,
    referral:'Les règles ne donnent pas la durée (bateau, moteur indisponible) : le MJ la décide.',error:'Action refusée',
    party:'Le groupe',withdraw:'Retirer ma proposition',refused:'Itinéraire refusé par le MJ.',stopped:'Le voyage s’arrête ici.',
    halt:'Rencontre en route',halted:(day:number)=>`Voyage arrêté : rencontre au jour ${day}`,resume:'Reprendre le voyage',moment:'Moment',
    moments:{0.25:'Matin',0.5:'Midi',0.75:'Soir'} as Record<string,string>,said:'Phrase aux joueurs (facultative)',note:'Rencontre (MJ seul)',
    plan:'Prévoir une rencontre',planDay:'Jour',planned:'Rencontres prévues (MJ seul)',gmOnly:'MJ seul',
    errors:{moment_passed:'Ce moment de la journée est déjà passé.',day_after_arrival:'Le voyage est fini avant ce jour.',too_many_encounters:'Trop de rencontres prévues.',not_found:'Seul son auteur peut retirer cette proposition.',route_pending:'Un itinéraire attend déjà la décision du MJ.',map_hidden_from_players:'Les joueurs ne voient pas cette carte.',distance_required:'Indiquez la distance : cette carte n’a pas d’échelle.',route_too_short:'Ajoutez au moins une étape.',travel_in_progress:'Un voyage est déjà en cours.',unknown_place:'Lieu inconnu.',days_required:'Indiquez la durée en jours.',ai_gm_decides:'Le MJ IA tranche cet itinéraire.'} as Record<string,string>},
  en:{trace:'Trace a route',place:'Place the party',cancel:'Cancel',propose:'Propose',proposeGm:'Propose the route',hint:'Click each stop on the map, up to the destination.',placeHint:'Click where the party is.',
    pace:'Pace',paces:{slow:'Slow',normal:'Normal',fast:'Fast'} as Record<string,string>,terrain:'Terrain',anyTerrain:'Unspecified',
    terrains:{arctic:'Arctic',coastal:'Coastal',desert:'Desert',forest:'Forest',grassland:'Grassland',hill:'Hill',mountain:'Mountain',swamp:'Swamp',underdark:'Underdark',urban:'Urban',waterborne:'Waterborne'} as Record<string,string>,
    road:'Good road',mounted:'Mounted',distance:'Distance (miles)',scale:'Scale: map width (miles)',saveScale:'Save',
    validate:'Validate',refuse:'Refuse',next:'Next day',stop:'Stop the journey',days:'Duration decided (days)',
    proposed:(who:string)=>`Route proposed by ${who}`,who:{player:'a player',gm:'the GM',ai:'the AI GM'} as Record<string,string>,waiting:'Waiting for the GM’s decision.',
    summary:(miles:number,days:number|null)=>`${miles.toLocaleString('en')} miles${days?` · ${days} day${days>1?'s':''}`:''}`,
    onRoad:(day:number,days:number)=>`On the road: day ${day} of ${days}`,arrived:'The party has arrived.',capped:(pace:string)=>`Pace lowered to “${pace}” by the terrain.`,
    referral:'The rules do not give the duration (boat, engine unavailable): the GM decides it.',error:'Action refused',
    party:'The party',withdraw:'Withdraw my proposal',refused:'Route refused by the GM.',stopped:'The journey stops here.',
    halt:'Encounter on the road',halted:(day:number)=>`Journey stopped: encounter on day ${day}`,resume:'Resume the journey',moment:'Time',
    moments:{0.25:'Morning',0.5:'Midday',0.75:'Evening'} as Record<string,string>,said:'Line for the players (optional)',note:'Encounter (GM only)',
    plan:'Plan an encounter',planDay:'Day',planned:'Planned encounters (GM only)',gmOnly:'GM only',
    errors:{moment_passed:'That time of day has already passed.',day_after_arrival:'The journey ends before that day.',too_many_encounters:'Too many planned encounters.',not_found:'Only its author can withdraw this proposal.',route_pending:'A route is already waiting for the GM’s decision.',map_hidden_from_players:'The players do not see this map.',distance_required:'Give the distance: this map has no scale.',route_too_short:'Add at least one stop.',travel_in_progress:'A journey is already under way.',unknown_place:'Unknown place.',days_required:'Give the duration in days.',ai_gm_decides:'The AI GM decides this route.'} as Record<string,string>},
};

/** Voyage de la campagne : lu au chargement, puis suivi par les événements `travel.updated` (révision la plus récente). */
export function useTravel(table:Table|undefined,tv:boolean):TravelView|null{
  const [loaded,setLoaded]=useState<TravelView|null>(null);
  const base=table?.base;
  useEffect(()=>{
    if(!base)return;
    let alive=true;
    api(`${base}/travel`).then((value:TravelView)=>{if(alive)setLoaded(value);}).catch(()=>{});
    return()=>{alive=false;};
  },[base,tv]);
  const events=table?.game.events;
  return useMemo(()=>{
    let best=loaded;
    for(const event of events||[])if(event.type==='travel.updated'&&event.payload&&(!best||event.payload.revision>=best.revision))best=event.payload;
    return best;
  },[loaded,events]);
}

const line=(points:Pt[])=>points.map(p=>`${p[0]},${p[1]}`).join(' ');
const pct=(value:number)=>`${Math.round(value*10000)/100}%`;

/** Ce que tout le monde voit sur la carte : trajet passé en pointillés, itinéraire, épingle dorée. */
export function TravelLayer({travel,mapId,draft,lang='fr'}:{travel:TravelView|null;mapId:string;draft?:Pt[];lang?:Lang}){
  const here=travel&&travel.map_id===mapId;
  const route=travel?.route&&travel.route.map_id===mapId&&travel.route.status!=='arrived'?travel.route:null;
  return <>
    <svg className="travel-layer" viewBox="0 0 1 1" preserveAspectRatio="none" aria-hidden="true">
      {route&&<polyline className={'travel-route status-'+route.status} points={line(route.points)} vectorEffect="non-scaling-stroke"/>}
      {here&&travel!.trail.length>1&&<polyline className="travel-trail" points={line(travel!.trail)} vectorEffect="non-scaling-stroke"/>}
      {draft&&draft.length>0&&<polyline className="travel-draft" points={line(draft)} vectorEffect="non-scaling-stroke"/>}
    </svg>
    {here&&travel!.position&&<span className="party-pin world-party-pin" role="img" aria-label={TRAVEL_TEXT[lang].party} style={{left:pct(travel!.position[0]),top:pct(travel!.position[1])}}>
      <svg viewBox="0 0 24 32" aria-hidden="true"><path d="M12 1C5.9 1 1 5.9 1 12c0 8.3 11 19 11 19s11-10.7 11-19C23 5.9 18.1 1 12 1z"/><circle cx="12" cy="12" r="4.5"/></svg></span>}
  </>;
}

type Panel={table:Table;travel:TravelView|null;mapId:string;gm:boolean;lang:Lang;mode:null|'route'|'place';setMode:(mode:null|'route'|'place')=>void;draft:Pt[];setDraft:(points:Pt[])=>void};
/** Commandes du voyage : tracer (joueur et MJ), placer, échelle, valider, refuser, jour suivant, arrêter (MJ). */
export function TravelPanel({table,travel,mapId,gm,lang,mode,setMode,draft,setDraft}:Panel){
  const t=TRAVEL_TEXT[lang];
  const [pace,setPace]=useState('normal'),[terrain,setTerrain]=useState(''),[road,setRoad]=useState(false),[mounted,setMounted]=useState(false);
  const [miles,setMiles]=useState(''),[days,setDays]=useState(''),[scale,setScale]=useState(''),[problem,setProblem]=useState('');
  const [moment,setMoment]=useState('0.5'),[said,setSaid]=useState(''),[note,setNote]=useState(''),[planDay,setPlanDay]=useState('');
  const scaled=Boolean(travel?.scales?.[mapId]);
  useEffect(()=>{setScale(travel?.scales?.[mapId]?String(travel.scales[mapId]):'');},[travel?.scales,mapId]);
  const send=async(body:Record<string,unknown>)=>{
    setProblem('');
    try{return await api(`${table.base}/travel`,{method:'POST',body:JSON.stringify({operation_id:op(),...body})},table.me?.csrf_token);}
    catch(err){const code=(err as Error).message;setProblem(t.errors[code]||t.error);return null;}
  };
  const route=travel?.route||null;
  const busy=route?.status==='validated';
  const propose=async()=>{
    const done=await send({action:'propose',map_id:mapId,waypoints:draft.map(([x,y])=>({x,y})),pace,road,mounted,lang,
      ...(terrain?{terrain}:{}),...(miles?{distance_miles:Number(miles)}:{})});
    if(done){setMode(null);setDraft([]);}
  };
  return <section className="travel-panel" aria-label={t.trace}>
    {route&&<RouteStatus route={route} lang={lang}/>}
    {!route&&travel?.decision&&<p className="travel-status" role="status"><b>{travel.decision.status==='refused'?t.refused:t.stopped}</b>{travel.decision.reason?` ${travel.decision.reason}`:''}</p>}
    {gm&&route?.status==='proposed'&&<div className="controls">
      {!route.estimate&&<label>{t.days} <input type="number" min={1} max={365} value={days} onChange={e=>setDays(e.target.value)}/></label>}
      <button onClick={()=>send({action:'validate',route_id:route.id,...(days?{days:Number(days)}:{})})}>{t.validate}</button>
      <button className="secondary" onClick={()=>send({action:'refuse',route_id:route.id})}>{t.refuse}</button></div>}
    {!gm&&route?.status==='proposed'&&route.by==='player'&&<div className="controls">
      <button className="quiet" onClick={()=>send({action:'withdraw',route_id:route.id})}>{t.withdraw}</button></div>}
    {gm&&busy&&<div className="controls">
      <button onClick={()=>send({action:'advance',route_id:route!.id,lang})}>{t.next}</button>
      <button className="secondary" onClick={()=>send({action:'stop',route_id:route!.id})}>{t.stop}</button></div>}
    {gm&&(busy||route?.status==='proposed')&&<form className="travel-form travel-encounter" onSubmit={async e=>{
      e.preventDefault();
      const common={route_id:route!.id,at:Number(moment),...(note?{label:note}:{})};
      const done=planDay?await send({action:'plan',day:Number(planDay),...common,label:note||t.halt})
        :await send({action:'halt',...common,lang,...(said?{reason:said}:{})});
      if(done){setSaid('');setNote('');setPlanDay('');}
    }}>
      <label>{t.moment} <select value={moment} onChange={e=>setMoment(e.target.value)}>{MOMENTS.map(m=><option key={m} value={m}>{t.moments[m]}</option>)}</select></label>
      <label>{t.planDay} <input type="number" min={1} max={route!.days||365} placeholder={busy?String(route!.day+1):''} value={planDay} onChange={e=>setPlanDay(e.target.value)}/></label>
      <label>{t.note} <input value={note} maxLength={300} onChange={e=>setNote(e.target.value)}/></label>
      {!planDay&&<label>{t.said} <input value={said} maxLength={500} onChange={e=>setSaid(e.target.value)}/></label>}
      <div className="controls"><button type="submit" disabled={!busy&&!planDay}>{planDay?t.plan:t.halt}</button></div></form>}
    {gm&&route?.status==='halted'&&<div className="controls">
      <button onClick={()=>send({action:'resume',route_id:route.id})}>{t.resume}</button>
      <button className="secondary" onClick={()=>send({action:'stop',route_id:route.id})}>{t.stop}</button></div>}
    {gm&&route?.planned?.length?<ul className="small muted travel-planned" aria-label={t.planned}>{route.planned.map((p,i)=>
      <li key={i}>{t.planDay} {p.day} · {t.moments[p.at]||p.at} · {p.label}</li>)}</ul>:null}
    {mode==='route'?<div className="travel-form">
      <p className="small muted">{t.hint}</p>
      <label>{t.pace} <select value={pace} onChange={e=>setPace(e.target.value)}>{PACES.map(p=><option key={p} value={p}>{t.paces[p]}</option>)}</select></label>
      <label>{t.terrain} <select value={terrain} onChange={e=>setTerrain(e.target.value)}><option value="">{t.anyTerrain}</option>{TERRAINS.map(v=><option key={v} value={v}>{t.terrains[v]}</option>)}</select></label>
      <label><input type="checkbox" checked={road} onChange={e=>setRoad(e.target.checked)}/> {t.road}</label>
      <label><input type="checkbox" checked={mounted} onChange={e=>setMounted(e.target.checked)}/> {t.mounted}</label>
      {(!scaled||gm)&&<label>{t.distance} <input type="number" min={0.1} step="any" value={miles} onChange={e=>setMiles(e.target.value)}/></label>}
      <div className="controls"><button disabled={!draft.length} onClick={propose}>{gm?t.proposeGm:t.propose}</button>
        <button className="quiet" onClick={()=>{setMode(null);setDraft([]);}}>{t.cancel}</button></div></div>
    :mode==='place'?<div className="controls"><p className="small muted">{t.placeHint}</p><button className="quiet" onClick={()=>setMode(null)}>{t.cancel}</button></div>
    :<div className="controls">
      {!busy&&<button className="secondary" onClick={()=>{setDraft([]);setMode('route');}}>{t.trace}</button>}
      {gm&&!busy&&<button className="quiet" onClick={()=>setMode('place')}>{t.place}</button>}</div>}
    {gm&&<form className="travel-scale" onSubmit={e=>{e.preventDefault();send({action:'scale',map_id:mapId,miles_across:scale?Number(scale):null});}}>
      <label>{t.scale} <input type="number" min={0.1} step="any" value={scale} onChange={e=>setScale(e.target.value)}/></label>
      <button className="quiet" type="submit">{t.saveScale}</button></form>}
    {problem&&<p className="small error" role="alert">{problem}</p>}
  </section>;
}

export function RouteStatus({route,lang}:{route:Route;lang:Lang}){
  const t=TRAVEL_TEXT[lang];
  const pace=route.estimate?.pace&&route.estimate.requested_pace?t.capped(t.paces[route.estimate.pace]||route.estimate.pace):null;
  return <div className={'travel-status status-'+route.status} role="status">
    {route.status==='proposed'&&<p><b>{t.proposed(t.who[route.by])}</b> · {t.summary(route.distance_miles,route.days)}<br/><span className="small muted">{t.waiting}</span></p>}
    {route.status==='validated'&&<p><b>{t.onRoad(route.day,route.days||0)}</b> · {t.summary(route.distance_miles,route.days)}</p>}
    {route.status==='halted'&&<p><b>{t.halted(route.day+1)}</b>{route.halt_reason?` ${route.halt_reason}`:''}
      {route.encounter?.label&&<><br/><span className="small muted">{t.gmOnly} : {route.encounter.label}</span></>}</p>}
    {route.status==='arrived'&&<p><b>{t.arrived}</b></p>}
    {pace&&<p className="small muted">{pace}</p>}
    {route.status==='proposed'&&!route.estimate&&<p className="small muted">{t.referral}</p>}
  </div>;
}
