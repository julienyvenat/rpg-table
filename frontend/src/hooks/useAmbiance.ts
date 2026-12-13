/** Pupitre d'ambiance, lot 1 : ce que joue un écran. L'ambiance vient du serveur (`snapshot.ambiance`) ; l'écran
 * choisit la même musique que les autres (règle déterministe ci-dessous), fait les fondus et le ducking (mixer.ts).
 * Musique jouée, par priorité : piste choisie au pupitre ; ambiance publiée en exploration ou musique préparée de la
 * scène (PA-2), sauf choix manuel du MJ ; sinon la première musique de la bibliothèque libre pour l'ambiance. */
import {useEffect,useMemo,useRef,useState} from 'react';
import {api} from '../api';
import {mixer} from '../audio/mixer';
import type {Levels} from '../audio/mixer';
import {useSceneStage} from '../components/PreparedScenes';
import type {Event} from '../types';
import type {Table} from './useTable';

export type AmbianceState={ambiance:string;track:string|null;manual:boolean;music:'playing'|'stopped';locked:boolean;tv:Levels;scene_id:string|null};
export type LibraryTrack={id:string;kind:'music'|'sfx';ambiances:string[];style:string;title:string;author?:string;duration_seconds?:number;license?:string;attribution?:{fr?:string;en?:string}};
export type Library={ambiances:{id:string;label:{fr?:string;en?:string}}[];styles:{id:string;label:{fr?:string;en?:string}}[];items:LibraryTrack[]};

export const DEFAULT_AMBIANCE:AmbianceState={ambiance:'narration',track:null,manual:false,music:'playing',locked:false,tv:{music:70,sfx:80,voice:100},scene_id:null};
export const AMBIANCE_LABELS:Record<string,string>={narration:'Narration',exploration:'Exploration',combat:'Combat',calme:'Calme',tension:'Tension',mystere:'Mystère',victoire:'Victoire',repos:'Repos',taverne:'Taverne animée'};

export function ambianceOf(snapshot:{[key:string]:any}|null|undefined):AmbianceState{
  return {...DEFAULT_AMBIANCE,...(snapshot?.ambiance||{}),tv:{...DEFAULT_AMBIANCE.tv,...(snapshot?.ambiance?.tv||{})}};
}

/** Première musique de la bibliothèque pour une ambiance : tous les écrans font le même choix. */
export function pickMusic(library:Library|null,ambiance:string){
  return library?.items.find(t=>t.kind==='music'&&t.ambiances.includes(ambiance))||null;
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

/** Joue l'ambiance sur cet écran quand `enabled` (consentement local au son) avec ses curseurs `levels`. */
export function useAmbiance(table:Table,view:'default'|'tv',enabled:boolean,levels:Levels,stage?:ReturnType<typeof useSceneStage>){
  const ambiance=ambianceOf(table.game.snapshot);
  const library=useLibrary(table,enabled,view);
  const suffix=view==='tv'?'?view=tv':'';
  // La TV lit déjà la scène diffusée pour son image : elle la passe ici plutôt que de la relire.
  const own=useSceneStage(table,view,!stage);
  const prepared=stage||own;
  const mode=table.game.snapshot?.mode||'narration';
  const published=table.publications.find(p=>p.media.kind==='ambience');
  const choice=useMemo(()=>{
    if(ambiance.music==='stopped')return null;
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
    const item=pickMusic(library,ambiance.ambiance);
    return item?{src:trackUrl(table.base,item.id,suffix),credit:item.attribution?.[table.lang]||item.attribution?.fr||''}:null;
  },[ambiance.music,ambiance.track,ambiance.manual,ambiance.ambiance,ambiance.scene_id,library,prepared.stage,mode,published?.event_id,table.base,table.lang,suffix]);
  useEffect(()=>{mixer.setLevels(levels);},[levels.music,levels.sfx,levels.voice]);
  useEffect(()=>{if(enabled)mixer.enable();else mixer.disable();},[enabled]);
  // Une scène vient d'être lancée : l'état arrive souvent avant la scène diffusée ; l'écran attend celle-ci plutôt que de
  // jouer un instant la musique de la bibliothèque (un seul fondu, vers la musique préparée).
  const waiting=Boolean(ambiance.music!=='stopped'&&!ambiance.manual&&!ambiance.track&&ambiance.scene_id&&prepared.stage?.scene?.id!==ambiance.scene_id);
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
