/** Préparation du scénario (lots 4 et 6) : scène préparée jouée sans appel IA, textes d'attente pendant la réflexion
 * du MJ IA, et, pour le MJ, contenu à déclencher, ajouts en direct, improvisation et suggestions hors scénario. */
import {useCallback,useEffect,useRef,useState} from 'react';
import {api} from '../api';
import type {Event} from '../types';
import type {Table} from '../hooks/useTable';
import {useSettled} from '../hooks/useSettled';

type Media={element_id:string;url:string;license?:{source?:string;license?:string;attribution?:string;url?:string}|null}|null;
export type Stage={version:number;scene:{id:string;title:string}|null;image:Media;music:Media};
type Element={id:string;kind:'narration'|'image'|'music'|'npc_line';npc_id:string|null;text:string;media:number;played:boolean;improvised:boolean};
type OffScript={active:boolean;since:number|null;minutes:number;return_delay_minutes:number;due:boolean};
type Catalog={scenario_id:string|null;current:{scene_id:string;title:string}|null;scenes:{id:string;title:string;state:string}[];off_script:OffScript};
type Suggestion={id:string;name:string;in_scenario:boolean;improvised:boolean};

const STAGE_EVENTS=new Set(['scene.stage']);
const KIND_LABEL:Record<string,string>={narration:'Narration',image:'Image',music:'Musique',npc_line:'Réplique'};
const STATE_LABEL:Record<string,string>={todo:'à faire',in_progress:'en cours',ready:'prête',review:'à revoir'};

/** Scène diffusée (image et musique préparées), relue quand la table annonce un changement. */
export function useSceneStage(table:Table,view:'default'|'tv'='default',active=true){
  const [stage,setStage]=useState<Stage|null>(null);
  const suffix=view==='tv'?'?view=tv':'';
  const load=useCallback(()=>api(`${table.base}/scenes/stage${suffix}`).then(setStage).catch(()=>{}),[table.base,suffix]);
  const ready=table.ready&&active;
  useEffect(()=>{if(ready)load();},[ready,load]);
  const last=table.game.events.at(-1);
  useEffect(()=>{if(last&&STAGE_EVENTS.has(last.type))load();},[last,load]);
  const file=(item:Media)=>item?`${table.base}/${item.url}${suffix}`:'';
  return {stage,file};
}

/** PS-10 : texte d'attente en cours pendant la réflexion du MJ IA ; null quand il a répondu. */
export function waitingOf(events:Event[]){
  for(let i=events.length-1;i>=0;i--){
    const type=events[i].type;
    if(type==='waiting.stopped')return null;
    if(type==='waiting.text')return {text:events[i].payload.text as string,key:String(events[i].payload.element_id)};
    if(type==='waiting.thinking'||type==='waiting.started')return {text:'Le MJ réfléchit…',key:'thinking-'+i};
  }
  return null;
}

export function WaitingLine({events,className='waiting'}:{events:Event[];className?:string}){
  const waiting=waitingOf(events);
  return waiting?<p key={waiting.key} className={className} role="status" aria-live="polite">{waiting.text}</p>:null;
}

/** Musique de la scène, en boucle, quand le son est activé (TV). */
export function SceneMusic({src,enabled}:{src:string;enabled:boolean}){
  const audio=useRef<HTMLAudioElement|null>(null),settled=useSettled();
  useEffect(()=>{const node=audio.current;if(!node)return;if(enabled&&src)node.play().catch(()=>{});else node.pause();},[enabled,src,settled]);
  return src&&settled?<audio ref={audio} src={src} loop preload="auto" className="scene-music"/>:null;
}

export function Credit({music}:{music:Media}){
  const value=music?.license;
  if(!value)return null;
  return <small className="credit">♪ {[value.attribution,value.license,value.source].filter(Boolean).join(' · ')}</small>;
}

/** Vue MJ : scènes du scénario, contenu préparé à déclencher, ajouts en direct, improvisation et hors scénario. */
export function Prepared({table,readonly=false,offScript}:{table:Table;readonly?:boolean;offScript:boolean}){
  const [catalog,setCatalog]=useState<Catalog|null>(null),[selected,setSelected]=useState(''),[content,setContent]=useState<{scene_id:string;title:string;elements:Element[];waiting_texts:number}|null>(null);
  const [suggestions,setSuggestions]=useState<{npc:Suggestion[];location:Suggestion[];scene:Suggestion[]}|null>(null),[failed,setFailed]=useState(false);
  const [live,setLive]=useState(''),[speaker,setSpeaker]=useState(''),[kind,setKind]=useState<'npc'|'location'|'scene'>('npc'),[name,setName]=useState(''),[description,setDescription]=useState(''),[done,setDone]=useState('');
  const lang=table.lang;
  const load=useCallback(()=>api(`${table.base}/scenes?lang=${lang}`).then(value=>{if(!Array.isArray(value?.scenes)||!value.off_script)throw new Error('invalid');setCatalog(value);setFailed(false);}).catch(()=>setFailed(true)),[table.base,lang]);
  useEffect(()=>{if(table.ready)load();},[table.ready,load]);
  const last=table.game.events.at(-1);
  useEffect(()=>{if(last&&['scene.stage','scenario.off','scenario.back','narration.published'].includes(last.type))load();},[last,load]);
  const scene=selected||catalog?.current?.scene_id||catalog?.scenes[0]?.id||'';
  useEffect(()=>{if(!scene){setContent(null);return;}api(`${table.base}/scenes/${scene.replace('scene/','')}?lang=${lang}`).then(value=>setContent(Array.isArray(value?.elements)?value:null)).catch(()=>setContent(null));},[scene,table.base,lang,catalog?.current?.scene_id,last?.type==='narration.published'?last.event_id:null]);
  const active=offScript||Boolean(catalog?.off_script.active);
  useEffect(()=>{if(!active){setSuggestions(null);return;}api(`${table.base}/scenes/suggestions?lang=${lang}`).then(value=>setSuggestions(Array.isArray(value?.npc)?value:null)).catch(()=>setSuggestions(null));},[active,table.base,lang]);
  const launch=async(id:string)=>{if(await table.mutate(`/scenes/${id.replace('scene/','')}/launch`,{lang}))load();};
  const play=(id:string)=>table.mutate('/scenes/play',{element_id:id,lang});
  const npcs=[...new Set((content?.elements||[]).filter(e=>e.npc_id).map(e=>e.npc_id!))];
  // Identité des PNJ (lot 5) : répliques fétiches du PNJ choisi, jouées avec sa voix enregistrée.
  const [signature,setSignature]=useState<{speaks:boolean;cry:boolean;lines:{key:string;text:string;ready:boolean}[]}|null>(null);
  useEffect(()=>{if(!speaker){setSignature(null);return;}api(`${table.base}/npc/lines?npc_id=${encodeURIComponent(speaker)}&lang=${lang}`).then(value=>setSignature(Array.isArray(value?.lines)?value:null)).catch(()=>setSignature(null));},[speaker,table.base,lang]);
  const speak=(key?:string)=>table.mutate('/npc/say',{npc_id:speaker,lang,...(key?{key}:{})});
  const say=async(e:React.FormEvent)=>{e.preventDefault();const body=speaker?{kind:'npc_line',npc_id:speaker,text:live,lang}:{kind:'narration',text:live,lang};if(await table.mutate('/scenes/live',body))setLive('');};
  const improvise=async(e:React.FormEvent)=>{e.preventDefault();const result=await table.mutate('/scenes/improvise',{type:kind,name,description,lang});if(result){setDone(`${name} : ajouté à l’univers, marqué « improvisé ».`);setName('');setDescription('');}};
  const off=catalog?.off_script;
  return <section className="panel prepared" aria-label="Contenu préparé"><div className="section-title"><h2>Contenu préparé de la scène</h2><span>Privé MJ</span></div>
    {active&&<div className="advice off-script-alert" role="alert"><strong>Hors scénario</strong>{off?.active?` · depuis ${Math.floor(off.minutes)} min (retour prévu après ${off.return_delay_minutes} min)`:''}
      {suggestions&&<><p className="small">Éléments de l’univers encore inutilisés :</p>
        <ul className="list suggestions">{(['npc','location','scene'] as const).flatMap(k=>suggestions[k].map(item=><li key={item.id}><span>{item.name} <small>{k==='npc'?'PNJ':k==='location'?'Lieu':'Scène'}{item.in_scenario?' · prévu dans ce scénario':''}{item.improvised?' · improvisé':''}</small></span>
          {k==='scene'&&!readonly&&<button className="secondary small" onClick={()=>launch(item.id)}>Lancer</button>}</li>))}</ul>
        {!suggestions.npc.length&&!suggestions.location.length&&!suggestions.scene.length&&<p className="muted small">Tout l’univers a déjà servi.</p>}</>}</div>}
    {failed&&<p className="muted small">Le contenu préparé est momentanément indisponible ; la partie continue.</p>}
    {catalog&&!catalog.scenario_id&&<p className="muted small">Aucun scénario choisi pour cette partie : seules les improvisations sont possibles.</p>}
    {catalog&&catalog.scenes.length>0&&<label>Scène du scénario<select value={scene} onChange={e=>setSelected(e.target.value)}>{catalog.scenes.map(s=><option key={s.id} value={s.id}>{s.title} · {STATE_LABEL[s.state]||s.state}{catalog.current?.scene_id===s.id?' · en cours':''}</option>)}</select></label>}
    {content&&<>{!readonly&&<button disabled={table.busy} onClick={()=>launch(content.scene_id)}>{catalog?.current?.scene_id===content.scene_id?'Relancer la scène':'Lancer la scène'}</button>}
      <ul className="list prepared-elements">{content.elements.map(e=><li key={e.id} className={e.played?'played':''}><span><small>{KIND_LABEL[e.kind]}{e.npc_id?' · '+e.npc_id.replace('npc/',''):''}{e.improvised?' · improvisé':''}{e.played?' · joué':''}</small> {e.text||(e.media?'fichier prêt':'')}</span>
        {!readonly&&catalog?.current?.scene_id===content.scene_id&&<button className="secondary small" disabled={table.busy} onClick={()=>play(e.id)}>Diffuser</button>}</li>)}</ul>
      {!content.elements.length&&<p className="muted small">Rien de prêt pour cette scène : jouez-la librement.</p>}
      <p className="muted small">{content.waiting_texts} texte(s) d’attente pour la réflexion du MJ IA.</p></>}
    {!readonly&&<><form className="live-form" onSubmit={say}><label>Ajouter en direct<textarea rows={2} maxLength={4000} required value={live} onChange={e=>setLive(e.target.value)}/></label>
      <label>Voix<select value={speaker} onChange={e=>setSpeaker(e.target.value)}><option value="">Narrateur</option>{npcs.map(n=><option key={n} value={n}>{n.replace('npc/','')}</option>)}</select></label>
      <button className="secondary" disabled={table.busy||!live.trim()}>Diffuser et garder dans l’univers</button></form>
    {signature&&<div className="signature-lines" aria-label="Répliques fétiches"><p className="small">Répliques fétiches de {speaker.replace('npc/','')} :</p>
      {!signature.speaks&&signature.cry&&<button className="secondary small" disabled={table.busy} onClick={()=>speak()}>Faire entendre son cri</button>}
      <ul className="list">{signature.lines.map(line=><li key={line.key}><span><small>{line.key}{line.ready?' · voix prête':' · voix du narrateur'}</small> {line.text}</span>
        <button className="secondary small" disabled={table.busy} onClick={()=>speak(line.key)}>Faire dire</button></li>)}</ul>
      {!signature.lines.length&&signature.speaks&&<p className="muted small">Pas encore de répliques fétiches (générées après la confirmation de sa voix dans le Studio).</p>}</div>}
    <form className="improvise-form" onSubmit={improvise}><div className="fields"><label>Improviser<select value={kind} onChange={e=>setKind(e.target.value as 'npc'|'location'|'scene')}><option value="npc">PNJ</option><option value="location">Lieu</option><option value="scene">Scène</option></select></label>
      <label>Nom<input required maxLength={200} value={name} onChange={e=>setName(e.target.value)}/></label></div>
      <label>Description (MJ seul)<textarea rows={2} maxLength={4000} value={description} onChange={e=>setDescription(e.target.value)}/></label>
      <button className="secondary" disabled={table.busy||!name.trim()}>Ajouter à l’univers</button>{done&&<p className="small" role="status">{done}</p>}</form></>}
  </section>;
}
