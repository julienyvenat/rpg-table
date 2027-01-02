/** GM tablet: the same three modes, omniscient (whole map, hidden elements, every statistic). */
import {HealthLight} from '../components/HealthLight';
import {GameSwitcher} from '../components/GameSwitcher';
import {keptScope,useKept,useKeptScroll} from '../hooks/useKept';
import {useCallback,useEffect,useMemo,useRef,useState} from 'react';
import {api} from '../api';
import {BattleMap} from '../components/BattleMap';
import type {MapElement} from '../components/BattleMap';
import {Feed,ConnectionLost,Notice,RulesAbsent} from '../components/Common';
import {AiIndicator,HostConsole,useAiControl} from '../components/HostConsole';
import {ReportProblem} from '../components/ReportProblem';
import {GmMenu,GmToolScreen} from '../components/GmMenu';
import type {GmTool} from '../components/GmMenu';
import {XCard} from '../components/TableGuard';
import {captureScreen} from '../bugReport';
import {VoiceChatPanel,VoiceFallback,VoiceMicPill,useVoiceChat,voiceFallback} from '../components/VoiceChat';
import type {VoiceChat} from '../voice/voiceChat';
import {CampaignMemory} from '../components/CampaignMemory';
import {SessionRecordingBar,SessionTranscripts,useSessionRecording} from '../components/SessionRecording';
import {AmbianceConsole} from '../components/Ambiance';
import {AMBIANCE_LABELS} from '../hooks/useAmbiance';
import {GameEvent} from '../components/GameEvent';
import {Breadcrumb,MapLevel} from '../components/Exploration';
import {WorldMap} from '../components/WorldMap';
import {GmHiddenRolls} from '../components/HiddenRolls';
import {LootPanel} from '../components/Loot';
import {MarketPanel} from '../components/Market';
import {CombatLauncher,RefusalNote,RemoveToken} from '../components/CombatLauncher';
import {useRulesModule} from '../hooks/useRulesModule';
import {PresentationView} from '../components/PresentationView';
import {PresentationConsole} from '../components/PresentationConsole';
import {ScreenConsole} from '../components/RoomScreen';
import {TvLink,useTvLinked} from '../components/TvLink';
import {EndSession} from '../components/SessionEnd';
import {Prepared} from '../components/PreparedScenes';
import {Upcoming} from '../components/Upcoming';
import {RandomTablesPanel} from '../components/RandomTables';
import {GameClock,RulesPanel,TimePanel} from '../components/RulesPanel';
import {DueConditions,PoseCondition,useConditionActions,useConditionCatalog} from '../components/Conditions';
import {RulesRoll} from '../components/RulesRolls';
import {GmRolls} from '../components/RollDisplay';
import {CampaignDiceMode} from '../components/OneClick';
import {GmRangeRequests,RangeRequestCards} from '../components/Ranges';
import {CombatCard} from '../components/GmCombat';
import {VisionControls} from '../components/Vision';
import {StoryStage} from '../components/StoryStage';
import {TurnPause} from '../components/TurnPause';
import {GuidedMessage} from '../components/GuidedMessage';
import {RecapPanel} from '../components/Recap';
import {ObserverChatArchive} from '../components/ObserverChat';
import {ActiveZones,GmZones,ZonePad,useActiveZones} from '../components/Zones';
import {useMeasureTool,useSharedMeasures} from '../components/Measure';
import {useDrawingTool} from '../components/Drawing';
import type {Zone} from '../components/Zones';
import {Staging,FxSettings,SessionEffects,useStaging} from '../components/Staging';
import {useChoices} from '../hooks/useChoices';
import {useHiddenRolls} from '../hooks/useHiddenRolls';
import {useLoot} from '../hooks/useLoot';
import {useMarket} from '../hooks/useMarket';
import type {Choice} from '../hooks/useChoices';
import {MODES,ORDER,label,op} from '../modes';
import {useNextView} from '../hooks/useNextView';
import type {Table} from '../hooks/useTable';
import {useViewTiming,viewRequested} from '../timings';
import type {Element,Event,Mode,Rect,Snapshot} from '../types';
import {partyCells} from '../effects/cells';

export function GmView({table}:{table:Table}){
  const {game,context,me,session}=table;
  useKeptScroll(keptScope(table));  // ART-8 : position gardée pour cette partie
  const snapshot=game.snapshot!;
  const mode=snapshot.mode||'narration';
  // YVE-543 : après « Terminer le combat », la table propose de revenir au mode d'avant le combat.
  const previousKey=`rpg-table.mode.before-combat.${session}`;
  const previous=useRef<Mode>((()=>{try{const kept=sessionStorage.getItem(previousKey);return kept==='narration'||kept==='exploration'?kept:'exploration';}catch{return 'exploration';}})());
  if(mode!=='combat'&&previous.current!==mode){previous.current=mode;try{sessionStorage.setItem(previousKey,mode);}catch{}}
  useViewTiming(mode,game.transient);
  useNextView(snapshot,session,'gm');
  // H-1/H-2: with an AI GM, the human holding the GM role is the host: same omniscient view, read-only,
  // until they take over as human GM (H-5): the GM tools come back and the console stays to hand back the game.
  const control=useAiControl(table);
  const aiTable=context!.gm_type==='ai';
  const host=aiTable&&control.controller!=='human';
  const audio=usePrivateAudioList(table,!host);
  const send=useCallback((type:string,payload:Record<string,unknown>)=>game.send(type,{operation_id:op(),expected_version:game.snapshot!.version,...payload}),[game]);
  // Carte du monde (lot 1) : un clic du MJ sur une région change la carte de tous les écrans, niveau et fil d'Ariane compris.
  const goTo=useCallback((target:{id:string;level:string},crumbs:{name:string}[])=>{
    const {kind:_k,path:_p,...rest}=game.snapshot!.map;
    send('map.update',{map:{...rest,world_map:target.id,kind:target.level,path:crumbs.map(c=>c.name.slice(0,80))}});
  },[game,send]);
  const move=useCallback((value:any)=>{game.send('token.move',value);},[game.send]);
  // NAS fog painter: hidden areas drawn on the map ({fog:[…]}), on top of the revealed areas below.
  const fogChange=useCallback((value:any)=>{game.send('fog.update',value);},[game.send]);
  const terrainChange=useCallback((value:any)=>{game.send('terrain.update',value);},[game.send]);
  const choices=useChoices(table);
  const mapHandle=useRef<MapElement|null>(null);
  const staging=useStaging(table,choices.names,mapHandle);
  const [placing,setPlacing]=useState(false),[moving,setMoving]=useState<Zone|null>(null);
  // Lot 7 (MV-9), DA lot 4: the GM sees everything; the party's clouds over it, semi-transparent, may be switched off
  // (this screen, kept for this session only).
  const cloudsKey=`rpg-table.vision.clouds.${session}`;
  const [clouds,setCloudsState]=useState(()=>{try{return localStorage.getItem(cloudsKey)!=='0';}catch{return true;}});
  const setClouds=(value:boolean)=>{try{localStorage.setItem(cloudsKey,value?'1':'0');}catch{}setCloudsState(value);};
  const fogged=useMemo(()=>partyCells(snapshot)!==null,[snapshot]);
  const active=useActiveZones(table);
  // CDC Mesure des distances, lot 1 (MD-11): the GM measures anything and may show a measure on the TV.
  useSharedMeasures(table);
  const measure=useMeasureTool(table);
  const draw=useDrawingTool(table,true);  // CDC Dessin et pointeur, lot 0 (DP-7: the GM may keep a drawing private)
  const players=context!.participants.filter(p=>p.role!=='gm').map((p,i)=>({subject:p.subject,label:table.party?.characters.find(c=>c.owner_sub===p.subject)?.name||choices.names[p.character_ref||'']||`Joueur ${i+1}`}));
  const members=[...context!.participants.filter(p=>p.role==='gm').map((p,i)=>({subject:p.subject,role:'gm',label:p.subject===me!.subject?'vous (hôte)':`MJ ${i+1}`})),...players.map(p=>({...p,role:'player'}))];
  const rolls=useHiddenRolls(table);
  const loot=useLoot(table);
  const market=useMarket(table);
  const catalog=useConditionCatalog(table),conditionActions=useConditionActions(table),module=useRulesModule(table);
  const combat=snapshot.phase==='combat';
  const map=<section className="panel map-panel"><div className="section-title"><h2>Carte complète</h2><span className={'phase-tag '+(combat?'combat':'')}>{combat?'⚔ Combat · ':''}Vue MJ · tout est visible</span></div>
    <BattleMap snapshot={snapshot} session={session} subject={me!.subject} role="gm" lang={table.lang} move={move} readonly={host} fog={host?undefined:fogChange} terrain={host?undefined:terrainChange} fx={staging.fx.visual&&!staging.reduced} handle={mapHandle} zones={game.zones}
      conditions={catalog.byId} roundSeconds={catalog.roundSeconds} reveal={host?undefined:conditionActions.reveal} remove={host?undefined:conditionActions.remove} clouds={clouds}
      measures={game.measures} ruler={measure.ruler} onMeasure={measure.onMeasure} drawings={game.drawings} drawTool={draw.drawTool} onDraw={draw.onDraw}/>
    {measure.toolbar}{draw.toolbar}
    {fogged&&<label className="check"><input type="checkbox" checked={clouds} onChange={e=>setClouds(e.target.checked)}/>Nuages des joueurs (ce que voit le groupe)</label>}
    {!host&&<div className="controls"><button className="secondary" onClick={()=>setPlacing(true)}>Placer une zone</button>
      <label className="check"><input type="checkbox" checked={snapshot.map.grid!==false} onChange={e=>send('map.update',{map:{...snapshot.map,grid:e.target.checked}})}/>Carte quadrillée (gabarits aimantés)</label></div>}</section>;
  const feed=<Feed table={table} recipients={players} readonly names={choices.names}/>;
  // YVE-547, lot 3 : ☰ Outils. Le récit (ou la carte) reste monté sous l'outil ouvert : brouillon et position ne se perdent pas.
  const [menuOpen,setMenuOpen]=useState(false),[tool,setTool]=useState<string|null>(null),[shot,setShot]=useState<string>();
  const linked=useTvLinked(table),[recording]=useSessionRecording(table),chat=useVoiceChat(table),weak=voiceFallback(chat);
  const consult=useConsult(table),scenes=useNextScene(table);
  const askRoll=()=>{setMenuOpen(false);setTool('jets');window.scrollTo(0,0);};
  const takeOver=host?async()=>{if(!me||!window.confirm('Reprendre la main en MJ humain ? Le MJ IA est suspendu et les joueurs s’adressent à vous.'))return;
    setMenuOpen(false);try{await api(table.base+'/console/ai/take-over',{method:'POST',body:JSON.stringify({operation_id:crypto.randomUUID()})},me.csrf_token);}catch(err){table.setError((err as Error).message);}}:undefined;
  const report=async()=>{setMenuOpen(false);await new Promise<void>(done=>requestAnimationFrame(()=>requestAnimationFrame(()=>done())));setShot(await captureScreen());setTool('signaler');};
  useEffect(()=>{if(!menuOpen)return;const close=(event:KeyboardEvent)=>{if(event.key==='Escape')setMenuOpen(false);};
    window.addEventListener('keydown',close);return()=>window.removeEventListener('keydown',close);},[menuOpen]);
  const refName=(ref:string)=>table.party?.characters.find(c=>c.ref===ref)?.name||choices.names[ref]||ref.slice(-8);
  const tools:GmTool[]=[
    {id:'tv',group:'Table',label:'Ouvrir l’écran TV',icon:'▭',href:`/sessions/${session}/tv`},
    {id:'screen',group:'Table',label:'Écran de présentation',icon:'▣',href:`/sessions/${session}/screen`},
    {id:'tele',group:'Table',label:'Relier une télé',icon:'⇄',render:()=><><TvLink table={table}/><ScreenConsole table={table}/></>},
    {id:'presentation',group:'Table',label:'Présentation',icon:'◧',render:()=><><PresentationView session={session}/>{!host&&<PresentationConsole session={session} csrf={me!.csrf_token} npcs={choices.choices}/>}</>},
    {id:'ambiance',group:'Table',label:'Pupitre d’ambiance et musique',icon:'♪',render:()=><AmbianceConsole table={table}/>},
    ...(host?[]:[{id:'lieu',group:'Table',label:'Image et ambiance du lieu',icon:'▨',render:()=><Publish table={table}/>} as GmTool]),
    {id:'scenario',group:'Préparation',label:'Scénario',icon:'✎',render:()=><Notes snapshot={snapshot} send={send} readonly={host}/>},
    {id:'prepare',group:'Préparation',label:'Contenu préparé et à venir',icon:'▤',render:()=><><Prepared table={table} readonly={host} offScript={Boolean(snapshot.notes?.off_script)}/><Upcoming table={table} readonly={host}/></>},
    {id:'elements',group:'Préparation',label:'Éléments et lieux',icon:'◇',render:()=><><Elements snapshot={snapshot} send={send} readonly={host}/><Places snapshot={snapshot} send={send} readonly={host}/></>},
    ...(host?[]:[{id:'pions',group:'Préparation',label:'Pions',icon:'♙',render:()=><Tokens table={table} choices={choices}/>} as GmTool]),
    ...(host?[]:[{id:'tables',group:'Préparation',label:'Tables aléatoires',icon:'⚅',render:()=><RandomTablesPanel table={table}/>} as GmTool]),
    {id:'jets',group:'Règles',label:'Jets cachés et demandes de jet',icon:'⚄',render:()=><>{!host&&<SecretRoll table={table}/>}<GmHiddenRolls table={table} rolls={rolls} players={players} host={host}/></>},
    ...(host?[]:[
      {id:'des',group:'Règles',label:'Dés et jets de règles',icon:'⚀',render:()=><><CampaignDiceMode table={table}/><RulesRoll table={table} catalog={catalog} rollers={snapshot.tokens} targets={snapshot.tokens}/><Dice table={table}/></>},
      {id:'etats',group:'Règles',label:'Poser un état',icon:'◆',render:()=><PoseCondition table={table} catalog={catalog} gm/>}] as GmTool[]),
    {id:'carte',group:'Règles',label:'Carte : brouillard, niveau, vision et zones',icon:'▦',render:()=><>{!host&&<><Fog snapshot={snapshot} send={send}/><MapLevel snapshot={snapshot} send={send}/></>}<HiddenZones snapshot={snapshot} send={send} readonly={host}/><VisionControls table={table} readonly={host}/></>},
    {id:'portees',group:'Règles',label:'Demandes d’exception de portée',icon:'⌖',render:()=><GmRangeRequests table={table} readonly={host}/>},
    {id:'temps',group:'Règles',label:'Temps et repos',icon:'⧗',sub:<GameClock table={table} gm/>,render:()=><><RulesPanel table={table} readonly={host} steps={mode!=='narration'}/>{!host&&<TimePanel table={table}/>}</>},
    {id:'butin',group:'Joueurs',label:'Butin',icon:'◈',render:()=><LootPanel table={table} loot={loot} gm nameOf={refName}/>},
    {id:'marche',group:'Joueurs',label:'Marché',icon:'⚖',render:()=><MarketPanel table={table} market={market} gm nameOf={refName}/>},
    ...(host?[]:[
      {id:'prive',group:'Joueurs',label:'Message privé',icon:'✉',render:()=><PrivateMessage table={table} players={players} audio={audio}/>},
      {id:'discussion',group:'Joueurs',label:'Discussion de la partie (dont hors-jeu)',icon:'☷',render:()=><Feed table={table} recipients={players} names={choices.names} title="Discussion de la partie"/>},
      {id:'document',group:'Joueurs',label:'Remettre un document',icon:'▧',render:()=><Feed table={table} recipients={players} names={choices.names} formOnly/>},
      {id:'reveler',group:'Joueurs',label:'Élément caché à révéler',icon:'◉',render:()=><RevealHidden table={table} send={send}/>}] as GmTool[]),
    {id:'memoire',group:'Séance',label:'Mémoire de campagne',icon:'❖',render:()=><CampaignMemory table={table}/>},
    {id:'transcriptions',group:'Séance',label:'Enregistrement et transcriptions',icon:'●',render:()=><><SessionRecordingBar table={table}/><SessionTranscripts table={table}/></>},
    {id:'resume',group:'Séance',label:'Résumé et observateurs',icon:'≡',render:()=><><RecapPanel table={table} events={game.events} canRead={context!.gm_type==='human'} open/><ObserverChatArchive table={table}/></>},
    ...(consult.available&&!host?[{id:'conseil',group:'Séance',label:'Demander conseil',icon:'✧',render:()=><ConsultForm table={table} consult={consult}/>} as GmTool]:[]),
    ...(aiTable?[{id:'hote',group:'Séance',label:'Console de l’hôte et MJ IA',icon:'♜',render:()=><HostConsole table={table} players={players} members={members}/>} as GmTool]:[]),
    {id:'fin',group:'Séance',label:'Terminer la séance',icon:'■',render:()=><section className="panel"><h2>Terminer la séance</h2><EndSession table={table}/></section>},
    {id:'effets',group:'Réglages',label:'Effets visuels',icon:'✦',render:()=><section className="panel"><h2>Effets visuels</h2><FxSettings fx={staging.fx} open><SessionEffects table={table}/></FxSettings></section>},
    {id:'voix',group:'Réglages',label:'Chat vocal',icon:'◉',render:()=><section className="panel voice-screen"><h2>Chat vocal</h2><VoiceChatPanel table={table} chat={chat} hideFallback={tool!=='voix'} refocus={tool}/></section>},
    {id:'signaler',group:'Réglages',label:'Signaler un problème',icon:'⚠',render:()=><section className="panel"><h2>Signaler un problème</h2><ReportProblem table={table} screen={aiTable?'host':'gm'} auto initialCapture={shot}/></section>},
    {id:'changer',group:'Réglages',label:'Changer de partie',icon:'⇄',render:()=><section className="panel"><h2>Changer de partie</h2><GameSwitcher session={session} lang={table.lang} inline/></section>},
  ];
  const open=tools.find(t=>t.id===tool&&t.render);
  const go=(id:string)=>{const next=tools.find(t=>t.id===id);if(id==='signaler'){void report();return;}setMenuOpen(false);if(next?.render){setTool(id);window.scrollTo(0,0);}};
  // Une carte X jouée (anonyme) alerte le MJ jusqu'à ce qu'il l'ait lue ; celles d'avant l'ouverture de l'écran ne comptent pas.
  const xLast=game.events.reduce((m,e)=>e.type==='x_card.played'?Math.max(m,e.seq||0):m,0),[xRead,setXRead]=useState(xLast);
  const xAlert=xLast>xRead;
  const health=game.health,healthDue=Boolean(health&&(health.level!=='green'||(health.notice&&Date.parse(health.notice.ends_at)>Date.now())));
  return <div className={'screen gm mode-'+mode+(host?' host':'')+(staging.fx.visual?' fx':'')+(staging.reduced?' reduced-motion':'')+(combat?' in-combat':'')}>
    <Staging table={table} staging={staging}/>
    {placing&&<ZonePad table={table} caster={null} spells={[]} gm onClose={()=>setPlacing(false)}/>}
    {moving&&<ZonePad table={table} caster={moving.user} spells={moving.spell?[moving.spell]:[]} gm moving={moving} onClose={()=>setMoving(null)}/>}
    <header className="bar gm-bar">
      {open?<button className="menu-button" aria-label="Retour à la table" onClick={()=>setTool(null)}>←</button>
        :<button className="menu-button" aria-label="Outils" aria-haspopup="dialog" aria-expanded={menuOpen} aria-controls="gm-menu" onClick={()=>setMenuOpen(true)}>☰ <span className="menu-word">Outils</span></button>}
      <div className="bar-title"><h1 className="table-name">{context!.name}</h1>{open&&<span className="screen-name">{open.label}</span>}</div>
      <span className={'tv-pill'+(linked?' linked':'')} role="status" data-linked={linked?'yes':'no'}><i aria-hidden="true"/>{linked?'Télé reliée':'Télé non reliée'}</span>
      <div className="mode-switch" role="group" aria-label={host?'Forcer le mode de la table':'Mode de la table'}>{ORDER.map(m=><button key={m} className={'mode-button'+(m===mode?' current':'')} data-mode={m} aria-pressed={m===mode} aria-label={host&&m!==mode?'Forcer : '+MODES[m].label:undefined} title={host?'Forcer ce mode (le MJ IA garde la main ensuite)':undefined} onClick={()=>{if(m===mode)return;viewRequested(m);send('mode.set',{mode:m});}}>{MODES[m].label}</button>)}</div>
      {recording?.state==='on'&&<span className="rec-dot" role="status" aria-label="Enregistrement en cours" title="Enregistrement de la séance en cours"/>}
      <XCard table={table} compact/>
    </header>
    {menuOpen&&<GmMenu name={context!.name||'La partie'} tools={tools} takeOver={takeOver} onOpen={go} onClose={()=>setMenuOpen(false)}/>}
    {open&&<main className="gm-main"><GmToolScreen title={open.label}>{open.render!()}</GmToolScreen></main>}
    <main className="gm-main" hidden={Boolean(open)}>
      <Notice table={table}/>
      <ConnectionLost table={table}/>
      {healthDue&&<HealthLight health={health} lang={table.lang}/>}
      {xAlert&&<p className="x-alert" role="alert">✕ Une carte X a été jouée : la scène doit changer de direction. <button type="button" className="quiet small" onClick={()=>setXRead(xLast)}>Compris</button></p>}
      {aiTable&&<strong className="host-title">{host?'Console de l’hôte · lecture seule':'Console de l’hôte · vous menez la partie'}</strong>}
      {weak&&<VoiceFallback table={table} chat={chat}/>}
      {mode==='combat'&&!host&&<CombatLauncher table={table} previous={previous.current}/>}
      <TurnPause events={game.events} snapshot={game.snapshot} lang={table.lang} host/>
      <RulesAbsent table={table} gm/>
      <GmRolls events={game.events} lang={table.lang} subject={me!.subject} since={snapshot.last_seq} nameOf={subject=>players.find(p=>p.subject===subject)?.label||(subject.startsWith('service/')?'MJ IA':table.lang==='en'?'A player':'Un joueur')}/>
      {aiTable&&<AiIndicator control={control}/>}
      {aiTable&&<HostConsole table={table} players={players} members={members} alerts/>}
      <DueConditions table={table} catalog={catalog} remove={host?undefined:conditionActions.remove}/>
      {mode==='narration'&&<div className="columns gm-narration">
        <div className="column story-column"><RecapPanel table={table} events={game.events} canRead={context!.gm_type==='human'}/>
          <StoryStage events={game.events} scenes={table.publications.filter(item=>item.media?.kind==='scene').map(item=>({...item,payload:item.media}))} base={table.base} visual={staging.fx.visual} card={staging.sceneCard} gm pending={table.pending}/>
          <PendingImages table={table}/>{feed}</div>
        <div className="column"><SceneCard snapshot={snapshot} next={scenes.next} readonly={host} busy={table.busy} onEdit={()=>setTool('scenario')} onNext={()=>scenes.launch()}/>
          <PlayersCard table={table} names={choices.names} audio={audio} chat={chat}/>
          <AdviceCard consult={consult} table={table}/></div>
      </div>}
      {mode==='exploration'&&<div className="columns">
        <div className="column">{snapshot.map.world_map?<WorldMap table={table} base={table.base} lang={table.lang} gm shared={snapshot.map.world_map} snapshot={snapshot} onNavigate={host?undefined:goTo} csrf={host?undefined:table.me?.csrf_token}/>:<><Breadcrumb map={snapshot.map}/>{map}</>}</div>
        <div className="column"><HiddenHere snapshot={snapshot} send={send} readonly={host}/><PlayersCard table={table} names={choices.names} audio={audio} chat={chat}/><LastMessage table={table} players={players}/><GmZones table={table} readonly={host}/><ActiveZones table={table} zones={active.zones} gm readonly={host} onMove={setMoving}/></div>
      </div>}
      {mode==='combat'&&<div className="columns">
        <div className="column">{map}</div>
        <div className="column">{snapshot.combat?<CombatCard table={table} module={module} readonly={host}/>:<PlayersCard table={table} names={choices.names} audio={audio} chat={chat}/>}
          <RangeRequestCards table={table} readonly={host}/><GmZones table={table} readonly={host}/><ActiveZones table={table} zones={active.zones} gm readonly={host} onMove={setMoving}/></div>
      </div>}
    </main>
    {!open&&(host?<p className="gm-composer host-note" role="status">Le MJ IA mène la partie : vous observez. « Reprendre la main » est en tête de ☰ Outils.</p>
      :<GmComposer table={table} players={players} send={send} audio={audio} chat={chat} onAskRoll={askRoll}/>)}
  </div>;
}

type Send=(type:string,payload:Record<string,unknown>)=>boolean;
type Player={subject:string;label:string};

/** Le champ du bas : « À : toute la table / un joueur (privé) », « Raconter… », ⚄ Demander un jet et Publier. Publier à la table
 *  est le récit officiel (sous-titre de la TV) ; à un joueur, c'est un message privé que seul ce joueur reçoit. */
function GmComposer({table,players,send,audio,chat,onAskRoll}:{table:Table;players:Player[];send:Send;audio:Set<string>;chat:VoiceChat;onAskRoll:()=>void}){
  const [to,setTo]=useKept(keptScope(table),'gm.narration.to','',value=>typeof value==='string'),[text,setText]=useKept(keptScope(table),'gm.narration','',value=>typeof value==='string'),[sending,setSending]=useState(false);
  // Un destinataire choisi qui a quitté la partie ne ramène jamais le texte à « toute la table » : Publier reste fermé.
  const gone=Boolean(to)&&!players.some(p=>p.subject===to),target=gone?'':to;
  const publish=async(e:React.FormEvent)=>{e.preventDefault();if(!text.trim()||sending||gone)return;setSending(true);
    try{if(target){if(table.game.send('chat.send',{operation_id:op(),text,to:target}))setText('');}
      else if(await table.mutate('/narrations',{text,visibility:'public',lang:table.lang}))setText('');}
    finally{setSending(false);}};
  return <form className={'gm-composer'+(target?' private-form':'')} aria-label="Raconter" onSubmit={publish}>
    <VoiceMicPill table={table} chat={chat}/>
    <label className="composer-to"><span className="sr-only">À</span><select aria-label="À" value={gone?to:target} onChange={e=>setTo(e.target.value)}>
      <option value="">À : toute la table</option>{gone&&<option value={to}>À : joueur parti (privé)</option>}{players.map(p=><option key={p.subject} value={p.subject}>À : {p.label} (privé){audio.has(p.subject)?' · 🎧 lu à l’oreille':' · texte seul'}</option>)}</select></label>
    <textarea data-written-input rows={1} aria-label="Raconter…" placeholder={target?'Écrire à ce joueur, à lui seul…':'Raconter…'} maxLength={target?2000:16000} required value={text} onChange={e=>setText(e.target.value)}
      onKeyDown={e=>{if(e.key==='Enter'&&!e.shiftKey&&!e.nativeEvent.isComposing){e.preventDefault();e.currentTarget.form?.requestSubmit();}}}/>
    <button type="button" className="secondary" onClick={onAskRoll}>⚄ Demander un jet</button>
    <button className="primary" disabled={table.busy||sending||gone||!text.trim()}>Publier</button>{gone&&<p className="muted small" role="status">Ce joueur a quitté la partie : choisissez un autre destinataire pour publier.</p>}
  </form>;
}

/** ☰ Joueurs : le message privé à un joueur (le même chemin que le sélecteur « À : » du champ), avec son audio. */
function PrivateMessage({table,players,audio}:{table:Table;players:Player[];audio:Set<string>}){
  const [to,setTo]=useState(''),[text,setText]=useKept(keptScope(table),'gm.whisper','',value=>typeof value==='string');
  const whisper=(e:React.FormEvent)=>{e.preventDefault();const recipient=to||players[0]?.subject;if(recipient&&table.game.send('chat.send',{operation_id:op(),text,to:recipient}))setText('');};
  return <section className="panel quickbar" aria-label="Message privé"><h2>Message privé</h2>
    <form className="private-form" onSubmit={whisper}><label>🔒 Message privé<select value={to} onChange={e=>setTo(e.target.value)}>{players.map(p=><option key={p.subject} value={p.subject}>{p.label}{audio.has(p.subject)?' · 🎧 lu à l’oreille':' · texte seul'}</option>)}</select></label><label>Texte<input value={text} maxLength={2000} required onChange={e=>setText(e.target.value)}/></label><button disabled={!players.length||!text.trim()}>Envoyer</button></form></section>;
}

/** ☰ Joueurs : rendre public un élément ou un pion caché (« Caché ici » le fera sur l'écran d'exploration, lot 4). */
function RevealHidden({table,send}:{table:Table;send:Send}){
  const snapshot=table.game.snapshot!;
  const hidden=[...snapshot.elements.filter(e=>e.visibility==='gm').map(e=>({id:e.id,kind:'element',name:label(e.label)})),
    ...snapshot.tokens.filter(t=>t.visibility==='gm').map(t=>({id:t.id,kind:'token',name:label(t.name)}))];
  const [target,setTarget]=useState('');
  const reveal=()=>{const item=hidden.find(h=>h.id===target)||hidden[0];if(!item)return;
    if(item.kind==='element')send('element.update',{element_id:item.id,visibility:'public'});else send('token.update',{token_id:item.id.slice(6),visibility:'public'});setTarget('');};
  return <section className="panel quickbar" aria-label="Élément caché à révéler"><h2>Élément caché à révéler</h2>
    <div className="reveal"><label>Élément caché<select value={target} onChange={e=>setTarget(e.target.value)}>{hidden.length?hidden.map(h=><option key={h.id} value={h.id}>{h.name} ({h.kind==='token'?'pion':'élément'})</option>):<option value="">Rien de caché</option>}</select></label><button className="secondary" disabled={!hidden.length} onClick={reveal}>Révéler</button></div></section>;
}

/** MJ-7: secret roll drawn by the server; the table only sees « Le MJ lance les dés… » (JC-1). */
function SecretRoll({table}:{table:Table}){
  const [expression,setExpression]=useState('1d20'),[reason,setReason]=useState('');
  const roll=(e:React.FormEvent)=>{e.preventDefault();if(table.game.send('hidden_roll.create',{operation_id:op(),kind:'secret',expression,reason,lang:table.lang}))setReason('');};
  return <section className="panel quickbar" aria-label="Jet caché rapide"><form className="hidden-roll" onSubmit={roll}><label>🎲 Jet caché<input value={expression} maxLength={128} required onChange={e=>setExpression(e.target.value)}/></label><label>Raison<input value={reason} maxLength={200} placeholder="Perception passive…" onChange={e=>setReason(e.target.value)}/></label><button className="secondary">Lancer en secret</button></form></section>;
}

/** Scène suivante : la scène qui suit la scène en cours dans le scénario préparé (même catalogue que « Contenu préparé »). */
function useNextScene(table:Table){
  const [catalog,setCatalog]=useState<{current:{scene_id:string}|null;scenes:{id:string;title:string}[]}|null>(null);
  const load=useCallback(()=>api(`${table.base}/scenes?lang=${table.lang}`).then(value=>setCatalog(Array.isArray(value?.scenes)?value:null)).catch(()=>setCatalog(null)),[table.base,table.lang]);
  useEffect(()=>{if(table.ready)load();},[table.ready,load]);
  const last=table.game.events.at(-1);
  useEffect(()=>{if(last&&['scene.stage','scenario.off','scenario.back','narration.published'].includes(last.type))load();},[last,load]);
  const index=catalog?catalog.scenes.findIndex(s=>s.id===catalog.current?.scene_id):-1;
  const next=catalog&&catalog.scenes[index+1]?catalog.scenes[index+1]:null;
  return {next,launch:async()=>{if(next&&await table.mutate(`/scenes/${next.id.replace('scene/','')}/launch`,{lang:table.lang}))load();}};
}

/** Narration, à droite : la scène en cours en lecture, « Modifier » ouvre le formulaire Scénario complet. */
function SceneCard({snapshot,next,readonly,busy,onEdit,onNext}:{snapshot:Snapshot;next:{id:string;title:string}|null;readonly:boolean;busy:boolean;onEdit:()=>void;onNext:()=>void}){
  const notes=snapshot.notes||{scenario:'',next_step:'',goal:'',current_scene:''};
  return <section className="panel scene-current" aria-label="Scène en cours"><h2>Scène en cours</h2>
    <p className="scene-now">{notes.current_scene||snapshot.scene.title||'—'}</p>
    {(notes.next_step||notes.goal)&&<p className="muted small">{notes.next_step&&<>Ensuite : {notes.next_step}</>}{notes.next_step&&notes.goal&&' · '}{notes.goal&&<>But : {notes.goal}</>}</p>}
    {!readonly&&<div className="controls"><button className="secondary" onClick={onEdit}>Modifier</button>
      {next&&<button className="primary" disabled={busy} onClick={onNext}>Scène suivante : {next.title}</button>}</div>}
  </section>;
}

/** Narration, à droite : les joueurs avec leurs PV, et leur voix (audio privé déclaré, chat vocal). */
function PlayersCard({table,names,audio,chat}:{table:Table;names:Record<string,string>;audio:Set<string>;chat:VoiceChat}){
  const characters=(table.party?.characters||[]).filter(c=>!c.unavailable&&c.owner_sub);
  const inCall=new Set(chat.peers.map(p=>p.subject));
  return <section className="panel players-card" aria-label="Joueurs"><h2>Joueurs</h2>
    {characters.length?<ul className="list">{characters.map(c=><li key={c.ref}><span>{c.name||names[c.ref]||'Joueur'}</span>
      <small>PV {c.hp?.current??'?'}{c.hp?.temp?` (+${c.hp.temp})`:''} / {c.hp?.max??'?'}{c.conditions?.length?' · '+c.conditions.map(x=>x.split('/').at(-1)).join(', '):''}{audio.has(c.owner_sub!)?' · 🎧':''}{inCall.has(c.owner_sub!)?' · ♫':''}</small></li>)}</ul>
      :<p className="muted small">Les fiches du groupe se chargent…</p>}
  </section>;
}

function Notes({snapshot,send,readonly=false}:{snapshot:Snapshot;send:(type:string,payload:Record<string,unknown>)=>boolean;readonly?:boolean}){
  const notes={scenario:'',next_step:'',goal:'',current_scene:'',off_script:false,...snapshot.notes};
  const [draft,setDraft]=useState({...notes,title:snapshot.scene.title});
  useEffect(()=>{setDraft({...notes,title:snapshot.scene.title});},[snapshot.notes?.scenario,snapshot.notes?.next_step,snapshot.notes?.goal,snapshot.notes?.current_scene,snapshot.scene.title]);
  // PS-18: the human GM declares "hors scénario" in one click; the prepared-content panel then lists unused elements (PS-15).
  const title=<div className="section-title"><h2>Scénario</h2><span>Privé MJ</span>
    {!readonly&&<button className={'off-script '+(notes.off_script?'on':'secondary')} aria-pressed={notes.off_script} onClick={()=>send('notes.update',{notes:{...notes,off_script:!notes.off_script}})}>{notes.off_script?'Retour au scénario':'Hors scénario'}</button>}</div>;
  const offScript=notes.off_script&&<p className="advice off-script-note" role="status"><strong>Hors scénario</strong> · les joueurs sont sortis du scénario prévu. Les éléments inutilisés de l’univers sont proposés dans le contenu préparé.</p>;
  const field=(key:keyof typeof draft)=>(e:React.ChangeEvent<HTMLInputElement|HTMLTextAreaElement>)=>setDraft({...draft,[key]:e.target.value});
  if(readonly)return <section className="panel">{title}{offScript}
    <dl className="notes"><dt>Lieu affiché</dt><dd>{snapshot.scene.title||'—'}</dd><dt>Scène en cours</dt><dd>{notes.current_scene||'—'}</dd><dt>Scénario</dt><dd>{notes.scenario||'—'}</dd><dt>Prochaine étape</dt><dd>{notes.next_step||'—'}</dd><dt>But du groupe</dt><dd>{notes.goal||'—'}</dd></dl></section>;
  return <section className="panel">{title}{offScript}
    <form onSubmit={e=>{e.preventDefault();send('notes.update',{notes:{scenario:draft.scenario,next_step:draft.next_step,goal:draft.goal,current_scene:draft.current_scene,off_script:notes.off_script},scene:{title:draft.title}});}}>
      <label>Scène en cours<input value={draft.current_scene} maxLength={2000} onChange={field('current_scene')}/></label>
      <label>Lieu affiché à la table<input value={draft.title} maxLength={200} onChange={field('title')}/></label>
      <label>Scénario<textarea rows={4} maxLength={4000} value={draft.scenario} onChange={field('scenario')}/></label>
      <label>Prochaine étape<textarea rows={2} maxLength={2000} value={draft.next_step} onChange={field('next_step')}/></label>
      <label>But du groupe<textarea rows={2} maxLength={2000} value={draft.goal} onChange={field('goal')}/></label>
      <button className="secondary">Enregistrer</button>
    </form></section>;
}

/** Conseil privé du MJ IA (Narrateur, Arbitre, Scène) : demandé depuis ☰ « Demander conseil », la réponse arrive en carte violette à droite. */
function useConsult(table:Table){
  const {context}=table;
  const [advice,setAdvice]=useState(''),[kind,setKind]=useState('narrator'),[pending,setPending]=useState<string|null>(null),[advisory,setAdvisory]=useState(''),[suggested,setSuggested]=useState<string|null>(null);
  useEffect(()=>{if(!pending)return;let stopped=false;const poll=async()=>{try{const result=await api(table.base+'/actions/'+pending);if(stopped)return;if(['completed','failed','cancelled','indeterminate','uncertain'].includes(result.status)){setPending(null);const value=result.result||{};const music=value.suggestion?.music;setSuggested(typeof music==='string'&&AMBIANCE_LABELS[music]?music:null);setAdvisory(value.narrative||value.text||value.summary||value.message||(value.suggestion?[value.suggestion.ambiance,value.suggestion.gm_tip].filter(Boolean).join('\n\n'):'')||'Consultation terminée.');}}catch{if(!stopped)setPending(null);}};const timer=setInterval(poll,1000);poll();return()=>{stopped=true;clearInterval(timer);};},[pending,table.base]);
  return {available:context!.gm_type==='human',advice,setAdvice,kind,setKind,pending,setPending,advisory,suggested,setSuggested};
}
type Consult=ReturnType<typeof useConsult>;

function ConsultForm({table,consult}:{table:Table;consult:Consult}){
  const {context}=table;
  const link=async()=>{await table.mutate(context!.agents_pending?'/agent-session/reconcile':'/agent-session',context!.agents_pending?{}:{lang:table.lang});await table.refresh().catch(()=>{});};
  return <section className="panel"><h2>Demander conseil</h2>
    {!context!.agents_ready?<button className="secondary" disabled={table.busy} onClick={link}>{context!.agents_pending?'Reprendre la liaison des agents':'Relier les agents pour les conseils'}</button>:
    <form className="private-form" onSubmit={async e=>{e.preventDefault();const result=await table.mutate('/consult/'+consult.kind,{text:consult.advice,lang:table.lang,...(consult.kind==='arbiter'?{character_ref:context!.participants.find(p=>p.character_ref)?.character_ref}:{})});if(result)consult.setPending(result.action_id.replace('action/',''));}}>
      <label>Conseil privé<select value={consult.kind} onChange={e=>consult.setKind(e.target.value)}><option value="narrator">Narrateur</option><option value="arbiter">Arbitre</option><option value="scene">Scène</option></select></label>
      <label>Votre question<textarea rows={2} maxLength={2000} required value={consult.advice} onChange={e=>consult.setAdvice(e.target.value)}/></label><button className="secondary" disabled={table.busy||Boolean(consult.pending)}>Demander</button></form>}
    {consult.pending&&<p role="status">Le conseil se prépare…</p>}
    <p className="muted small">La réponse arrive en carte violette à droite de l’écran de narration.</p>
  </section>;
}

function AdviceCard({consult,table}:{consult:Consult;table:Table}){
  if(!consult.pending&&!consult.advisory)return null;
  return <section className="panel advice-card" aria-label="Conseil du MJ IA">{consult.pending&&<p role="status">Le conseil se prépare…</p>}
    {consult.advisory&&<aside className="advice"><strong>Conseil privé · aucune application automatique</strong><p>{consult.advisory}</p>
      {/* Pupitre d'ambiance, lot 2 : devant un MJ humain, le MJ IA suggère l'ambiance ; le MJ décide. */}
      {consult.suggested&&<p>Ambiance suggérée : ♪ {AMBIANCE_LABELS[consult.suggested]} <button className="secondary small" disabled={!table.game.snapshot} onClick={()=>{if(table.game.send('ambiance.audio',{operation_id:op(),expected_version:table.game.snapshot!.version,ambiance:consult.suggested}))consult.setSuggested(null);}}>Appliquer l’ambiance suggérée</button></p>}</aside>}
  </section>;
}

function Fog({snapshot,send}:{snapshot:Snapshot;send:(type:string,payload:Record<string,unknown>)=>boolean}){
  const {width,height}=snapshot.map,fog=snapshot.fog;
  const [zone,setZone]=useState<Rect>({x:0,y:0,w:3,h:3});
  const clip=(r:Rect):Rect|null=>{const x=Math.max(0,Math.min(width-1,r.x)),y=Math.max(0,Math.min(height-1,r.y));return {x,y,w:Math.max(1,Math.min(width-x,r.w-(x-r.x))),h:Math.max(1,Math.min(height-y,r.h-(y-r.y)))};};
  const reveal=(rects:Rect[])=>send('fog.update',{revealed:[...fog.revealed,...rects.map(clip).filter(Boolean)].slice(-256)});
  const around=()=>reveal(snapshot.tokens.filter(t=>t.source_ref.startsWith('characters:')).map(t=>({x:t.x-3,y:t.y-3,w:t.size+6,h:t.size+6})));
  const num=(key:keyof Rect)=>(e:React.ChangeEvent<HTMLInputElement>)=>setZone({...zone,[key]:Number(e.target.value)});
  return <section className="panel"><div className="section-title"><h2>Brouillard de guerre</h2><span>{fog.enabled?'Actif pour les joueurs':'Désactivé'}</span></div>
    <label className="check"><input type="checkbox" checked={fog.enabled} onChange={e=>send('fog.update',{enabled:e.target.checked})}/>Masquer aux joueurs et à la TV ce qui n’est pas révélé</label>
    <div className="fields four"><label>Colonne<input type="number" min={0} max={width-1} value={zone.x} onChange={num('x')}/></label><label>Ligne<input type="number" min={0} max={height-1} value={zone.y} onChange={num('y')}/></label><label>Largeur<input type="number" min={1} max={width} value={zone.w} onChange={num('w')}/></label><label>Hauteur<input type="number" min={1} max={height} value={zone.h} onChange={num('h')}/></label></div>
    <div className="controls"><button className="secondary" onClick={()=>reveal([zone])}>Révéler la zone</button><button className="secondary" onClick={around}>Révéler autour du groupe</button><button className="quiet" onClick={()=>send('fog.update',{revealed:[]})}>Tout recouvrir</button></div>
    <p className="muted small">Sur la carte, « Cacher une zone » trace des zones toujours cachées, même brouillard désactivé{(fog.hidden||[]).length?` (${fog.hidden!.length} en place)`:''}.</p>
    {fog.revealed.length>0&&<ul className="list">{fog.revealed.map((r,i)=><li key={i}><span>Zone {r.x},{r.y} · {r.w}×{r.h}</span><button className="quiet small" onClick={()=>send('fog.update',{revealed:fog.revealed.filter((_,j)=>j!==i)})}>Recouvrir</button></li>)}</ul>}
  </section>;
}

const KINDS:[Element['kind'],string][]=[['clue','Indice'],['item','Objet'],['trap','Piège'],['door','Passage'],['place','Lieu'],['note','Note']];

function Elements({snapshot,send,readonly=false}:{snapshot:Snapshot;send:(type:string,payload:Record<string,unknown>)=>boolean;readonly?:boolean}){
  const [kind,setKind]=useState<Element['kind']>('clue'),[name,setName]=useState(''),[detail,setDetail]=useState(''),[x,setX]=useState(''),[y,setY]=useState('');
  const create=(e:React.FormEvent)=>{e.preventDefault();const placed=x!==''&&y!=='';if(send('element.create',{kind,label:{fr:name},detail,visibility:'gm',...(placed?{x:Number(x),y:Number(y)}:{})})){setName('');setDetail('');}};
  const order=[...snapshot.elements].sort((a,b)=>Number(b.kind==='trap')-Number(a.kind==='trap'));
  return <section className="panel"><h2>Éléments préparés</h2>
    {order.length?<ul className="list">{order.map(e=><li key={e.id} className={e.visibility==='gm'?'hidden':''}><span>{label(e.label)} <small>{KINDS.find(k=>k[0]===e.kind)?.[1]}{e.x!=null?` · ${e.x},${e.y}`:''}{e.visibility==='gm'?' · caché':' · révélé'}</small></span>
      {!readonly&&<span className="row"><button className="secondary small" onClick={()=>send('element.update',{element_id:e.id,visibility:e.visibility==='gm'?'public':'gm'})}>{e.visibility==='gm'?'Révéler':'Recacher'}</button><button className="quiet small" aria-label={'Supprimer '+label(e.label)} onClick={()=>send('element.delete',{element_id:e.id})}>✕</button></span>}</li>)}</ul>:<p className="muted">Aucun élément préparé.</p>}
    {!readonly&&<form onSubmit={create}><div className="fields"><label>Type<select value={kind} onChange={e=>setKind(e.target.value as Element['kind'])}>{KINDS.map(([k,n])=><option key={k} value={k}>{n}</option>)}</select></label><label>Nom<input required maxLength={200} value={name} onChange={e=>setName(e.target.value)}/></label></div>
      <label>Détail révélé aux joueurs<input maxLength={1000} value={detail} onChange={e=>setDetail(e.target.value)}/></label>
      <div className="fields"><label>Colonne (option)<input type="number" min={0} max={snapshot.map.width-1} value={x} onChange={e=>setX(e.target.value)}/></label><label>Ligne (option)<input type="number" min={0} max={snapshot.map.height-1} value={y} onChange={e=>setY(e.target.value)}/></label></div>
      <button className="secondary">Ajouter (caché)</button></form>}
  </section>;
}

/** Zones cachées et terrain difficile tracés sur la carte : la liste, pour les révéler, les retirer ou les relire (☰ Règles). */
function HiddenZones({snapshot,send,readonly=false}:{snapshot:Snapshot;send:(type:string,payload:Record<string,unknown>)=>boolean;readonly?:boolean}){
  const zones=snapshot.fog.hidden||[];
  const terrain=snapshot.difficult_terrain?.zones||[];
  return <section className="panel">
    <h2>Zones cachées</h2>
    {zones.length?<ul className="list">{zones.map((r,i)=><li key={i} className="hidden"><span>Zone cachée <small>{r.x},{r.y} · {r.w}×{r.h}</small></span>
      {!readonly&&<button className="secondary small" onClick={()=>send('fog.update',{fog:zones.filter((_,j)=>j!==i)})}>Révéler</button>}</li>)}</ul>
      :<p className="muted small">Aucune zone cachée. Sur la carte, « Cacher une zone » en trace une.</p>}
    <h2>Terrain difficile</h2>
    {terrain.length?<ul className="list">{terrain.map((z,i)=><li key={z.id}><span>Terrain difficile {i+1} <small>compte double, ou selon la règle maison</small></span>
      {!readonly&&<button className="secondary small" onClick={()=>send('terrain.update',{difficult_terrain:terrain.filter(o=>o.id!==z.id)})}>Retirer</button>}</li>)}</ul>
      :<p className="muted small">Aucun terrain difficile. Sur la carte, « Terrain difficile » trace une zone de boue ou d’éboulis.</p>}
  </section>;
}

/** MJ-7: places the party has not visited yet (GM bookkeeping, never sent to players). */
function Places({snapshot,send,readonly=false}:{snapshot:Snapshot;send:(type:string,payload:Record<string,unknown>)=>boolean;readonly?:boolean}){
  const places=snapshot.elements.filter(e=>e.kind==='place');
  const left=places.filter(e=>!e.visited);
  return <section className="panel"><div className="section-title"><h2>Lieux non visités</h2><span>{places.length?`${places.length-left.length} / ${places.length} visités`:''}</span></div>
    {left.length?<ul className="list">{left.map(e=><li key={e.id} className={e.visibility==='gm'?'hidden':''}><span>{label(e.label)} <small>{e.x!=null?`${e.x},${e.y} · `:''}{e.visibility==='gm'?'caché':'révélé'}</small></span>
      {!readonly&&<span className="row">{e.visibility==='gm'&&<button className="secondary small" onClick={()=>send('element.update',{element_id:e.id,visibility:'public'})}>Révéler</button>}<button className="quiet small" onClick={()=>send('element.update',{element_id:e.id,visited:true})}>Visité</button></span>}</li>)}</ul>
      :<p className="muted small">{places.length?'Le groupe a visité tous les lieux préparés.':'Aucun lieu préparé : ajoutez un élément de type « Lieu ».'}</p>}
    {!readonly&&places.length>left.length&&<details><summary className="small">Lieux visités</summary><ul className="list">{places.filter(e=>e.visited).map(e=><li key={e.id}><span>{label(e.label)}</span>
      <button className="quiet small" onClick={()=>send('element.update',{element_id:e.id,visited:false})}>Pas visité</button></li>)}</ul></details>}
  </section>;
}

/** Exploration, à droite : tout ce que les joueurs ne voient pas encore, un bouton « Révéler » chacun. Ajouter un élément ou un pion
 *  se fait dans ☰ Préparation. Les lieux révélés mais pas visités, et « Recacher », restent dans ☰ Préparation › Éléments et lieux. */
function HiddenHere({snapshot,send,readonly=false}:{snapshot:Snapshot;send:Send;readonly?:boolean}){
  const kinds:Record<string,string>={clue:'indice',item:'objet',trap:'piège',door:'passage',place:'lieu non visité',note:'note'};
  const items=[
    ...snapshot.elements.filter(e=>e.visibility==='gm'&&!(e.kind==='place'&&e.visited)).sort((a,b)=>Number(b.kind==='trap')-Number(a.kind==='trap'))
      .map(e=>({key:e.id,name:label(e.label),kind:kinds[e.kind]||'élément',reveal:()=>send('element.update',{element_id:e.id,visibility:'public'})})),
    ...snapshot.tokens.filter(t=>t.visibility==='gm').map(t=>({key:t.id,name:label(t.name),kind:'pion',
      reveal:()=>send('token.update',{token_id:t.id.slice(6),visibility:'public'})})),
    ...(snapshot.fog.hidden||[]).map((r,i)=>({key:'zone-'+i,name:`Zone ${r.x},${r.y} · ${r.w}×${r.h}`,kind:'zone cachée',
      reveal:()=>send('fog.update',{fog:(snapshot.fog.hidden||[]).filter((_,j)=>j!==i)})}))];
  return <section className="panel hidden-here" aria-label="Caché ici"><h2>Caché ici</h2>
    {items.length?<ul className="list">{items.map(item=><li key={item.key}><span>{item.name} <small>· {item.kind}</small></span>
      {!readonly&&<button type="button" className="secondary small" aria-label={`Révéler ${item.name}`} onClick={item.reveal}>Révéler</button>}</li>)}</ul>
      :<p className="muted small">Rien de caché pour le moment.</p>}
    {!readonly&&<p className="muted small">+ Ajouter un élément ou un pion : <strong>☰ Outils › Préparation</strong></p>}
  </section>;
}

/** Exploration, à droite : le dernier message d'un joueur à la table (relu au chargement, puis en direct). */
function LastMessage({table,players}:{table:Table;players:Player[]}){
  const [loaded,setLoaded]=useState<Event|null>(null);
  useEffect(()=>{if(!table.ready)return;let live=true;
    api(table.base+'/chat?channel=adventure').then(page=>{if(live)setLoaded([...(page?.items||[])].reverse().find((e:Event)=>e.type==='chat.message'&&e.payload?.actor_sub&&!e.payload.actor_sub.startsWith('service/'))||null);}).catch(()=>{});
    return()=>{live=false;};},[table.ready,table.base]);
  const fresh=[...table.game.events].reverse().find(e=>e.type==='chat.message'&&e.payload?.channel!=='ooc'&&e.payload?.actor_sub&&!e.payload.actor_sub.startsWith('service/')&&e.payload.actor_sub!==table.me?.subject);
  const last=fresh||loaded,who=last?players.find(p=>p.subject===last.payload.actor_sub)?.label:undefined;
  return <section className="panel last-message" aria-label="Dernier message"><h2>Dernier message</h2>
    {last?<p className="small"><strong>{who||'Un joueur'} :</strong> {last.payload.text}{last.payload.to?' (privé)':''}</p>:<p className="muted small">Aucun message des joueurs pour l’instant.</p>}</section>;
}

function Tokens({table,choices}:{table:Table;choices:ReturnType<typeof useChoices>}){
  const snapshot=table.game.snapshot!,context=table.context!;
  const [source,setSource]=useState(''),[name,setName]=useState(''),[x,setX]=useState(1),[y,setY]=useState(1),[secret,setSecret]=useState(true),[known,setKnown]=useState(false);
  const pick=(value:string)=>{setSource(value);const choice=choices.choices.find((c:Choice)=>c.ref===value);if(choice)setName(choice.label);};
  return <section className="panel"><h2>Pions</h2>
    <ul className="list">{snapshot.tokens.map(t=>{const update=(change:Record<string,unknown>)=>table.game.send('token.update',{operation_id:op(),expected_version:snapshot.version,token_id:t.id.slice(6),...change});
      const unknown=t.identified===false&&!t.source_ref.startsWith('characters:');
      return <li key={t.id} className={t.visibility==='gm'?'hidden':''}><span>{label(t.name)} <small>{t.x},{t.y}{t.altitude_m?` · ${t.altitude_m.toLocaleString('fr')} m`:''}{t.visibility==='gm'?' · caché':''}{unknown?' · silhouette (non identifié)':''}</small></span>
        <button className="secondary small" onClick={()=>update({visibility:t.visibility==='gm'?'public':'gm'})}>{t.visibility==='gm'?'Révéler':'Cacher'}</button>
        {!t.source_ref.startsWith('characters:')&&<button className="secondary small" aria-pressed={!unknown} onClick={()=>update({identified:unknown})}>{unknown?'Identifier':'Masquer l’identité'}</button>}
        {unknown&&<small className="muted">Les joueurs voient « Créature inconnue » : identifiez-la pour leur révéler son nom</small>}
        <label className="small">Altitude (m)<input key={`${t.id}:${t.altitude_m||0}`} type="number" step={1.5} min={-10000} max={10000} defaultValue={t.altitude_m||0}
          title="Corriger l’altitude du pion, sans règle de déplacement (0 = au sol)"
          onKeyDown={e=>{if(e.key==='Enter'){e.preventDefault();e.currentTarget.blur();}}}
          onBlur={e=>{const value=Number(e.currentTarget.value);if(e.currentTarget.value!==''&&Number.isFinite(value)&&value!==(t.altitude_m||0))update({altitude_m:value});}}/></label>
        {snapshot.vision&&<button className="secondary small" aria-pressed={Boolean(t.through_walls)} title="Laisser ce pion traverser les murs (passe-muraille, forme gazeuse)" onClick={()=>update({through_walls:!t.through_walls})}>Passe-muraille</button>}
        <RemoveToken table={table} token={t}/></li>;})}</ul>
    <RefusalNote table={table} types={['token.delete']}/>
    <form onSubmit={async e=>{e.preventDefault();await table.mutate('/tokens',{expected_version:snapshot.version,source_ref:source||choices.choices[0]?.ref||context.participants.find(p=>p.character_ref)?.character_ref,name:{fr:name||choices.choices.find(c=>c.ref===source)?.label||choices.choices[0]?.label||''},x,y,visibility:secret?'gm':'public',...(known?{identified:true}:{})});}}>
      <label>Personnage ou créature<select value={choices.choices.some(c=>c.ref===source)?source:''} onChange={e=>pick(e.target.value)}><option value="">Choisir…</option>{choices.choices.map(c=><option key={c.ref} value={c.ref}>{c.label}{c.kind==='npc'?' · PNJ':''}</option>)}</select></label>
      {choices.error&&<p role="alert">Les personnages et créatures sont indisponibles.</p>}
      <div className="controls"><button type="button" className="quiet small" onClick={()=>{setSource('');setName('');void choices.load();}}>Actualiser les choix</button>{choices.more!==null&&<button type="button" className="quiet small" onClick={()=>void choices.load(choices.more!)}>Afficher davantage de créatures</button>}</div>
      <div className="fields"><label>Source<input list="token-sources" value={source} onChange={e=>pick(e.target.value)} placeholder="codex:npc/…"/></label><label>Nom<input required maxLength={200} value={name} onChange={e=>setName(e.target.value)}/></label></div>
      <datalist id="token-sources">{[...new Set([...choices.choices.map(c=>c.ref),...context.participants.filter(p=>p.character_ref).map(p=>p.character_ref!)])].map(ref=><option key={ref} value={ref}>{choices.names[ref]||''}</option>)}</datalist>
      <div className="fields"><label>Colonne<input type="number" min={0} max={snapshot.map.width-1} value={x} onChange={e=>setX(Number(e.target.value))}/></label><label>Ligne<input type="number" min={0} max={snapshot.map.height-1} value={y} onChange={e=>setY(Number(e.target.value))}/></label></div>
      <label className="check"><input type="checkbox" checked={secret} onChange={e=>setSecret(e.target.checked)}/>Caché aux joueurs</label>
      <label className="check"><input type="checkbox" checked={known} onChange={e=>setKnown(e.target.checked)}/>Déjà connu du groupe (nom et portrait visibles)</label><button className="secondary" disabled={table.busy}>Ajouter le pion</button></form>
  </section>;
}

/** Messages guidés, lot 2 (ME-5) : image de scène encore attendue ; l'hôte relance ou continue sans elle. */
function PendingImages({table}:{table:Table}){
  const waiting=table.pending.filter(item=>item.kind==='scene');
  const act=async(id:string,action:'retry'|'drop')=>{if(await table.mutate(`/media/pending/${id.split('/')[1]}/${action}`,{}))table.loadMedia();};
  return <>{waiting.map(item=><GuidedMessage key={item.pending_id} id="image_pending" lang={table.lang} host busy={table.busy}
    actions={{retry:()=>act(item.pending_id,'retry'),without_image:()=>act(item.pending_id,'drop')}}/>)}</>;
}

function Publish({table}:{table:Table}){
  const [asset,setAsset]=useState(''),[kind,setKind]=useState('scene');
  // Une image de scène peut être diffusée par son job rpg-media (media:job/…) : remplacement d'abord, vraie image ensuite.
  const job=kind==='scene'&&asset.startsWith('media:job/');
  return <section className="panel"><h2>Image et ambiance du lieu</h2><p className="muted small">Asset déjà révélé dans media : image de scène (PNG/JPEG) ou ambiance MP3, diffusés sur la TV. Une image de scène encore en préparation se diffuse par son job (media:job/…).</p>
    <form onSubmit={async e=>{e.preventDefault();if(await table.mutate('/media',job?{job_ref:asset,kind,visibility:'public'}:{asset_ref:'media:asset/'+asset.replace(/^media:asset\//,''),kind,visibility:'public'}))setAsset('');}}>
      <div className="fields"><label>Type<select value={kind} onChange={e=>setKind(e.target.value)}><option value="scene">Image de scène</option><option value="ambience">Ambiance sonore</option></select></label><label>Asset<input required value={asset} onChange={e=>setAsset(e.target.value)} placeholder="UUID de l’asset"/></label></div>
      <button className="secondary" disabled={table.busy}>Diffuser</button></form></section>;
}

function Dice({table}:{table:Table}){
  const [expression,setExpression]=useState('1d20'),[reason,setReason]=useState(''),[secret,setSecret]=useState(true);
  return <section className="panel"><h2>Dés</h2><form onSubmit={e=>{e.preventDefault();
    // JC-7: the public roll stays; a secret one goes through the hidden-roll journal (JC-1, JC-6).
    if(secret)table.game.send('hidden_roll.create',{operation_id:op(),kind:'secret',expression,reason,lang:table.lang});
    else table.game.send('roll.request',{operation_id:op(),expression,reason,visibility:'public',lang:table.lang});}}>
    <div className="fields"><label>Dé courant<select value={['1d4','1d6','1d8','1d10','1d12','1d20','1d100'].includes(expression)?expression:''} onChange={e=>{if(e.target.value)setExpression(e.target.value);}}><option value="">Expression personnalisée</option>{[4,6,8,10,12,20,100].map(sides=><option key={sides} value={'1d'+sides}>Dé à {sides} faces</option>)}</select></label><label>Expression<input value={expression} maxLength={128} required onChange={e=>setExpression(e.target.value)}/></label><label>Raison<input value={reason} maxLength={200} onChange={e=>setReason(e.target.value)}/></label></div>
    <label className="check"><input type="checkbox" checked={secret} onChange={e=>setSecret(e.target.checked)}/>Jet secret</label><button className="secondary">Lancer</button></form></section>;
}

/** GM tablet: which players declared a private audio (their whispers are read in their ear, otherwise text only). */
function usePrivateAudioList(table:Table,enabled:boolean){
  const [subjects,setSubjects]=useState<Set<string>>(new Set());
  useEffect(()=>{
    if(!enabled)return;
    let active=true;
    const load=()=>api(table.base+'/private-audio').then(value=>{if(active)setSubjects(new Set(value.subjects));}).catch(()=>{});
    load();const timer=setInterval(()=>{if(document.visibilityState==='visible')load();},20000);
    return()=>{active=false;clearInterval(timer);};
  },[enabled,table.base]);
  return subjects;
}
