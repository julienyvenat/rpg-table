/** Shared TV (dark): map, battlemap, scene images and ambience. Always the public projection (view=tv). */
import {HealthLight} from '../components/HealthLight';
import {VoiceChatButton} from '../components/VoiceChat';
import {SessionRecordingBar} from '../components/SessionRecording';
import {useEffect,useRef,useState} from 'react';
import {BattleMap} from '../components/BattleMap';
import {useNextView} from '../hooks/useNextView';
import {useConditionCatalog} from '../components/Conditions';
import {useActiveZones} from '../components/Zones';
import {useSharedMeasures} from '../components/Measure';
import {ConnectionLost,MiniMap,ModePill,PartyBar,lastNarration} from '../components/Common';
import {Breadcrumb} from '../components/Exploration';
import {WorldMap} from '../components/WorldMap';
import {InitiativeBar} from '../components/InitiativeBar';
import {TurnEconomy} from '../components/TurnEconomy';
import {useRulesModule} from '../hooks/useRulesModule';
import {Gate} from '../components/Gate';
import {WaitingLine,useSceneStage} from '../components/PreparedScenes';
import {TableRolls} from '../components/HiddenRolls';
import {TvRolls} from '../components/RollDisplay';
import {TvRandomDraw} from '../components/RandomTables';
import {AiIndicator,useAiControl} from '../components/HostConsole';
import {GmSilence} from '../components/GuidedMessage';
import {useHiddenRolls} from '../hooks/useHiddenRolls';
import {useTable} from '../hooks/useTable';
import {useVoice} from '../hooks/useVoice';
import {ambianceOf,useAmbiance} from '../hooks/useAmbiance';
import {mixer} from '../audio/mixer';
import {NpcPortrait,lastNpcLine} from '../components/NpcPortrait';
import {SceneImage} from '../components/SceneImage';
import {TurnPause} from '../components/TurnPause';
import {ScreenStage} from '../components/RoomScreen';
import type {Table} from '../hooks/useTable';
import type {MapElement} from '../components/BattleMap';
import {useCombatFx} from '../effects/useCombatFx';
import {ObserverChat} from '../components/ObserverChat';

// Un seul départ vers /tv : deux location.replace coup sur coup annulent la première navigation (ERR_ABORTED).
let leaving=false;
function leave(){if(!leaving){leaving=true;location.replace('/tv');}}

export function Tv(){
  const table=useTable('tv');
  // Télé détachée par l'hôte (P-5) : socket fermée en 4401 ou 401 en REST ; retour sur /tv, qui affiche un nouveau code.
  const paired=useRef(false);
  if(table.context?.tv)paired.current=true;
  // Partie close : la session répond 404 à la télé, qui revient aussi sur /tv.
  // YVE-544 : la fin reçue en direct garde l'écran « La partie est terminée » (la télé est détachée juste après).
  const gone=!table.ended&&(table.expired||table.error==='not_found');
  useEffect(()=>{if(gone&&(paired.current||!table.me))leave();},[gone,table.me]);
  // Sans WebSocket (salon d'attente, coupure), la télé revérifie son rattachement toutes les 3 s.
  const {context,game,refresh}=table;
  useEffect(()=>{if(!context?.tv||game.connected||table.ended)return;const timer=setInterval(()=>{refresh().catch(err=>{if((err as {status?:number}).status===404)leave();});},3000);return()=>clearInterval(timer);},[context?.tv,game.connected,table.ended,refresh]);
  return <Gate table={table}><TvScreen table={table}/></Gate>;
}

function TvScreen({table}:{table:Table}){
  const {game,session,me,publications,pending}=table;
  const snapshot=game.snapshot!,mode=snapshot.mode||'narration';
  useNextView(snapshot,session,'tv');
  const [sound,setSound]=useState(false);
  const scene=publications.find(p=>p.media.kind==='scene'),ambience=publications.find(p=>p.media.kind==='ambience');
  const file=(ref:string)=>`${table.base}/media/${ref.split('/')[1]}/file?view=tv`;
  // PS-9 : image et musique de la scène préparée lancée par le MJ ; elles passent devant les médias publiés avant.
  const prepared=useSceneStage(table,'tv'),stage=prepared.stage;
  const sceneImage=stage?.image?prepared.file(stage.image):scene?file(scene.media.asset_ref):'';
  // Messages guidés, lot 2 : image de scène encore attendue, plus récente que la dernière publiée.
  const waiting=!stage?.image&&pending.some(item=>item.kind==='scene'&&item.seq>(scene?.seq||0));
  const subtitle=lastNarration(game.events);
  // Public GM lines only (server-routed): Piper through rpg-media, browser voice as fallback.
  const voice=useVoice(table,'tv',sound);
  const rolls=useHiddenRolls(table,true);
  const control=useAiControl(table);
  const nameOf=(subject:string)=>table.party?.characters.find(c=>c.owner_sub===subject)?.name||'un joueur';
  // Pupitre d'ambiance (lot 1) : musique et bruitages pilotés par le serveur, curseurs de la TV réglés par le MJ.
  const ambiance=useAmbiance(table,'tv',sound,ambianceOf(snapshot).tv,prepared);
  const catalog=useConditionCatalog(table),module=useRulesModule(table);
  useActiveZones(table,true);  // ZE-12: lingering zones stay on the TV map, public view even under a GM login
  useSharedMeasures(table,true);  // MD-9, MD-11: rulers shared by a player or the GM
  // Combat visual effects (CDC Effets visuels, lot 2): the TV is their main screen, 60 i/s; no dice tray to wait for here.
  // No menu on the TV: the GM reduces the animations for the whole table (lot 5); cut effects are never sent.
  const mapHandle=useRef<MapElement|null>(null),reduced=Boolean(snapshot.effects?.reduced);
  useCombatFx(game.events,game.connected,mapHandle,{enabled:true,feel:!reduced,reduced});
  const map=<BattleMap snapshot={snapshot} session={session} subject="" role="player" view="tv" readonly lang={table.lang} move={()=>{}} zones={game.zones} measures={game.measures} drawings={game.drawings} conditions={catalog.byId} roundSeconds={catalog.roundSeconds} handle={mapHandle} fx={!reduced}/>;
  // CC BY-NC-SA 4.0 credit wherever the JB2A animations play (docs/visual-effects-assets.md).
  const fxCredit=<small className="fx-credit">Animations : JB2A (CC BY-NC-SA 4.0)</small>;
  return <div className={'screen tv mode-'+mode}>
    <header className="tv-bar"><ModePill mode={mode}/>{snapshot.scene?.title&&<h1>{snapshot.scene.title}</h1>}
      <button className="quiet" aria-pressed={sound} onClick={()=>{if(!sound)mixer.enable(true);/* iOS : le son ne démarre que dans le geste */setSound(!sound);}}>{sound?'Couper le son':voice.available?'Activer le son et la voix':'Activer le son'}</button>
      {sound&&voice.available&&voice.source&&<small className="voice-source" role="status">{voice.source==='piper'?'Voix : Piper':'Voix du navigateur (secours)'}</small>}{table.context?.tv&&<VoiceChatButton table={table} tv/>/* le salon : la télé appairée seulement */}<HealthLight health={game.health} lang={table.lang}/>{table.context?.tv&&<SessionRecordingBar table={table}/>/* le salon voit qu'il est enregistré */}
      {table.context?.observer&&<small className="observer-badge" role="status">{table.lang==='en'?'You are watching this game':'Vous observez la partie'}</small>}</header>
    <ConnectionLost table={table}/>
    <TurnPause events={game.events} snapshot={snapshot} lang={table.lang}/>
    {/* ES-7 : la vue suit le mode de la table ; ES-8 : le MJ impose une image, zoome ou met en pause. */}
    <ScreenStage screen={snapshot.screen} file={file} lang={table.lang}><>
    {mode==='narration'&&<main className="tv-narration">
      <figure className="tv-scene">{sceneImage||waiting?<SceneImage src={sceneImage||null} waiting={waiting} alt="Illustration de la scène" lang={table.lang}/>:<div className="placeholder">Le MJ plante le décor…</div>}
        <aside className="tv-minimap"><MiniMap snapshot={snapshot}/><small>Position du groupe</small></aside></figure>
      <WaitingLine events={game.events} className="subtitle waiting"/>
      <NpcPortrait base={table.base} event={lastNpcLine(game.events)} view="tv"/>
      {subtitle&&<p className="subtitle" aria-live="polite">{subtitle}</p>}
    </main>}
    {mode==='exploration'&&<main className="tv-exploration">
      <section className={'tv-map'+(snapshot.map.world_map?' tv-world':'')}>{snapshot.map.world_map?<WorldMap table={table} base={table.base} lang={table.lang} tv shared={snapshot.map.world_map} snapshot={snapshot}/>:<><Breadcrumb map={snapshot.map}/>{map}{fxCredit}</>}</section>
      <aside className="tv-side">{scene&&<img className="tv-place" src={file(scene.media.asset_ref)} alt="Le lieu" decoding="async" fetchPriority="low"/>}
        {snapshot.elements.filter(e=>e.visibility==='public').slice(-4).map(e=><p key={e.id} className="found">◆ {e.label.fr||e.label.en}</p>)}
        {ambience&&!sound&&<p className="muted">Ambiance sonore disponible : activez le son.</p>}</aside>
    </main>}
    {mode==='combat'&&<main className="tv-combat">
      {/* CB-DA-3: the turn order runs across the top of the battlemap; CB-DA-5: the active combatant's resources beside it. */}
      <div className="tv-initiative"><InitiativeBar snapshot={snapshot} subject="" lang={table.lang} session={session}/></div>
      <section className="tv-map">{map}{fxCredit}</section>
      <aside className="tv-side">{snapshot.combat?<TurnEconomy snapshot={snapshot} token={snapshot.tokens.find(t=>t.id===snapshot.combat?.active_token_id)} lang={table.lang} module={module} titled/>
        :<p className="muted">L’initiative n’est pas encore lancée.</p>}</aside>
    </main>}
    </></ScreenStage>
    <div className="tv-ai"><AiIndicator control={control}/>{table.context?.gm_type==='ai'&&<GmSilence events={game.events} lang={table.lang} tone={table.context?.guided_tone}/>}</div>
    {ambiance.credit&&<small className="credit">♪ {ambiance.credit}</small>}
    {mode!=='narration'&&<WaitingLine events={game.events} className="subtitle waiting"/>}
    <TableRolls table={table} rolls={rolls} nameOf={nameOf} tv/>
    <TvRolls events={game.events} lang={table.lang} nameOf={nameOf} since={snapshot.last_seq} moduleRead={module.available}/>
    <TvRandomDraw events={game.events}/>
    <footer className="tv-party"><PartyBar table={table} compact/></footer>
    {table.context?.observer&&<ObserverChat table={table}/>/* OB-8 : le seul champ de saisie d'un observateur, jamais vers la table */}
    {me&&<span className="sr-only">Connecté en tant que {me.subject}</span>}
  </div>;
}
