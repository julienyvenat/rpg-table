/** Pupitre d'ambiance, lot 1 : ce que joue un écran. L'ambiance vient du serveur (`snapshot.ambiance`) ; l'écran
 * choisit la même musique que les autres (règle déterministe ci-dessous), fait les fondus et le ducking (mixer.ts).
 * Musique jouée, par priorité : piste choisie au pupitre ; ambiance publiée en exploration ou musique préparée de la
 * scène (PA-2), sauf choix manuel du MJ ; sinon la première musique de la bibliothèque libre pour l'ambiance, dans le
 * style de l'univers (lot 4, PA-4). Quand Music Assistant joue dans la pièce de l'hôte, la TV se tait (lot 4, PA-12). */
import {useEffect,useMemo,useRef,useState} from 'react';
import {api} from '../api';
import {mixer} from '../audio/mixer';
import type {Levels} from '../audio/mixer';
import {useSceneStage} from '../components/PreparedScenes';
import type {Event} from '../types';
import {tokenForTarget,useFreshEvents} from '../fx';
import type {Table} from './useTable';

export type AmbianceState={ambiance:string;track:string|null;manual:boolean;music:'playing'|'stopped';locked:boolean;tv:Levels;scene_id:string|null;style:string|null;source:'library'|'music_assistant';player:string|null};
export type LibraryTrack={id:string;kind:'music'|'sfx';ambiances:string[];style:string;title:string;author?:string;duration_seconds?:number;license?:string;attribution?:{fr?:string;en?:string};cues?:string[]};
/** Morceau de la bibliothèque musicale de l'univers (musique générée, lot 2) : gardé ou « à écouter », jamais rejeté. */
export type UniverseTrack={id:string;title:string;status:'kept'|'to_review';duration_seconds?:number|null;song?:{lang?:string;lyrics?:string}};
export type Library={ambiances:{id:string;label:{fr?:string;en?:string}}[];styles:{id:string;label:{fr?:string;en?:string}}[];default_style?:string|null;items:LibraryTrack[]};

export const DEFAULT_AMBIANCE:AmbianceState={ambiance:'narration',track:null,manual:false,music:'playing',locked:false,tv:{music:70,sfx:80,voice:100},scene_id:null,style:null,source:'library',player:null};
export const AMBIANCE_LABELS:Record<string,string>={narration:'Narration',exploration:'Exploration',combat:'Combat',calme:'Calme',tension:'Tension',mystere:'Mystère',victoire:'Victoire',repos:'Repos',taverne:'Taverne animée'};

export function ambianceOf(snapshot:{[key:string]:any}|null|undefined):AmbianceState{
  return {...DEFAULT_AMBIANCE,...(snapshot?.ambiance||{}),tv:{...DEFAULT_AMBIANCE.tv,...(snapshot?.ambiance?.tv||{})}};
}

/** Première musique de la bibliothèque pour une ambiance, dans le style de l'univers, sinon le style par défaut, sinon
 * n'importe lequel : tous les écrans font le même choix (même règle que `pick_music` de la table). */
export function pickMusic(library:Library|null,ambiance:string,style?:string|null){
  const music=library?.items.filter(t=>t.kind==='music'&&t.ambiances.includes(ambiance))||[];
  for(const wanted of [style,library?.default_style])if(wanted){const found=music.find(t=>t.style===wanted);if(found)return found;}
  return music[0]||null;
}

/** §5.3 : famille de bruitage d'un coup résolu, d'après le plan de son effet (`fx.played`) ; la plus parlante gagne,
 * un seul bruitage par coup. Repli quand la bibliothèque n'a pas la famille : l'explosion prend le sort, le critique le coup. */
const COUP_ORDER:[string,string[]][]=[['critical',['critical']],['miss',['miss']],['hit',['impact','death']],['heal',['healing']],
  ['burst',['zone_burst']],['spell',['projectile','ray','aura','condition']]];
const COUP_FALLBACK:Record<string,string>={burst:'spell',critical:'hit'};
const AGENT_COUPS:Record<string,string>={damage:'hit',heal:'heal',condition_add:'spell',condition_remove:'heal'};
export function coupOf(cues:unknown):string|null{
  const families=new Set(Array.isArray(cues)?cues.map((c:any)=>c?.family):[]);
  return COUP_ORDER.find(([,from])=>from.some(f=>families.has(f)))?.[0]||null;
}

/** Bruitage d'un coup : celui de sa famille dans le style de l'univers, sinon le style par défaut, sinon le premier. */
export function pickCoup(library:Library|null,coup:string|null,style?:string|null):LibraryTrack|null{
  for(let cue=coup;cue;cue=COUP_FALLBACK[cue]){
    const sfx=library?.items.filter(t=>t.kind==='sfx'&&t.cues?.includes(cue!))||[];
    for(const wanted of [style,library?.default_style])if(wanted){const found=sfx.find(t=>t.style===wanted);if(found)return found;}
    if(sfx[0])return sfx[0];
  }
  return null;
}

/** Source musicale de la partie et son état (lot 4) : relue à l'ouverture, puis suivie par `ambiance.source`. */
export function useMusicSource(table:Table,view:'default'|'tv'){
  const [value,setValue]=useState<{source:string;status:string}>({source:'library',status:'ok'});
  const suffix=view==='tv'?'?view=tv':'';
  const last=[...table.game.events].reverse().find(e=>e.type==='ambiance.source');
  const latest=useRef(last);latest.current=last;
  // Relu à chaque (re)connexion : `ambiance.source` est éphémère, une panne survenue pendant la coupure serait perdue.
  // Un événement arrivé pendant la lecture l'emporte sur la réponse.
  useEffect(()=>{
    if(!table.ready||!table.game.connected)return;
    let active=true;const before=latest.current;
    api(`${table.base}/ambiance/source${suffix}`).then(next=>{if(active&&next?.source&&latest.current===before)setValue(next);}).catch(()=>{});
    return()=>{active=false;};
  },[table.ready,table.game.connected,table.base,suffix]);
  useEffect(()=>{if(last?.payload?.source)setValue({source:last.payload.source,status:last.payload.status});},[last]);
  return value;
}

const trackUrl=(base:string,id:string,suffix:string)=>`${base}/ambiance/tracks/${id.replace('track/','')}${suffix}`;

/** Catalogue de la bibliothèque, relu une fois ; null si rpg-media manque (pas de musique, la partie continue). */
export function useLibrary(table:Table,enabled:boolean,view:'default'|'tv'='default'){
  const [library,setLibrary]=useState<Library|null>(null);
  const suffix=view==='tv'?'?view=tv':'';
  useEffect(()=>{
    if(!enabled||library||!table.ready)return;
    let active=true;
    api(`${table.base}/ambiance/library${suffix}`).then(value=>{if(active&&Array.isArray(value?.items))setLibrary(value);}).catch(()=>{});
    return()=>{active=false;};
  },[enabled,library,table.ready,table.base,suffix]);
  return library;
}

/** Pupitre du MJ : morceaux de l'univers (rpg-codex), relus à l'ouverture ; null si le codex ne répond pas. */
export function useUniverseMusic(table:Table){
  const [items,setItems]=useState<UniverseTrack[]|null>(null);
  useEffect(()=>{
    if(!table.ready)return;
    let active=true;
    api(`${table.base}/ambiance/universe-music`).then(value=>{if(active&&Array.isArray(value?.items))setItems(value.items);}).catch(()=>{});
    return()=>{active=false;};
  },[table.ready,table.base]);
  return items;
}

/** Un morceau de l'univers est relayé par la table : un joueur ou la TV n'obtient que celui que joue la partie. */
export const universeTrackUrl=(base:string,id:string,suffix:string)=>`${base}/ambiance/universe-music/${id.replace('music/','')}${suffix}`;
export const UNIVERSE_CREDIT='Musique de l’univers (générée sur le PC de calcul, ACE-Step 1.5, licence MIT)';

const sleep=(ms:number)=>new Promise(resolve=>setTimeout(resolve,ms));

/** Joue l'ambiance sur cet écran quand `enabled` (consentement local au son) avec ses curseurs `levels`. `busy` : les
 * dés de cet écran roulent encore (le bruitage d'un coup attend leur résultat, comme son effet visuel, EV-6). */
export function useAmbiance(table:Table,view:'default'|'tv',enabled:boolean,levels:Levels,stage?:ReturnType<typeof useSceneStage>,busy?:()=>boolean){
  const ambiance=ambianceOf(table.game.snapshot);
  const library=useLibrary(table,enabled,view);
  const suffix=view==='tv'?'?view=tv':'';
  // La TV lit déjà la scène diffusée pour son image : elle la passe ici plutôt que de la relire.
  const own=useSceneStage(table,view,!stage);
  const prepared=stage||own;
  const mode=table.game.snapshot?.mode||'narration';
  const published=table.publications.find(p=>p.media.kind==='ambience');
  const source=useMusicSource(table,view);
  // PA-12 : l'enceinte de Music Assistant joue dans la pièce de l'hôte ; injoignable, la TV reprend la bibliothèque.
  const elsewhere=view==='tv'&&ambiance.source==='music_assistant'&&source.source==='music_assistant'&&source.status==='ok';
  const choice=useMemo(()=>{
    if(ambiance.music==='stopped')return null;
    // L'enceinte joue la piste du pupitre ou la musique de la bibliothèque pour l'ambiance : son crédit reste affiché.
    if(elsewhere){
      const item=ambiance.track?library?.items.find(t=>t.id===ambiance.track):pickMusic(library,ambiance.ambiance,ambiance.style);
      return item?{src:null,credit:item.attribution?.[table.lang]||item.attribution?.fr||''}:null;
    }
    if(ambiance.track?.startsWith('music/'))return {src:universeTrackUrl(table.base,ambiance.track,suffix),credit:UNIVERSE_CREDIT};
    if(ambiance.track){
      const item=library?.items.find(t=>t.id===ambiance.track);
      return {src:trackUrl(table.base,ambiance.track,suffix),credit:item?.attribution?.[table.lang]||item?.attribution?.fr||''};
    }
    if(!ambiance.manual&&mode==='exploration'&&published)
      return {src:`${table.base}/media/${published.media.asset_ref.split('/')[1]}/file${suffix}`,credit:''};
    // Lot 2 (PA-2) : la musique préparée joue tant que l'ambiance est celle de la scène lancée ; un mode, un combat ou le
    // pupitre la remplacent par la musique de leur ambiance.
    if(!ambiance.manual&&ambiance.scene_id&&prepared.stage?.music&&prepared.stage.scene?.id===ambiance.scene_id){
      const license=prepared.stage.music.license;
      return {src:prepared.file(prepared.stage.music),credit:license?[license.attribution,license.license,license.source].filter(Boolean).join(' · '):''};
    }
    const item=pickMusic(library,ambiance.ambiance,ambiance.style);
    return item?{src:trackUrl(table.base,item.id,suffix),credit:item.attribution?.[table.lang]||item.attribution?.fr||''}:null;
  },[ambiance.music,ambiance.track,ambiance.manual,ambiance.ambiance,ambiance.scene_id,ambiance.style,elsewhere,library,prepared.stage,mode,published?.event_id,table.base,table.lang,suffix]);
  useEffect(()=>{mixer.setLevels(levels);},[levels.music,levels.sfx,levels.voice]);
  useEffect(()=>{if(enabled)mixer.enable();else mixer.disable();},[enabled]);
  // Une scène vient d'être lancée : l'état arrive souvent avant la scène diffusée ; l'écran attend celle-ci plutôt que de
  // jouer un instant la musique de la bibliothèque (un seul fondu, vers la musique préparée).
  const waiting=Boolean(!elsewhere&&ambiance.music!=='stopped'&&!ambiance.manual&&!ambiance.track&&ambiance.scene_id&&prepared.stage?.scene?.id!==ambiance.scene_id);
  useEffect(()=>{if(enabled&&!waiting)mixer.setMusic(choice?.src||null);},[enabled,waiting,choice?.src]);
  useEffect(()=>()=>mixer.disable(),[]);
  // PA-8 : un bruitage du MJ arrive une fois, en direct ; ceux reçus avant le son ou l'ouverture ne sont jamais joués.
  const seen=useRef(new WeakSet<Event>()),primed=useRef(false);
  useEffect(()=>{
    for(const event of table.game.events){
      if(event.type!=='ambiance.sfx'||seen.current.has(event))continue;
      seen.current.add(event);
      const track=event.payload?.track;
      if(primed.current&&enabled&&typeof track==='string'&&track.startsWith('track/'))mixer.playSfx(trackUrl(table.base,track,suffix));
    }
    primed.current=true;
  },[table.game.events,enabled,table.base,suffix]);
  // §5.3 : chaque coup résolu joue une fois le bruitage de sa famille, après les dés, en direct seulement (jamais à la
  // reconnexion ni au rejeu du MJ). Coup de la table : `fx.played`, déjà filtré pour cet écran (rien d'un jet caché ni
  // d'une créature qu'il ne voit pas). Coup du MJ IA : `agent.effect.applied` (dégâts, soin, état), seulement sur un jeton
  // que cet écran voit, comme sa bulle sur la carte (Staging).
  const live=useRef({enabled,library,style:ambiance.style,busy,base:table.base,suffix});
  live.current={enabled,library,style:ambiance.style,busy,base:table.base,suffix};
  useFreshEvents(table.game.events,table.game.connected,event=>{
    const now=live.current;
    if(!now.enabled)return;
    const coup=event.type==='fx.played'&&!event.payload?.replay?coupOf(event.payload?.cues)
      :event.type==='agent.effect.applied'&&tokenForTarget(table.game.snapshot?.tokens||[],event.payload?.data?.target)
        ?AGENT_COUPS[event.payload?.data?.kind]||null:null;
    const item=pickCoup(now.library,coup,now.style);
    if(!item)return;
    const src=trackUrl(now.base,item.id,now.suffix);
    void (async()=>{
      await sleep(100);  // les dés du même coup arrivent avec lui : le plateau les reçoit d'abord
      for(let waited=0;live.current.busy?.()&&waited<15000;waited+=100)await sleep(100);
      mixer.playSfx(src);
    })();
  });
  return {ambiance,library,credit:enabled&&choice?.credit||''};
}

/** Curseurs d'un appareil (joueur à distance), gardés sur cet appareil seulement (PA-6). */
export function useDeviceLevels(session:string){
  const key=`rpg-table:ambiance:${session}`;
  const [value,setValue]=useState<{enabled:boolean;levels:Levels}>(()=>{
    try{const stored=JSON.parse(localStorage.getItem(key)||'null');if(stored&&typeof stored.enabled==='boolean')return {enabled:stored.enabled,levels:{...DEFAULT_AMBIANCE.tv,...stored.levels}};}catch{/* valeur abîmée : défauts */}
    return {enabled:false,levels:{...DEFAULT_AMBIANCE.tv}};
  });
  const update=(next:{enabled:boolean;levels:Levels})=>{setValue(next);try{localStorage.setItem(key,JSON.stringify(next));}catch{/* stockage plein */}};
  return {...value,setEnabled:(enabled:boolean)=>update({...value,enabled}),setLevels:(levels:Levels)=>update({...value,levels})};
}
