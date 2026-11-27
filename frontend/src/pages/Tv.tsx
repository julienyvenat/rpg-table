/** Shared TV (dark): map, battlemap, scene images and ambience. Always the public projection (view=tv). */
import {useEffect,useRef,useState} from 'react';
import {BattleMap} from '../components/BattleMap';
import {Initiative,MiniMap,ModePill,PartyBar,lastNarration} from '../components/Common';
import {Gate} from '../components/Gate';
import {useTable} from '../hooks/useTable';
import {useVoice} from '../hooks/useVoice';
import type {Table} from '../hooks/useTable';

export function Tv(){
  const table=useTable('tv');
  // Télé détachée par l'hôte (P-5) : socket fermée en 4401 ou 401 en REST ; retour sur /tv, qui affiche un nouveau code.
  const paired=useRef(false);
  if(table.context?.tv)paired.current=true;
  // Partie close : la session répond 404 à la télé, qui revient aussi sur /tv.
  const gone=table.expired||table.error==='not_found';
  useEffect(()=>{if(gone&&(paired.current||!table.me))location.replace('/tv');},[gone,table.me]);
  // Sans WebSocket (salon d'attente, coupure), la télé revérifie son rattachement toutes les 3 s.
  const {context,game,refresh}=table;
  useEffect(()=>{if(!context?.tv||game.connected)return;const timer=setInterval(()=>{refresh().catch(err=>{if((err as {status?:number}).status===404)location.replace('/tv');});},3000);return()=>clearInterval(timer);},[context?.tv,game.connected,refresh]);
  return <Gate table={table}><TvScreen table={table}/></Gate>;
}

function TvScreen({table}:{table:Table}){
  const {game,session,me,publications}=table;
  const snapshot=game.snapshot!,mode=snapshot.mode||'narration';
  const [sound,setSound]=useState(false);
  const scene=publications.find(p=>p.media.kind==='scene'),ambience=publications.find(p=>p.media.kind==='ambience');
  const file=(ref:string)=>`${table.base}/media/${ref.split('/')[1]}/file?view=tv`;
  const subtitle=lastNarration(game.events);
  // Public GM lines only (server-routed): Piper through rpg-media, browser voice as fallback.
  const voice=useVoice(table,'tv',sound);
  const audio=useRef<HTMLAudioElement|null>(null);
  useEffect(()=>{const node=audio.current;if(!node)return;if(sound&&mode==='exploration')node.play().catch(()=>{});else node.pause();},[sound,mode,ambience?.event_id]);
  const map=<BattleMap snapshot={snapshot} session={session} subject="" role="player" view="tv" readonly lang={table.lang} move={()=>{}}/>;
  return <div className={'screen tv mode-'+mode}>
    <header className="tv-bar"><ModePill mode={mode}/>{snapshot.scene?.title&&<h1>{snapshot.scene.title}</h1>}
      <button className="quiet" aria-pressed={sound} onClick={()=>setSound(!sound)}>{sound?'Couper le son':voice.available?'Activer le son et la voix':'Activer le son'}</button>
      {sound&&voice.available&&voice.source&&<small className="voice-source" role="status">{voice.source==='piper'?'Voix : Piper':'Voix du navigateur (secours)'}</small>}</header>
    {mode==='narration'&&<main className="tv-narration">
      <figure className="tv-scene">{scene?<img src={file(scene.media.asset_ref)} alt="Illustration de la scène"/>:<div className="placeholder">Le MJ plante le décor…</div>}
        <aside className="tv-minimap"><MiniMap snapshot={snapshot}/><small>Position du groupe</small></aside></figure>
      {subtitle&&<p className="subtitle" aria-live="polite">{subtitle}</p>}
    </main>}
    {mode==='exploration'&&<main className="tv-exploration">
      <section className="tv-map">{map}</section>
      <aside className="tv-side">{scene&&<img className="tv-place" src={file(scene.media.asset_ref)} alt="Le lieu"/>}
        {ambience&&<audio ref={audio} src={file(ambience.media.asset_ref)} loop preload="none"/>}
        {snapshot.elements.filter(e=>e.visibility==='public').slice(-4).map(e=><p key={e.id} className="found">◆ {e.label.fr||e.label.en}</p>)}
        {ambience&&!sound&&<p className="muted">Ambiance sonore disponible : activez le son.</p>}</aside>
    </main>}
    {mode==='combat'&&<main className="tv-combat">
      <section className="tv-map">{map}</section>
      <aside className="tv-side"><h2>Initiative{snapshot.combat?` · round ${snapshot.combat.round}`:''}</h2><Initiative snapshot={snapshot}/></aside>
    </main>}
    <footer className="tv-party"><PartyBar table={table} compact/></footer>
    {me&&<span className="sr-only">Connecté en tant que {me.subject}</span>}
  </div>;
}
