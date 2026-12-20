/** Carte du monde (CDC Carte du monde et voyages, lot 1, MO-1 à MO-4, MO-16) : mappemonde, région, lieu, fil d'Ariane.
 *  Lot 4 (MO-9, MO-12 à MO-15) : le MJ note un lieu entendu ou visité ; un lieu entendu reste flou, nommé, à un emplacement
 *  approximatif ; le joueur pose ses épingles, notes « lieu » de son carnet, privées tant qu'il ne les partage pas.
 *  Le serveur ne relaie aux joueurs et à la télé que les terres connues, l'image est voilée côté serveur hors d'elles (MO-2) ;
 *  le MJ voit tout. Tout le reste de la liste est lu une fois : passer d'une carte à l'autre ne fait aucun appel, et les
 *  images des cartes voisines sont préparées à l'avance (MO-16), sans écran de chargement : l'ancienne carte reste affichée
 *  jusqu'à ce que la nouvelle soit prête. */
import {useCallback,useEffect,useMemo,useRef,useState} from 'react';
import {api} from '../api';
import {op} from '../modes';
import type {Snapshot} from '../types';
import type {Table} from '../hooks/useTable';
import {TravelLayer,TravelPanel,useTravel,type Pt} from './Travel';

type Lang='en'|'fr';
type Place={name:string|null;x:number;y:number;state:string;approximate?:boolean;location_id?:string|null;known?:boolean};
type Area={id:string;name:string|null;state:string;map_id:string|null;c?:number[];x?:number;y?:number;approximate?:boolean;location_id?:string|null;known?:boolean};
export type AtlasMap={id:string;name:string;level:'world'|'region'|'place';world:boolean;width:number;height:number;sha256:string;revision:number;parent:{map_id:string;area_id:string}|null;places:Place[];areas:Area[]};
export type Atlas={items:AtlasMap[];world:string|null};

const TEXT={
  fr:{title:'Carte du monde',crumbs:"Fil d'Ariane",world:'Monde',back:'Retour au monde',known:'Lieux connus',none:'Aucun lieu connu pour l’instant.',open:(name:string)=>`Ouvrir la carte : ${name}`,unknown:'Lieu inconnu',heard:'Entendu dire',level:{world:'Monde',region:'Région',place:'Lieu'},
    places:'Ce que sait le groupe',states:{secret:'Inconnu',known:'Connu',heard:'Entendu',visited:'Visité'} as Record<string,string>,noteHeard:'Entendu',noteVisited:'Visité',forget:'Oublier',noteFailed:'Le codex n’a pas noté ce lieu. Réessayez.',gmOnly:'Ce lieu est réservé au MJ dans le codex : rendez-le visible des joueurs d’abord.',gone:'Ce lieu n’existe plus dans le codex.',humanGm:'Un MJ humain mène la partie : c’est lui qui note les lieux.',
    pin:'📍 Épingler',pinning:'Touchez la carte pour poser l’épingle',pinCancel:'Annuler',pinTitle:'Titre de l’épingle',pinNote:'Note',pinShare:'Partager avec le groupe',pinSave:'Poser l’épingle',pinFailed:'Épingle non enregistrée. Réessayez.',pinMine:'Mon épingle (privée)',pinGroup:'Épingle du groupe'},
  en:{title:'World map',crumbs:'Breadcrumb',world:'World',back:'Back to the world',known:'Known places',none:'No known place yet.',open:(name:string)=>`Open the map: ${name}`,unknown:'Unknown place',heard:'Heard of',level:{world:'World',region:'Region',place:'Place'},
    places:'What the party knows',states:{secret:'Unknown',known:'Known',heard:'Heard of',visited:'Visited'} as Record<string,string>,noteHeard:'Heard of',noteVisited:'Visited',forget:'Forget',noteFailed:'The codex did not record this place. Try again.',gmOnly:'This place is GM-only in the codex: make it visible to players first.',gone:'This place no longer exists in the codex.',humanGm:'A human GM runs the game: they note the places.',
    pin:'📍 Pin',pinning:'Tap the map to drop the pin',pinCancel:'Cancel',pinTitle:'Pin title',pinNote:'Note',pinShare:'Share with the group',pinSave:'Drop the pin',pinFailed:'Pin not saved. Try again.',pinMine:'My pin (private)',pinGroup:'Party pin'},
};

/** Un seul chargement par image, gardé le temps de la session : un clic sur une carte déjà préparée est immédiat. */
const images=new Map<string,Promise<string>>();
const imageKey=(base:string,map:AtlasMap,size:number,tv:boolean)=>`${base}|${map.id}|${size}|${tv}|${map.sha256}|${map.areas.map(a=>a.id+a.state).join(',')}`;
function prepare(base:string,map:AtlasMap,size:number,tv:boolean):Promise<string>{
  const key=imageKey(base,map,size,tv);
  let found=images.get(key);
  if(!found){
    const query=`?size=${size}${tv?'&view=tv':''}`;
    found=fetch(`${base}/world-map/${map.id.split('/')[1]}/image${query}`,{credentials:'same-origin'}).then(async response=>{
      if(!response.ok)throw new Error('image_'+response.status);
      return URL.createObjectURL(await response.blob());
    });
    found.catch(()=>images.delete(key));
    images.set(key,found);
    // Les images d'une carte qui n'est plus atteignable ne s'accumulent pas : on garde les 24 plus récentes.
    while(images.size>24){const oldest=images.keys().next().value as string;images.get(oldest)?.then(url=>URL.revokeObjectURL(url)).catch(()=>{});images.delete(oldest);}
  }
  return found;
}

/** Cartes que l'écran peut voir ; relues toutes les 20 s et dès qu'un lieu change, sans clignoter. */
export function useAtlas(base:string,lang:Lang,tv:boolean,enabled=true):Atlas|null|'error'{
  const [atlas,setAtlas]=useState<Atlas|null|'error'>(null);
  useEffect(()=>{
    if(!enabled)return;
    let alive=true;
    const load=()=>api(`${base}/world-map?lang=${lang}${tv?'&view=tv':''}`).then(value=>{if(alive)setAtlas(value);}).catch(()=>{if(alive)setAtlas(previous=>previous||'error');});
    load();
    const timer=setInterval(load,20000);
    window.addEventListener('world-map-changed',load);  // lieu entendu ou visité : relu tout de suite (lot 4)
    return()=>{alive=false;clearInterval(timer);window.removeEventListener('world-map-changed',load);};
  },[base,lang,tv,enabled]);
  return atlas;
}

const centroid=(c:number[])=>{const n=c.length/2;let x=0,y=0;for(let i=0;i<c.length;i+=2){x+=c[i];y+=c[i+1];}return [x/n,y/n];};
const pct=(value:number)=>`${Math.round(value*10000)/100}%`;
const size=(tv:boolean)=>tv||window.innerWidth>700?2048:1024;

/** Cartes vers lesquelles on peut aller depuis celle-ci : leurs images sont préparées à l'avance. */
const neighbours=(atlas:Atlas,map:AtlasMap)=>[...map.areas.map(a=>a.map_id),map.parent?.map_id].map(id=>atlas.items.find(m=>m.id===id)).filter((m):m is AtlasMap=>Boolean(m));
export const crumbsOf=(atlas:Atlas,map:AtlasMap)=>{
  const chain:AtlasMap[]=[map];
  while(chain[0].parent&&chain.length<3){const up=atlas.items.find(m=>m.id===chain[0].parent!.map_id);if(!up)break;chain.unshift(up);}
  return chain;
};

export type KnownPlace={name:string;key:string;where?:string};
/** Lieux sans carte à montrer : ceux des cartes connues, puis les lieux publics déjà sur le plateau. */
export function knownPlaces(atlas:Atlas|null|'error',snapshot:Pick<Snapshot,'elements'>,lang:Lang):KnownPlace[]{
  const seen=new Set<string>(),out:KnownPlace[]=[];
  const add=(name:string|null|undefined,key:string,where?:string)=>{if(name&&!seen.has(name)){seen.add(name);out.push({name,key,where});}};
  if(atlas&&atlas!=='error')for(const map of atlas.items)for(const place of map.places)if(place.state!=='secret')add(place.name,map.id+place.name,map.name);
  for(const element of snapshot.elements||[])if(element.kind==='place'&&element.visibility==='public')add(element.label[lang]||element.label.fr||element.label.en,element.id);
  return out;
}

export function KnownPlaces({places,lang}:{places:KnownPlace[];lang:Lang}){
  const t=TEXT[lang];
  return <section className="world-map known-places"><h2>{t.known}</h2>
    {places.length?<ul>{places.map(p=><li key={p.key}>◆ {p.name}{p.where&&<small className="muted"> · {p.where}</small>}</li>)}</ul>:<p className="muted">{t.none}</p>}</section>;
}

type Pin={id:string;title:string;content:string;visibility:string;mine:boolean;pin:{map:string;x:number;y:number}};
/** Épingles d'une carte vues par ce joueur : les siennes (privées ou partagées) et celles du groupe. */
function usePins(base:string,map:AtlasMap|null,enabled:boolean){
  const [pins,setPins]=useState<Pin[]>([]);
  const ref=map?'codex:'+map.id:'';
  const load=useCallback(()=>{
    if(!enabled||!ref){setPins([]);return;}
    const read=(scope:string)=>api(`${base}/notebook?scope=${scope}&kind=place&map=${encodeURIComponent(ref)}&limit=200`).then(value=>(value?.items||[]) as Pin[]).catch(()=>[] as Pin[]);
    Promise.all([read('mine'),read('group')]).then(([mine,group])=>{const seen=new Set<string>();setPins([...mine,...group].filter(p=>p.pin&&!seen.has(p.id)&&seen.add(p.id)));});
  },[base,ref,enabled]);
  useEffect(()=>{
    load();
    if(!enabled)return;
    // Une épingle partagée par un autre joueur apparaît sans recharger : relue avec la carte et toutes les 20 s.
    const timer=setInterval(load,20000);
    window.addEventListener('world-map-changed',load);
    return()=>{clearInterval(timer);window.removeEventListener('world-map-changed',load);};
  },[load,enabled]);
  return {pins,load};
}

/** MJ (MO-12) : chaque lieu de la carte, son état pour le groupe et les gestes « entendu », « visité », « oublier ». */
function PlaceKnowledge({base,csrf,map,lang}:{base:string;csrf:string;map:AtlasMap;lang:Lang}){
  const t=TEXT[lang],[message,setMessage]=useState('');
  // Lieux placés et zones qui représentent un lieu (une région visitée ouvre sa carte), une ligne par lieu.
  const seen=new Set<string>(),places:{location_id:string;name:string|null;state:string;known?:boolean}[]=[];
  for(const p of [...map.places,...map.areas])if(p.location_id&&!seen.has(p.location_id)){seen.add(p.location_id);places.push({location_id:p.location_id,name:p.name,state:p.state,known:p.known});}
  if(!places.length)return null;
  const note=(place:{location_id:string},state:'heard'|'visited'|'none')=>api(`${base}/world-map/places/${place.location_id.split('/')[1]}`,{method:'PUT',body:JSON.stringify({state})},csrf)
    .then(()=>{setMessage('');window.dispatchEvent(new Event('world-map-changed'));})
    .catch(error=>{const status=(error as {status?:number}).status;setMessage(status===422?t.gmOnly:status===404?t.gone:status===409?t.humanGm:t.noteFailed);});
  return <details className="place-knowledge"><summary>{t.places}</summary>
    <ul className="list">{places.map(p=><li key={p.location_id} data-place={p.location_id}><span>{p.name||p.location_id} <small className={'muted state-'+p.state}>· {t.states[p.state]||p.state}</small></span>
      {!p.known&&<span className="row">
        <button className="quiet small" aria-pressed={p.state==='heard'} onClick={()=>note(p,'heard')}>{t.noteHeard}</button>
        <button className="quiet small" aria-pressed={p.state==='visited'} onClick={()=>note(p,'visited')}>{t.noteVisited}</button>
        {(p.state==='heard'||p.state==='visited')&&<button className="quiet small" onClick={()=>note(p,'none')}>{t.forget}</button>}</span>}</li>)}</ul>
    {message&&<p className="error small" role="alert">{message}</p>}</details>;
}

type Draft={x:number;y:number;title:string;content:string;share:boolean;operation:string};
type Props={base:string;lang:Lang;tv?:boolean;gm?:boolean;shared:string|null;snapshot:Pick<Snapshot,'elements'>;onNavigate?:(map:AtlasMap,crumbs:AtlasMap[])=>void;
  /** Jeton CSRF : MJ, pour noter les lieux ; joueur, pour poser ses épingles. Absent : carte en lecture seule. */
  csrf?:string;table?:Table};
export function WorldMap({base,lang,tv=false,gm=false,shared,snapshot,onNavigate,csrf,table}:Props){
  const t=TEXT[lang],atlas=useAtlas(base,lang,tv);
  // Voyage (lot 2) : épingle et trajet pour tous ; tracer, placer et décider depuis un téléphone ou l'écran du MJ.
  const travel=useTravel(table,tv);
  const [mode,setMode]=useState<null|'route'|'place'>(null);
  const [route,setRoute]=useState<Pt[]>([]);
  // Le téléphone du joueur navigue seul ; le MJ pilote l'écran partagé (la télé le suit, elle n'a pas de clic).
  const [local,setLocal]=useState<string|null>(null);
  useEffect(()=>{setLocal(null);},[shared]);
  const real=atlas&&atlas!=='error'?atlas:null;
  const wanted=useMemo(()=>{
    if(!real)return null;
    const id=(gm||tv?null:local)||(shared&&shared!=='world'?shared:null)||real.world;
    return real.items.find(m=>m.id===id)||real.items.find(m=>m.id===real.world)||null;
  },[real,local,shared,gm,tv]);
  // La carte affichée est celle dont l'image est prête : jamais d'écran de chargement entre deux cartes (MO-16).
  const [shown,setShown]=useState<{map:AtlasMap;url:string}|null>(null);
  const [failed,setFailed]=useState(false);
  const px=size(tv);
  useEffect(()=>{
    if(!real||!wanted)return;
    let alive=true;
    prepare(base,wanted,px,tv).then(url=>{if(alive){setFailed(false);setShown({map:wanted,url});}}).catch(()=>{if(alive){setFailed(true);setShown(previous=>previous?.map.id===wanted.id?previous:{map:wanted,url:''});}});
    for(const next of neighbours(real,wanted))prepare(base,next,px,tv).catch(()=>{});
    return()=>{alive=false;};
  },[real,wanted,base,px,tv]);
  const go=useCallback((id:string)=>{
    const map=real?.items.find(m=>m.id===id);
    if(!map)return;
    if(gm||tv){onNavigate?.(map,crumbsOf(real!,map));}else setLocal(id);
  },[real,gm,tv,onNavigate]);
  const player=Boolean(csrf&&!gm&&!tv);
  const current=(shown&&real?.items.find(m=>m.id===shown.map.id))||wanted;
  const {pins,load:reloadPins}=usePins(base,current,player);
  const [pinning,setPinning]=useState(false),[draft,setDraft]=useState<Draft|null>(null),[pinError,setPinError]=useState('');
  const stage=useRef<HTMLDivElement>(null);
  const drop=(event:React.MouseEvent)=>{
    if(!pinning||!stage.current)return;
    const box=stage.current.getBoundingClientRect();
    const at=(v:number)=>Math.min(1,Math.max(0,Math.round(v*10000)/10000));
    setDraft({x:at((event.clientX-box.left)/box.width),y:at((event.clientY-box.top)/box.height),title:'',content:'',share:false,operation:op()});setPinning(false);
  };
  const save=()=>{
    if(!draft||!current||!draft.title.trim())return;
    api(base+'/notebook',{method:'POST',body:JSON.stringify({operation_id:draft.operation,kind:'place',title:draft.title.trim(),content:draft.content,
      visibility:draft.share?'group':'private',pin:{map:'codex:'+current.id,x:draft.x,y:draft.y}})},csrf)
      .then(()=>{setDraft(null);setPinError('');reloadPins();}).catch(()=>setPinError(t.pinFailed));
  };
  if(atlas===null)return <section className="world-map" aria-busy="true"><h2>{t.title}</h2></section>;
  if(!real||!wanted||!real.items.length)return <KnownPlaces places={knownPlaces(atlas,snapshot,lang)} lang={lang}/>;
  const map=current||wanted;
  // Les zones et lieux relus (terre révélée) s'affichent sur l'image déjà prête, sans attendre une nouvelle image.
  const crumbs=crumbsOf(real,map);
  const pick=(event:React.MouseEvent<HTMLDivElement>)=>{
    const box=event.currentTarget.getBoundingClientRect();
    let point:Pt=[Math.min(1,Math.max(0,(event.clientX-box.left)/box.width)),Math.min(1,Math.max(0,(event.clientY-box.top)/box.height))];
    // Un clic près d'un lieu de la carte vise ce lieu (2 % de la largeur).
    const near=map.places.find(p=>Math.hypot(p.x-point[0],(p.y-point[1])*map.height/map.width)<0.02);
    if(near)point=[near.x,near.y];
    point=[Math.round(point[0]*1e4)/1e4,Math.round(point[1]*1e4)/1e4];
    if(mode==='place'){setMode(null);void api(`${base}/travel`,{method:'POST',body:JSON.stringify({operation_id:op(),action:'place',map_id:map.id,x:point[0],y:point[1]})},table?.me?.csrf_token).catch(()=>{});}
    else setRoute([...route,point].slice(-30));
  };
  const start=travel?.position&&travel.map_id===map.id?[travel.position]:[];
  return <section className={'world-map level-'+map.level} data-map={map.id} aria-label={t.title}>
    <nav className="breadcrumb" aria-label={t.crumbs}><ol>{crumbs.map((c,i)=>{
      const last=i===crumbs.length-1;
      return <li key={c.id} aria-current={last?'location':undefined}>{last||tv?c.name:<button className="quiet" onClick={()=>go(c.id)}>{c.name}</button>}</li>;})}</ol>
      {crumbs.length>1&&!tv&&<button className="quiet world-back" onClick={()=>go(real.world||crumbs[0].id)}>{t.back}</button>}</nav>
    {player&&<div className="pin-tools">{pinning?<><span className="muted small" role="status">{t.pinning}</span><button className="quiet small" onClick={()=>setPinning(false)}>{t.pinCancel}</button></>
      :<button className="secondary small" onClick={()=>{setDraft(null);setPinning(true);}}>{t.pin}</button>}</div>}
    <div ref={stage} className={'world-stage'+(pinning?' pinning':'')} onClick={drop} style={{aspectRatio:`${map.width}/${map.height}`,'--ratio':map.width/map.height} as React.CSSProperties}>
      {shown?.url?<img src={shown.url} alt={map.name} decoding="async" draggable={false}/>:<div className="world-fallback" role="img" aria-label={map.name}/>}
      <svg viewBox="0 0 1 1" preserveAspectRatio="none" aria-hidden={false}>
        {map.areas.filter(a=>a.c&&a.state!=='heard').map(a=>{
          const open=Boolean(a.map_id&&real.items.some(m=>m.id===a.map_id));
          const points=a.c!.map((v,i)=>i%2?'':`${v},${a.c![i+1]}`).filter(Boolean).join(' ');
          return <polygon key={a.id} points={points} className={'area state-'+a.state+(open?' open':'')+(gm&&a.state==='secret'?' gm-only':'')}
            role={open?'button':undefined} tabIndex={open?0:undefined} aria-label={open?t.open(a.name||''):(a.name||undefined)}
            onClick={open&&!pinning?()=>go(a.map_id!):undefined} onKeyDown={open&&!pinning?e=>{if(e.key==='Enter'||e.key===' '){e.preventDefault();go(a.map_id!);}}:undefined}/>;})}
      </svg>
      {map.areas.map(a=>{
        const at=a.c&&a.state!=='heard'?centroid(a.c):a.x!=null&&a.y!=null?[a.x,a.y]:null;
        return at&&(a.name||gm)?<span key={'l'+a.id} className={'area-label state-'+a.state} style={{left:pct(at[0]),top:pct(at[1])}}>{a.state==='heard'?'◌ ':''}{a.name||t.unknown}</span>:null;})}
      {map.places.map((p,i)=><span key={'p'+i} className={'world-place state-'+p.state+(p.approximate?' approximate':'')} style={{left:pct(p.x),top:pct(p.y)}}
        title={p.state==='heard'?t.heard:undefined}><i aria-hidden="true">{p.approximate?'◌':'◆'}</i>{p.name&&<b>{p.state==='heard'?'? ':''}{p.name}</b>}</span>)}
      {pins.map(p=><span key={p.id} className={'world-pin'+(p.mine&&p.visibility!=='group'?' pin-private':' pin-group')} style={{left:pct(p.pin.x),top:pct(p.pin.y)}}
        title={(p.mine&&p.visibility!=='group'?t.pinMine:t.pinGroup)+(p.content?' — '+p.content:'')}><i aria-hidden="true">📍</i><b>{p.title}</b></span>)}
      {draft&&<span className="world-pin draft" style={{left:pct(draft.x),top:pct(draft.y)}}><i aria-hidden="true">📍</i></span>}
      <TravelLayer travel={travel} mapId={map.id} lang={lang} draft={mode==='route'?[...start,...route]:undefined}/>
      {mode&&<div className="travel-capture" role="presentation" onClick={pick}/>}
    </div>
    {table&&!tv&&<TravelPanel table={table} travel={travel} mapId={map.id} gm={gm} lang={lang} mode={mode} setMode={setMode} draft={route} setDraft={setRoute}/>}
    {draft&&<form className="pin-form" onSubmit={e=>{e.preventDefault();save();}}>
      <input value={draft.title} maxLength={200} placeholder={t.pinTitle} aria-label={t.pinTitle} autoFocus onChange={e=>setDraft({...draft,title:e.target.value})}/>
      <textarea value={draft.content} maxLength={2000} placeholder={t.pinNote} aria-label={t.pinNote} rows={2} onChange={e=>setDraft({...draft,content:e.target.value})}/>
      <label className="small"><input type="checkbox" checked={draft.share} onChange={e=>setDraft({...draft,share:e.target.checked})}/> {t.pinShare}</label>
      <span className="row"><button type="submit" disabled={!draft.title.trim()}>{t.pinSave}</button><button type="button" className="quiet" onClick={()=>setDraft(null)}>{t.pinCancel}</button></span>
      {pinError&&<p className="error small" role="alert">{pinError}</p>}</form>}
    {gm&&!tv&&csrf&&<PlaceKnowledge base={base} csrf={csrf} map={map} lang={lang}/>}
    {failed&&!shown?.url&&<p className="muted small" role="status">{t.unknown}</p>}
  </section>;
}
