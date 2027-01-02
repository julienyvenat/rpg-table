/** Phone-first player screen (390 px): no big map, one mode at a time, chosen by the GM.
 *  YVE-552 (écrans simplifiés, lot 1) : le récit est l'écran, avec en bas le champ « Que fais-tu ? » et un seul bouton doré ;
 *  tout le reste est dans le menu ☰ ou arrive dans le récit sous forme de carte. Trois éléments en haut : ☰, la partie, la carte X. */
import {HealthLight} from '../components/HealthLight';
import {VoiceChatPanel,VoiceFallback,VoiceMicPill,useVoiceChat,voiceFallback} from '../components/VoiceChat';
import {SessionRecordingBar} from '../components/SessionRecording';
import {useEffect,useRef,useState} from 'react';
import type {ReactNode} from 'react';
import {GameClock} from '../components/RulesPanel';
import {Concentration,ConditionList,PoseCondition,useConditionCatalog} from '../components/Conditions';
import {RulesRoll} from '../components/RulesRolls';
import {SheetRolls} from '../components/OneClick';
import {CombatCards} from '../components/TurnCard';
import type {Catalog} from '../components/Conditions';
import {Feed,HpBar,ModePill,ConnectionLost,Notice,RulesAbsent} from '../components/Common';
import {api} from '../api';
import {AiIndicator,useAiControl} from '../components/HostConsole';
import {HostStandIn} from '../components/HostStandIn';
import {ReportProblem} from '../components/ReportProblem';
import {captureScreen} from '../bugReport';
import {GmSilence,GuidedMessage} from '../components/GuidedMessage';
import {AiProviderLine,useAiProvider} from '../components/AiProvider';
import {TableRolls} from '../components/HiddenRolls';
import {LootPanel} from '../components/Loot';
import {MarketPanel} from '../components/Market';
import {NotebookNotice,NotebookPanel,useNotebookNotice} from '../components/Notebook';
import {PresentationView} from '../components/PresentationView';
import {StoryStage} from '../components/StoryStage';
import {TurnPause} from '../components/TurnPause';
import {RecapPanel} from '../components/Recap';
import {ObserverChatArchive} from '../components/ObserverChat';
import {WaitingLine} from '../components/PreparedScenes';
import {ActiveZones,MapScreen,ZonePad,useActiveZones,zoneName} from '../components/Zones';
import {useSharedMeasures} from '../components/Measure';
import type {Zone} from '../components/Zones';
import {Staging,FxSettings,useStaging} from '../components/Staging';
import type {MapElement} from '../components/BattleMap';
import {Tutorial,useHelpTips} from '../components/HelpTips';
import {useAiAction} from '../hooks/useAiAction';
import {useChoices} from '../hooks/useChoices';
import {useHiddenRolls} from '../hooks/useHiddenRolls';
import {useLoot} from '../hooks/useLoot';
import {useMarket} from '../hooks/useMarket';
import {useVoice} from '../hooks/useVoice';
import {RemoteSound} from '../components/Ambiance';
import {GameSwitcher,TurnInOtherGame} from '../components/GameSwitcher';
import {useDirectSend} from '../components/Dictation';
import {keptScope,useKept,useKeptScroll} from '../hooks/useKept';
import {Correct,XCard} from '../components/TableGuard';
import {label,op,pretty,resourceLabel} from '../modes';
import type {Table} from '../hooks/useTable';
import {useViewTiming} from '../timings';
import type {Character,Element,Snapshot,Token} from '../types';
import {metres,shown} from '../components/TurnEconomy';

/** `recit` est l'écran ; les autres s'ouvrent depuis ☰. */
type Screen='recit'|'fiche'|'inventaire'|'zones'|'decouvertes'|'carnet'|'resume'|'voice'|'corriger'|'reglages'|'signaler'|'changer'|'apropos';
const SCREENS:Screen[]=['recit','fiche','inventaire','zones','decouvertes','carnet','resume','voice','corriger','reglages','signaler','changer','apropos'];
const TITLES:Record<Exclude<Screen,'recit'>,string>={fiche:'Ma fiche',inventaire:'Inventaire',zones:'Sorts et zones',decouvertes:'Découvertes et lore',carnet:'Carnet',
  resume:'Résumé de la séance',voice:'Chat vocal',corriger:'Corriger le MJ',reglages:'Réglages',signaler:'Signaler un problème',changer:'Changer de partie',apropos:'À propos de cette partie'};
const QUICK:[string,string,string][]=[['◎ Observer','J’observe attentivement les environs.',''],['⌕ Fouiller','Je fouille les lieux.',''],['➜ Aller vers…','','Je me déplace vers '],['❝ Parler à…','','Je parle à ']];

export function PlayerView({table}:{table:Table}){
  const {game,context,me,party}=table;
  const snapshot=game.snapshot!;
  const mode=snapshot.mode||'narration';
  useViewTiming(mode,game.transient);
  // ART-8 : écran, vue et position gardés pour cette partie.
  const [screen,setScreen]=useKept<Screen>(keptScope(table),'tab','recit',value=>SCREENS.includes(value as Screen)&&value!=='voice');
  const [menuOpen,setMenuOpen]=useState(false);
  const go=(next:Screen)=>{setMenuOpen(false);setScreen(next);window.scrollTo(0,0);};
  // ☰ Signaler : la capture est celle de l'écran d'où l'on vient d'appuyer (menu fermé, récit visible), prise avant d'ouvrir le formulaire.
  const [shot,setShot]=useState<string>();
  const report=async()=>{
    setMenuOpen(false);
    await new Promise<void>(done=>requestAnimationFrame(()=>requestAnimationFrame(()=>done())));
    setShot(await captureScreen());go('signaler');
  };
  useEffect(()=>{if(!menuOpen)return;const close=(event:KeyboardEvent)=>{if(event.key==='Escape')setMenuOpen(false);};
    window.addEventListener('keydown',close);return()=>window.removeEventListener('keydown',close);},[menuOpen]);
  // Chat vocal, lot 3 : retranscription en panne, le joueur écrit au MJ en privé dans le récit.
  const [writeToGm,setWriteToGm]=useState(0);
  const [clipFailed,setClipFailed]=useState(false);  // le message guidé vit dans le récit, où le joueur est ramené pour écrire
  useEffect(()=>{const open=()=>{setScreen('recit');setWriteToGm(n=>n+1);setClipFailed(true);};
    window.addEventListener('rpg-table:write-to-gm',open);return()=>window.removeEventListener('rpg-table:write-to-gm',open);},[setScreen]);
  useKeptScroll(keptScope(table));
  const mine=party?.characters.find(c=>c.owner_sub===me!.subject||c.ref===context!.character_ref);
  const audio=usePrivateAudio(table);
  const voice=useVoice(table,'default',audio.enabled===true);
  const chat=useVoiceChat(table);  // l'appel vit ici : il continue quand on change d'écran
  const weak=voiceFallback(chat);
  // Connexion vocale trop faible : le joueur continue à l'écrit, la saisie au premier plan (CV-13).
  useEffect(()=>{if(weak){setMenuOpen(false);setScreen('recit');}},[weak,setScreen]);
  const whisper=useWhisper(table,screen==='recit'&&!menuOpen);
  const choices=useChoices(table);
  const mapHandle=useRef<MapElement|null>(null);  // « ◈ Carte » : the combat effects play there (lot 2, 30 i/s)
  const staging=useStaging(table,choices.names,mapHandle);
  const ai=useAiAction(table);
  // ZE-1: the TV's public map on this phone; ZE-2: the touch pad of a zone of effect.
  const [view,setView]=useKept<'map'|'zone'|null>(keptScope(table),'view',null,value=>value==='map'),[moving,setMoving]=useState<Zone|null>(null);
  const [zoneSpell,setZoneSpell]=useState<string|null>(null);  // « Autre… » du combat : un sort de zone ouvre le gabarit de ce sort
  // ZE-12: lingering zones stay drawn on this phone's maps (« ◈ Carte », touch pad).
  const active=useActiveZones(table);
  useSharedMeasures(table);  // MD-9: rulers shared by the group, drawn on « ◈ Carte »
  const own=snapshot.tokens.find(t=>t.source_ref===mine?.ref||t.owner_sub===me!.subject&&t.source_ref.startsWith('characters:'));
  const spells=(mine?.detail?.spells||[]).map(s=>s.replace(/^rules:/,'')).filter(s=>s.startsWith('spell/'));
  const control=useAiControl(table);
  const provider=useAiProvider(table);
  const rolls=useHiddenRolls(table);
  const loot=useLoot(table);
  const market=useMarket(table);
  const notebook=useNotebookNotice(table);  // CJ-4 : un document remis par le MJ
  const catalog=useConditionCatalog(table);
  const help=useHelpTips(me!.subject,table.lang);
  const found=useDiscoveries(snapshot);
  const [fill,setFill]=useState<{text:string;n:number}>();
  const nameOf=(subject:string)=>subject===me!.subject?'vous':party?.characters.find(c=>c.owner_sub===subject)?.name||choices.names[context!.participants.find(p=>p.subject===subject)?.character_ref||'']||'un joueur';
  const byAi=context!.gm_type==='ai'&&Boolean(context!.character_ref)&&(Boolean(context!.agents_ready)||control.driver==='claude')&&control.controller!=='human';
  const act=async(text:string)=>{
    // With an AI GM the action is resolved by the agents (retry-safe, never replayed); with a human GM it is a message they answer.
    // When the host took over (H-5), the action becomes a message to them as well.
    // Claude MJ (YVE-71) prend les actions par son outil d'attente : il n'a pas besoin du lien au MJ IA interne.
    if(byAi)return ai.submit(text);
    return game.send('chat.send',{operation_id:op(),text});
  };
  const busy=table.busy||(context!.gm_type==='ai'&&Boolean(context!.character_ref)&&context!.agents_ready&&ai.disabled);
  const exploring=mode==='exploration';
  const myTurn=mode==='combat'&&Boolean(own&&snapshot.combat?.active_token_id===own.id);
  // À son tour, l'attaque est dans la carte : le champ sert à « autre chose » (YVE-553).
  const composer={label:mode==='narration'?'Envoyer':'Agir',ai:byAi,hint:myTurn?'Autre chose ? (se cacher, aider…)':undefined,fill,pill:<VoiceMicPill table={table} chat={chat}/>,
    chips:exploring?QUICK.map(([name,phrase,start])=><button key={name} type="button" className="chip" disabled={busy}
      onClick={()=>start?setFill({text:start,n:(fill?.n||0)+1}):void act(phrase)}>{name}</button>):undefined};
  const mineZones=active.zones.filter(z=>z.actor_sub===me!.subject);
  const health=game.health,healthDue=Boolean(health&&(health.level!=='green'||(health.notice&&Date.parse(health.notice.ends_at)>Date.now())));
  const place=snapshot.scene?.title;
  const back=screen!=='recit';
  return <div className={'screen player mode-'+mode+(staging.fx.visual?' fx':'')+(staging.reduced?' reduced-motion':'')+(snapshot.phase==='combat'?' in-combat':'')}>
    <Staging table={table} staging={staging}/>
    <header className="bar">
      {back?<button className="menu-button" aria-label="Retour au récit" onClick={()=>setScreen('recit')}>←</button>
        :<button className="menu-button" aria-label="Menu" aria-haspopup="dialog" aria-expanded={menuOpen} aria-controls="player-menu" onClick={()=>setMenuOpen(true)}>☰</button>}
      <div className="bar-title"><h1 className="table-name">{context!.name}</h1>{back?<span className="screen-name">{TITLES[screen as Exclude<Screen,'recit'>]}</span>:<ModePill mode={mode}/>}</div>
      <XCard table={table} compact/>
    </header>
    {view==='map'&&<MapScreen table={table} token={own} handle={mapHandle} fx={staging.fx.visual&&!staging.reduced} onClose={()=>setView(null)}/>}
    {view==='zone'&&own&&<ZonePad table={table} caster={own.id} spells={spells} onClose={()=>setView(null)}/>}
    {zoneSpell&&own&&<ZonePad table={table} caster={own.id} spells={[zoneSpell]} onClose={()=>setZoneSpell(null)}/>}
    {moving&&own&&<ZonePad table={table} caster={own.id} spells={moving.spell?[moving.spell]:[]} moving={moving} onClose={()=>setMoving(null)}/>}
    {menuOpen&&<PlayerMenu table={table} character={mine} aiGm={context!.gm_type==='ai'&&Boolean(context!.character_ref)} notebookNew={Boolean(notebook.fresh)} go={go}
      onMap={()=>{setMenuOpen(false);setView('map');}} onReport={report} onHelp={()=>{setMenuOpen(false);setScreen('recit');help.replay();}} onClose={()=>setMenuOpen(false)}/>}
    <Tutorial help={help} character={mine?.name||undefined}/>
    <main className="player-main">
      <SessionRecordingBar table={table}/>
      <Notice table={table}/>
      <ConnectionLost table={table}/>
      {healthDue&&<HealthLight health={health} lang={table.lang}/>}
      <RulesAbsent table={table}/>
      {back&&whisper.unread>0&&<button className="whisper-banner private" onClick={()=>{go('recit');whisper.clear();}}>🔒 Message privé du MJ{whisper.unread>1?` (${whisper.unread})`:''} · Visible par toi seul — Lire</button>}
      {/* Le récit reste monté sous les autres écrans : message en attente de confirmation, brouillon et position ne se perdent pas. */}
      <div className="screen-recit" hidden={back}>
        <div className="place-row">{place?<p className="eyebrow">{place}</p>:<span/>}
          {(mode==='exploration'||mode==='combat')&&<button type="button" className="chip see-map" onClick={()=>setView('map')}>◈ Carte</button>}</div>
        {mode==='combat'&&<CombatCards table={table} character={mine} catalog={catalog} onZone={setZoneSpell}/>}
        <WaitingLine events={game.events}/>
        <RecapPanel table={table} events={game.events}/><ObserverChatArchive table={table}/>
        <StoryStage events={game.events} scenes={table.publications.filter(item=>item.media?.kind==='scene').map(item=>({...item,payload:item.media}))} base={table.base} visual={staging.fx.visual} card={staging.sceneCard} pending={table.pending}/>
        <PresentationView session={table.session} quietWhenEmpty/>
        <Feed table={table} title={mode==='narration'?'Échanger avec le MJ':'Récit'} names={choices.names} action={ai} writeToGm={writeToGm} onWriteToGm={()=>setWriteToGm(0)} composer={composer} skipStaged/>
        <div className="story-cards">
          <TurnInOtherGame session={table.session} lang={table.lang}/>
          {weak&&!back&&<VoiceFallback table={table} chat={chat}/>}
          {clipFailed&&<GuidedMessage id="voice_transcription_unavailable" lang={table.lang} onClose={()=>setClipFailed(false)}/>}
          <TableRolls table={table} rolls={rolls} nameOf={nameOf}/>
          <LootPanel table={table} loot={loot} nameOf={ref=>party?.characters.find(c=>c.ref===ref)?.name||choices.names[ref]||'un joueur'}/>
          <MarketPanel table={table} market={market} nameOf={ref=>party?.characters.find(c=>c.ref===ref)?.name||choices.names[ref]||'un joueur'}/>
          <NotebookNotice lang={table.lang} notice={notebook} onOpen={()=>go('carnet')}/>
          {found.list.map(item=><section key={item.id} className="panel discovery-card" aria-label="Nouvelle découverte"><p className="eyebrow">Nouvelle découverte</p>
            <p><strong>{label(item.label)}</strong> <small className="muted">· dans ☰ Découvertes</small></p></section>)}
          {mineZones.map(zone=><section key={zone.id} className="panel zone-card" aria-label="Zone active"><p><strong>Ta zone est active</strong> <small className="muted">· {zoneName(zone)}</small></p>
            {zone.durable?.moves?<button className="secondary" onClick={()=>setMoving(zone)}>Déplacer</button>:<button className="secondary" onClick={()=>go('zones')}>Voir</button>}</section>)}
          <TurnPause events={game.events} snapshot={game.snapshot} lang={table.lang}/>
          <HostStandIn table={table}/>
          {context!.gm_type==='ai'&&(control.suspended||control.controller==='human')&&<p className="ai-banner" role="status">{control.controller==='human'?'L’hôte mène la partie : vos actions lui sont adressées.':'Le MJ IA est en pause. Vos actions attendent sa reprise.'}</p>}
          <AiIndicator control={control}/>
          {context!.gm_type==='ai'&&<GmSilence events={game.events} lang={table.lang} tone={context?.guided_tone} clear={game.standIn!==context!.subject||control.controller==='human'}/>}
          <RemoteSound table={table} busy={staging.busy}/>
          {audio.enabled===null&&<section className="panel private audio-ask" aria-label="Audio privé">
            <h2>🎧 Avez-vous un audio privé ?</h2>
            <p>Oreillette, casque ou jeu à distance : les messages privés du MJ vous seront lus à l’oreille. Sinon, ils restent en texte, visibles par vous seul. À changer plus tard dans ☰ Réglages.</p>
            <div className="controls"><button className="secondary" onClick={()=>audio.set(true)}>Oui, j’ai un audio privé</button><button className="secondary" onClick={()=>audio.set(false)}>Non, texte seulement</button></div>
          </section>}
          {audio.enabled&&voice.speaking&&<p className="muted small" role="status">🎧 Lecture privée{voice.source==='browser'?' (voix du navigateur)':''}…</p>}
        </div>
      </div>
      {screen==='fiche'&&<>
        <Sheet character={mine}/>
        {own&&<SheetRolls table={table} catalog={catalog} token={own} requests={rolls.items.filter(r=>r.kind==='requested'&&r.target_sub===me!.subject)}/>}
        {own&&<details className="panel other-roll"><summary>Jet libre : bonus à saisir</summary>
          <RulesRoll table={table} catalog={catalog} rollers={[own]} targets={snapshot.tokens} kinds={['attack_roll','ability_check','saving_throw']} title="Jet avec les règles"/></details>}
        <SheetDetails character={mine} table={table} catalog={catalog} own={own}/></>}
      {screen==='inventaire'&&<Inventory character={mine}/>}
      {screen==='zones'&&<>
        <section className="panel"><h2>Sorts</h2>{spells.length?<ul className="chips">{spells.map(s=><li key={s}>{pretty(s.replace('spell/',''))}</li>)}</ul>:<p className="muted">Aucun sort suivi par la fiche.</p>}</section>
        {own&&<section className="panel"><h2>Zone d’effet</h2><p className="muted small">Placez le gabarit de votre sort au doigt : la télé le montre en direct.</p><button className="secondary" onClick={()=>setView('zone')}>Placer une zone</button></section>}
        <ActiveZones table={table} zones={active.zones} onMove={setMoving}/></>}
      {screen==='decouvertes'&&<Discoveries snapshot={snapshot} onSeen={found.clear}/>}
      {screen==='carnet'&&<NotebookPanel table={table} notice={notebook} others={(party?.characters||[]).filter(c=>c.ref!==mine?.ref&&c.ref.startsWith('characters:character/')).map(c=>({ref:c.ref.replace(/^characters:/,''),name:c.name||choices.names[c.ref]||'—'}))}/>}
      {screen==='resume'&&<RecapPanel table={table} events={game.events} open empty={<section className="panel"><h2>Résumé de la séance</h2><p className="muted">Aucun résumé pour l’instant.</p></section>}/>}
      {/* Monté en permanence : quitter cet écran ne coupe pas l'appel. */}
      <section className="panel voice-screen" hidden={screen!=='voice'}><h2>Chat vocal</h2><VoiceChatPanel table={table} chat={chat} hideFallback={screen!=='voice'} refocus={screen}/></section>
      {screen==='corriger'&&<section className="panel"><h2>Corriger le MJ</h2><Correct table={table} startOpen/></section>}
      {screen==='reglages'&&<Settings table={table} audio={audio} fx={staging.fx}/>}
      {screen==='signaler'&&<section className="panel"><h2>Signaler un problème</h2><ReportProblem table={table} screen="player" auto initialCapture={shot}/></section>}
      {screen==='changer'&&<section className="panel"><h2>Changer de partie</h2><GameSwitcher session={table.session} lang={table.lang} inline/></section>}
      {screen==='apropos'&&<About table={table} provider={provider} control={control}/>}
    </main>
  </div>;
}

type PlayerMenuProps={table:Table;character?:Character;aiGm:boolean;notebookNew:boolean;go:(screen:Screen)=>void;onMap:()=>void;onReport:()=>void;onHelp:()=>void;onClose:()=>void};
/** ☰ : tout ce qui a quitté l'écran, groupé comme la maquette (YVE-547). */
function PlayerMenu({table,character,aiGm,notebookNew,go,onMap,onReport,onHelp,onClose}:PlayerMenuProps){
  const hp=character?.hp,sub=[hp?`PV ${hp.current??'?'} / ${hp.max??'?'}`:'',character?.ac!=null?`CA ${character.ac}`:''].filter(Boolean).join(' · ');
  const notebook=table.lang==='en'?'Notebook':'Carnet';
  const item=(icon:string,text:string,onClick:()=>void,extra?:ReactNode)=><li key={text}><button type="button" onClick={onClick}><span aria-hidden="true" className="menu-icon">{icon}</span><span className="menu-label">{text}</span>{extra}</button></li>;
  return <div className="menu-layer"><div className="menu-scrim" onClick={onClose}/>
    <nav className="player-menu" id="player-menu" role="dialog" aria-label="Menu">
      <div className="menu-head"><span className="menu-hex" aria-hidden="true"/><div><strong>{character?.name||'Personnage'}</strong>{sub&&<small>{sub}</small>}</div>
        <button type="button" className="quiet small" aria-label="Fermer le menu" onClick={onClose}>✕</button></div>
      <h2 className="eyebrow">Mon personnage</h2>
      <ul>{item('⚄','Ma fiche et mes jets',()=>go('fiche'),<small className="menu-sub"><GameClock table={table}/></small>)}
        {item('▤','Inventaire',()=>go('inventaire'))}{item('✦','Sorts et zones',()=>go('zones'))}
</ul>
      <h2 className="eyebrow">La partie</h2>
      <ul>{item('◈','Carte',onMap)}{item('⌕','Découvertes et lore',()=>go('decouvertes'))}
        {item('✎',notebook,()=>go('carnet'),notebookNew?<small className="menu-sub">nouveau</small>:undefined)}
        {item('≡','Résumé de la séance',()=>go('resume'))}{item('◉','Chat vocal',()=>go('voice'))}
        {aiGm&&item('!','Corriger le MJ',()=>go('corriger'))}</ul>
      <h2 className="eyebrow">Réglages et aide</h2>
      <ul>{item('⚙','Réglages',()=>go('reglages'))}{item('?','Comment jouer',onHelp)}{item('⚠','Signaler un problème',onReport)}
        {item('⇄','Changer de partie',()=>go('changer'))}{item('ⓘ','À propos de cette partie',()=>go('apropos'))}</ul>
    </nav></div>;
}

/** ☰ Réglages : l'audio privé (oreillette ou texte seul), les effets visuels, la dictée directe. */
function Settings({table,audio,fx}:{table:Table;audio:ReturnType<typeof usePrivateAudio>;fx:ReturnType<typeof useStaging>['fx']}){
  const [direct,setDirect]=useDirectSend(table.me?.subject);
  return <section className="panel settings"><h2>Réglages</h2>
    <label className="check"><input type="checkbox" checked={audio.enabled===true} onChange={e=>audio.set(e.target.checked)}/>🎧 Audio privé : oreillette ou jeu à distance, les messages privés du MJ vous sont lus à l’oreille</label>
    <p className="muted small">{audio.enabled===true?'Audio privé : les messages privés du MJ sont lus à votre oreille.':'Texte seul : les messages privés du MJ restent écrits, visibles par vous seul.'}</p>
    <FxSettings fx={fx} open/>
    <label className="check"><input type="checkbox" checked={direct} onChange={e=>setDirect(e.target.checked)}/>Envoyer directement ce que je dis, sans le relire</label>
    <a className="how-to-play" href={table.me!.hub_origin+(table.lang==='en'?'/how-to-play':'/comment-jouer')} target="_blank" rel="noreferrer">Comment jouer : le guide complet</a>
  </section>;
}

/** ☰ À propos de cette partie : qui est le MJ, et où partent vos actions. */
function About({table,provider,control}:{table:Table;provider:ReturnType<typeof useAiProvider>;control:ReturnType<typeof useAiControl>}){
  const context=table.context!;
  return <section className="panel about"><h2>À propos de cette partie</h2><p><strong>{context.name}</strong></p>
    {context.gm_type==='ai'?<>{control.driver==='claude'&&<p className="claude-info">Le MJ de cette partie est le Claude d’un MJ de la table : vos actions et votre fiche passent par son compte Claude.</p>}
      <AiProviderLine provider={provider} lang={table.lang}/></>:<p className="muted">Le MJ de cette partie est une personne de la table.</p>}
  </section>;
}

/** Une découverte (élément public) qui apparaît pendant la partie s'annonce par une carte dans le récit. */
function useDiscoveries(snapshot:Snapshot){
  const known=useRef<Set<string>|null>(null);
  const [list,setList]=useState<Element[]>([]);
  useEffect(()=>{
    const publics=(snapshot.elements||[]).filter(e=>e.visibility==='public');
    if(known.current===null){known.current=new Set(publics.map(e=>e.id));return;}
    const fresh=publics.filter(e=>!known.current!.has(e.id));
    if(!fresh.length)return;
    fresh.forEach(e=>known.current!.add(e.id));
    setList(old=>[...old,...fresh].slice(-3));
  },[snapshot.elements]);
  return {list,clear:()=>setList([])};
}

function Sheet({character}:{character?:Character}){
  if(!character)return <section className="panel"><p className="muted">Votre fiche se charge…</p></section>;
  return <section className="panel sheet-head"><h2>{character.name||'Personnage'}</h2><HpBar character={character} compact nameless/>
    <p className="sheet-line small"><b>CA {character.ac??'—'}</b> · Niveau {character.level??'—'} · {character.speed_ft?shown(metres(character.speed_ft)):'—'}</p></section>;
}

/** États, concentration, emplacements de sorts, ressources, dés de vie, initiative : repliés en bas de la fiche (YVE-553). */
function SheetDetails({character,table,catalog,own}:{character?:Character;table:Table;catalog:Catalog;own?:Token}){
  const snapshot=table.game.snapshot!,d=character?.detail;
  return <details className="panel sheet-more"><summary>États · Ressources · Initiative</summary>
    <h3>États</h3><ConditionList token={own} snapshot={snapshot} catalog={catalog} empty="Aucun état."/>
    <Concentration table={table} token={own}/>
    {d&&<Resources detail={d}/>}
    {d?.initiative_bonus!=null&&<><h3>Initiative</h3><p>{d.initiative_bonus>=0?'+':''}{d.initiative_bonus}</p></>}
    {own&&<PoseCondition table={table} catalog={catalog} gm={false} source={own.id}/>}
  </details>;
}

function Resources({detail}:{detail:NonNullable<Character['detail']>}){
  return <>{detail.spell_slots.length>0&&<><h3>Emplacements de sorts</h3><ul className="chips">{detail.spell_slots.map(s=><li key={s.level}>Niv. {s.level} : {s.remaining??'?'} / {s.max}</li>)}</ul></>}
    {Object.keys(detail.class_resources).length>0&&<><h3>Ressources</h3><ul className="chips">{Object.entries(detail.class_resources).map(([k,v])=><li key={k}>{resourceLabel(k)} : {v}</li>)}</ul></>}
    {Object.keys(detail.hit_dice).length>0&&<><h3>Dés de vie</h3><ul className="chips">{Object.entries(detail.hit_dice).map(([k,v])=><li key={k}>{k} : {v}</li>)}</ul></>}</>;
}

function Inventory({character}:{character?:Character}){
  const items=character?.detail?.inventory||[];
  return <section className="panel"><h2>Inventaire</h2>{items.length?<ul className="list">{items.map((item,i)=><li key={item.ref+i}><span>{pretty(item.ref)}</span><small>{item.quantity>1?`×${item.quantity}`:''}{item.equipped?' · équipé':''}</small></li>)}</ul>:<p className="muted">Aucun objet suivi par la fiche.</p>}</section>;
}

function Discoveries({snapshot,onSeen}:{snapshot:Snapshot;onSeen:()=>void}){
  const found=snapshot.elements.filter(e=>e.visibility==='public');
  useEffect(onSeen,[]);  // eslint-disable-line react-hooks/exhaustive-deps
  return <section className="panel"><h2>Découvertes</h2>{found.length?<ul className="list">{found.map(e=><li key={e.id}><span>{label(e.label)}</span>{e.detail&&<small>{e.detail}</small>}</li>)}</ul>:<p className="muted">Rien de notable pour l’instant.</p>}</section>;
}

/** COM-5: the player says once (per session, on this device) whether they have a private audio; the server is told on every connection. */
function usePrivateAudio(table:Table){
  const key=`rpg-table:private-audio:${table.session}`;
  const stored=localStorage.getItem(key);
  const [enabled,setEnabled]=useState<boolean|null>(stored===null?null:stored==='true');
  const connected=table.game.connected;
  useEffect(()=>{
    if(enabled===null||!connected||!table.me)return;
    api(table.base+'/private-audio',{method:'PUT',body:JSON.stringify({enabled})},table.me.csrf_token).catch(()=>{});
  },[enabled,connected,table.me,table.base]);
  const set=(value:boolean)=>{localStorage.setItem(key,String(value));setEnabled(value);};
  return {enabled,set};
}

/** COM-3: a whisper received outside the story tab raises a violet banner until it is read. */
function useWhisper(table:Table,reading:boolean){
  const subject=table.me!.subject,seen=useRef(new Set<string>()),start=useRef<number|null>(null);
  const [unread,setUnread]=useState(0);
  useEffect(()=>{if(start.current===null&&table.game.snapshot)start.current=table.game.snapshot.last_seq;},[table.game.snapshot]);
  useEffect(()=>{
    if(start.current===null)return;
    let fresh=0;
    for(const e of table.game.events){
      if(e.type!=='chat.message'||!e.event_id||seen.current.has(e.event_id))continue;
      seen.current.add(e.event_id);
      if(e.payload?.to===subject&&e.payload.actor_sub!==subject&&(e.seq||0)>start.current)fresh++;
    }
    if(fresh&&!reading)setUnread(n=>n+fresh);
  },[table.game.events,subject,reading]);
  useEffect(()=>{if(reading)setUnread(0);},[reading]);
  return {unread,clear:()=>setUnread(0)};
}
