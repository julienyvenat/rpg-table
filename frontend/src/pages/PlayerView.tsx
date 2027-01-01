/** Phone-first player screen (390 px): no big map, one mode at a time, chosen by the GM. */
import {HealthLight} from '../components/HealthLight';
import {VoiceChatButton} from '../components/VoiceChat';
import {SessionRecordingBar} from '../components/SessionRecording';
import {useEffect,useRef,useState} from 'react';
import type {ReactNode} from 'react';
import {GameClock} from '../components/RulesPanel';
import {Concentration,ConditionList,PoseCondition,useConditionCatalog} from '../components/Conditions';
import {RollNotices,RulesRoll,useRollNotices} from '../components/RulesRolls';
import {OneClickRolls} from '../components/OneClick';
import type {Catalog} from '../components/Conditions';
import {Feed,HpBar,Initiative,ModePill,ConnectionLost,Notice,RulesAbsent} from '../components/Common';
import {api} from '../api';
import {AiIndicator,useAiControl} from '../components/HostConsole';
import {HostStandIn} from '../components/HostStandIn';
import {ReportProblem} from '../components/ReportProblem';
import {GmSilence} from '../components/GuidedMessage';
import {AiProviderLine,useAiProvider} from '../components/AiProvider';
import {InitiativeBar} from '../components/InitiativeBar';
import {TurnEconomy,metres,shown} from '../components/TurnEconomy';
import {useRulesModule} from '../hooks/useRulesModule';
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
import {ActiveZones,MapScreen,ZonePad,useActiveZones} from '../components/Zones';
import {useSharedMeasures} from '../components/Measure';
import type {Zone} from '../components/Zones';
import {Staging,FxSettings,useStaging} from '../components/Staging';
import type {MapElement} from '../components/BattleMap';
import {HelpSettings,HelpTip,useHelpTips} from '../components/HelpTips';
import {useAiAction} from '../hooks/useAiAction';
import {useChoices} from '../hooks/useChoices';
import {useHiddenRolls} from '../hooks/useHiddenRolls';
import {useLoot} from '../hooks/useLoot';
import {useMarket} from '../hooks/useMarket';
import {useVoice} from '../hooks/useVoice';
import {RemoteSound} from '../components/Ambiance';
import {GameSwitcher} from '../components/GameSwitcher';
import {keptScope,useKept,useKeptScroll} from '../hooks/useKept';
import {Correct,XCard} from '../components/TableGuard';
import {label,op,pretty} from '../modes';
import {AskGm,RangeLine,latestRequest,rangeNote,useRangeRequests,useRanges,weaponsOf} from '../components/Ranges';
import type {RangeSource,Weapon} from '../components/Ranges';
import type {Table} from '../hooks/useTable';
import {useViewTiming} from '../timings';
import type {Character,Mode,Snapshot} from '../types';

type Tab='recit'|'fiche'|'inventaire'|'lore'|'actions'|'decouvertes'|'combat'|'carnet';
const TABS:Record<Mode,[Tab,string][]>={
  narration:[['recit','Récit'],['fiche','Fiche'],['inventaire','Inventaire'],['lore','Lore'],['carnet','Carnet']],
  // YVE-542 : les jets de la fiche (sauvegardes, tests) se lancent dans tous les modes ; hors narration, l'inventaire est
  // dans la fiche (cinq onglets tiennent à 390 px, six non).
  exploration:[['actions','Actions'],['fiche','Fiche'],['decouvertes','Découvertes'],['recit','Récit'],['carnet','Carnet']],
  combat:[['combat','Combat'],['fiche','Fiche'],['recit','Récit'],['carnet','Carnet']],
};
const QUICK:[string,string][]=[['Observer','J’observe attentivement les environs.'],['Fouiller','Je fouille les lieux.'],['Se déplacer','Je me déplace vers '],['Parler','Je parle à ']];

export function PlayerView({table}:{table:Table}){
  const {game,context,me,party}=table;
  const snapshot=game.snapshot!;
  const mode=snapshot.mode||'narration';
  useViewTiming(mode,game.transient);
  // ART-8 : onglet, vue et position gardés pour cette partie ; un changement de mode ramène au premier onglet du mode.
  const [tab,setTab]=useKept<Tab>(keptScope(table),'tab',TABS[mode][0][0],value=>TABS[mode].some(([key])=>key===value));
  const seenMode=useRef(mode);
  useEffect(()=>{if(seenMode.current!==mode){seenMode.current=mode;setTab(TABS[mode][0][0]);}},[mode,setTab]);
  // Chat vocal, lot 3 : retranscription en panne, le joueur écrit au MJ en privé dans le récit.
  const [writeToGm,setWriteToGm]=useState(0);
  useEffect(()=>{const open=()=>{setTab('recit');setWriteToGm(n=>n+1);};
    window.addEventListener('rpg-table:write-to-gm',open);return()=>window.removeEventListener('rpg-table:write-to-gm',open);},[setTab]);
  useKeptScroll(keptScope(table));
  const mine=party?.characters.find(c=>c.owner_sub===me!.subject||c.ref===context!.character_ref);
  const audio=usePrivateAudio(table);
  const voice=useVoice(table,'default',audio.enabled===true);
  const whisper=useWhisper(table,tab==='recit');
  const choices=useChoices(table);
  const mapHandle=useRef<MapElement|null>(null);  // « Voir la carte » : the combat effects play there (lot 2, 30 i/s)
  const staging=useStaging(table,choices.names,mapHandle);
  const ai=useAiAction(table);
  // ZE-1: the TV's public map on this phone; ZE-2: the touch pad of a zone of effect.
  const [view,setView]=useKept<'map'|'zone'|null>(keptScope(table),'view',null,value=>value==='map'),[moving,setMoving]=useState<Zone|null>(null);
  // ZE-12: lingering zones stay drawn on this phone's maps (« Voir la carte », touch pad).
  const active=useActiveZones(table);
  useSharedMeasures(table);  // MD-9: rulers shared by the group, drawn on « Voir la carte »
  const own=snapshot.tokens.find(t=>t.source_ref===mine?.ref||t.owner_sub===me!.subject&&t.source_ref.startsWith('characters:'));
  const spells=(mine?.detail?.spells||[]).map(s=>s.replace(/^rules:/,'')).filter(s=>s.startsWith('spell/'));
  const control=useAiControl(table);
  const provider=useAiProvider(table);
  const rolls=useHiddenRolls(table);
  const loot=useLoot(table);
  const market=useMarket(table);
  const notebook=useNotebookNotice(table);  // CJ-4 : un document remis par le MJ
  const catalog=useConditionCatalog(table);
  const help=useHelpTips(me!.subject,table.lang,me!.hub_origin);
  const myTurn=Boolean(snapshot.combat&&own&&snapshot.combat.active_token_id===own.id);
  const tip=help.current({prive:whisper.unread>0,attaque:tab==='combat'&&myTurn,recit:tab==='recit',jet:tab==='fiche'&&Boolean(own),actions:tab==='actions',carte:mode==='exploration'});
  const nameOf=(subject:string)=>subject===me!.subject?'vous':party?.characters.find(c=>c.owner_sub===subject)?.name||choices.names[context!.participants.find(p=>p.subject===subject)?.character_ref||'']||'un joueur';
  const act=async(text:string)=>{
    // With an AI GM the action is resolved by the agents (retry-safe, never replayed); with a human GM it is a message they answer.
    // When the host took over (H-5), the action becomes a message to them as well.
    // Claude MJ (YVE-71) prend les actions par son outil d'attente : il n'a pas besoin du lien au MJ IA interne.
    if(context!.gm_type==='ai'&&context!.character_ref&&(context!.agents_ready||control.driver==='claude')&&control.controller!=='human')return ai.submit(text);
    return game.send('chat.send',{operation_id:op(),text});
  };
  return <div className={'screen player mode-'+mode+(staging.fx.visual?' fx':'')+(staging.reduced?' reduced-motion':'')+(snapshot.phase==='combat'?' in-combat':'')}>
    <Staging table={table} staging={staging}/>
    <header className="bar"><GameSwitcher session={table.session} lang={table.lang}/><h1 className="table-name">{context!.name}</h1><ModePill mode={mode}/><GameClock table={table}/>
      {audio.enabled!==null&&<button className="quiet small audio-toggle" aria-pressed={audio.enabled} onClick={()=>audio.set(!audio.enabled)} title="Audio privé : oreillette ou jeu à distance">{audio.enabled?'🎧 Audio privé':'🔇 Texte seul'}</button>}
      <FxSettings fx={staging.fx}><HelpSettings help={help}/></FxSettings>
      <VoiceChatButton table={table}/>
      <span className={'connection '+(game.connected?'live':'')}>{game.connected?'En direct':'En attente'}</span><HealthLight health={game.health} lang={table.lang}/></header>
    {view==='map'&&<MapScreen table={table} token={own} handle={mapHandle} fx={staging.fx.visual&&!staging.reduced} onClose={()=>setView(null)}/>}
    {view==='zone'&&own&&<ZonePad table={table} caster={own.id} spells={spells} onClose={()=>setView(null)}/>}
    {moving&&own&&<ZonePad table={table} caster={own.id} spells={moving.spell?[moving.spell]:[]} moving={moving} onClose={()=>setMoving(null)}/>}
    <main className="player-main">
      <SessionRecordingBar table={table}/>
      <Notice table={table}/>
      <ConnectionLost table={table}/>
      <HostStandIn table={table}/>
      <TurnPause events={game.events} snapshot={game.snapshot} lang={table.lang}/>
      <RulesAbsent table={table}/>
      <HelpTip help={help} id="carte" current={tip}/>
      <div className="see-map-row"><button className="quiet small see-map" onClick={()=>setView('map')}>🗺 Voir la carte</button></div>
      {context!.gm_type==='ai'&&(control.suspended||control.controller==='human')&&<p className="ai-banner" role="status">{control.controller==='human'?'L’hôte mène la partie : vos actions lui sont adressées.':'Le MJ IA est en pause. Vos actions attendent sa reprise.'}</p>}
      {context!.gm_type==='ai'&&control.driver==='claude'&&<p className="muted small claude-info">Le MJ de cette partie est le Claude d’un MJ de la table : vos actions et votre fiche passent par son compte Claude.</p>}
      {context!.gm_type==='ai'&&<AiProviderLine provider={provider} lang={table.lang}/>}
      <AiIndicator control={control}/>
      {context!.gm_type==='ai'&&<GmSilence events={game.events} lang={table.lang} tone={context?.guided_tone} clear={game.standIn!==context!.subject||control.controller==='human'}/>}
      <div className="table-guard" aria-label="Garde-fous"><XCard table={table}/><Correct table={table}/></div>
      <TableRolls table={table} rolls={rolls} nameOf={nameOf}/>
      <LootPanel table={table} loot={loot} nameOf={ref=>party?.characters.find(c=>c.ref===ref)?.name||choices.names[ref]||'un joueur'}/>
      <MarketPanel table={table} market={market} nameOf={ref=>party?.characters.find(c=>c.ref===ref)?.name||choices.names[ref]||'un joueur'}/>
      {tab!=='carnet'&&<NotebookNotice lang={table.lang} notice={notebook} onOpen={()=>setTab('carnet')}/>}
      <RemoteSound table={table} busy={staging.busy}/>
      {audio.enabled===null&&<section className="panel private audio-ask" aria-label="Audio privé">
        <h2>🎧 Avez-vous un audio privé ?</h2>
        <p>Oreillette, casque ou jeu à distance : les messages privés du MJ vous seront lus à l’oreille. Sinon, ils restent en texte, visibles par vous seul.</p>
        <div className="controls"><button onClick={()=>audio.set(true)}>Oui, j’ai un audio privé</button><button className="secondary" onClick={()=>audio.set(false)}>Non, texte seulement</button></div>
      </section>}
      <HelpTip help={help} id="prive" current={tip}/>
      {whisper.unread>0&&<button className="whisper-banner private" onClick={()=>{setTab('recit');whisper.clear();}}>🔒 Message privé du MJ{whisper.unread>1?` (${whisper.unread})`:''} · Visible par toi seul — Lire</button>}
      {audio.enabled&&voice.speaking&&<p className="muted small" role="status">🎧 Lecture privée{voice.source==='browser'?' (voix du navigateur)':''}…</p>}
      {snapshot.scene?.title&&<p className="eyebrow">{snapshot.scene.title}</p>}
      <WaitingLine events={game.events}/>
      {tab==='recit'&&<><RecapPanel table={table} events={game.events}/><ObserverChatArchive table={table}/>
        <StoryStage events={game.events} scenes={table.publications.filter(item=>item.media?.kind==='scene').map(item=>({...item,payload:item.media}))} base={table.base} visual={staging.fx.visual} card={staging.sceneCard} pending={table.pending}/>
        <PresentationView session={table.session}/>
        <HelpTip help={help} id="recit" current={tip}/>
        <Feed table={table} title={mode==='narration'?'Échanger avec le MJ':'Récit'} names={choices.names} action={ai} writeToGm={writeToGm} onWriteToGm={()=>setWriteToGm(0)}/></>}
      {tab==='fiche'&&<Sheet character={mine} conditions={<ConditionList token={own} snapshot={snapshot} catalog={catalog} empty="Aucun état."/>}/>}
      {tab==='fiche'&&own&&<HelpTip help={help} id="jet" current={tip}/>}
      {tab==='fiche'&&own&&<OneClickRolls table={table} catalog={catalog} token={own} requests={rolls.items.filter(r=>r.kind==='requested'&&r.target_sub===me!.subject)}/>}
      {tab==='carnet'&&<NotebookPanel table={table} notice={notebook} others={(party?.characters||[]).filter(c=>c.ref!==mine?.ref&&c.ref.startsWith('characters:character/')).map(c=>({ref:c.ref.replace(/^characters:/,''),name:c.name||choices.names[c.ref]||'—'}))}/>}
      {(tab==='inventaire'||tab==='fiche'&&mode!=='narration')&&<Inventory character={mine}/>}
      {(tab==='lore'||tab==='decouvertes')&&<Discoveries snapshot={snapshot}/>}
      {tab==='actions'&&<HelpTip help={help} id="actions" current={tip}/>}
      {tab==='actions'&&<QuickActions scope={keptScope(table)} act={act} busy={table.busy||(context!.gm_type==='ai'&&Boolean(context!.character_ref)&&context!.agents_ready&&ai.disabled)}/>}
      {tab==='combat'&&<HelpTip help={help} id="attaque" current={tip}/>}
      {tab==='combat'&&<CombatSheet table={table} character={mine} act={act} catalog={catalog}/>}
      {(tab==='combat'||tab==='actions')&&own&&<PoseCondition table={table} catalog={catalog} gm={false} source={own.id}/>}
      {(tab==='actions'||tab==='combat')&&own&&<section className="panel"><h2>Zone d’effet</h2><p className="muted small">Placez le gabarit de votre sort au doigt : la télé le montre en direct.</p><button className="secondary" onClick={()=>setView('zone')}>Placer une zone</button></section>}
      {(tab==='actions'||tab==='combat')&&<ActiveZones table={table} zones={active.zones} onMove={setMoving}/>}
      <footer className="screen-footer"><ReportProblem table={table} screen="player"/></footer>
    </main>
    <nav className="tabs" aria-label="Sections">{TABS[mode].map(([key,name])=><button key={key} className={tab===key?'current':''} aria-current={tab===key?'page':undefined} onClick={()=>setTab(key)}>{key==='carnet'&&table.lang==='en'?'Notebook':name}</button>)}</nav>
  </div>;
}

function Sheet({character,conditions}:{character?:Character;conditions?:ReactNode}){
  if(!character)return <section className="panel"><p className="muted">Votre fiche se charge…</p></section>;
  const d=character.detail;
  return <section className="panel"><h2>{character.name}</h2><HpBar character={character}/>
    <h3>États</h3>{conditions}
    <dl className="stats-grid"><div><dt>CA</dt><dd>{character.ac??'—'}</dd></div><div><dt>Niveau</dt><dd>{character.level??'—'}</dd></div><div><dt>Vitesse</dt><dd>{character.speed_ft?`${character.speed_ft} ft`:'—'}</dd></div><div><dt>Initiative</dt><dd>{d?.initiative_bonus!=null?(d.initiative_bonus>=0?'+':'')+d.initiative_bonus:'—'}</dd></div></dl>
    {d&&<Resources detail={d}/>}
  </section>;
}

function Resources({detail}:{detail:NonNullable<Character['detail']>}){
  return <>{detail.spell_slots.length>0&&<><h3>Emplacements de sorts</h3><ul className="chips">{detail.spell_slots.map(s=><li key={s.level}>Niv. {s.level} : {s.remaining??'?'} / {s.max}</li>)}</ul></>}
    {Object.keys(detail.class_resources).length>0&&<><h3>Ressources</h3><ul className="chips">{Object.entries(detail.class_resources).map(([k,v])=><li key={k}>{pretty(k)} : {v}</li>)}</ul></>}
    {Object.keys(detail.hit_dice).length>0&&<><h3>Dés de vie</h3><ul className="chips">{Object.entries(detail.hit_dice).map(([k,v])=><li key={k}>{k} : {v}</li>)}</ul></>}</>;
}

function Inventory({character}:{character?:Character}){
  const items=character?.detail?.inventory||[];
  return <section className="panel"><h2>Inventaire</h2>{items.length?<ul className="list">{items.map((item,i)=><li key={item.ref+i}><span>{pretty(item.ref)}</span><small>{item.quantity>1?`×${item.quantity}`:''}{item.equipped?' · équipé':''}</small></li>)}</ul>:<p className="muted">Aucun objet suivi par la fiche.</p>}</section>;
}

function Discoveries({snapshot}:{snapshot:Snapshot}){
  const found=snapshot.elements.filter(e=>e.visibility==='public');
  return <section className="panel"><h2>Découvertes</h2>{found.length?<ul className="list">{found.map(e=><li key={e.id}><span>{label(e.label)}</span>{e.detail&&<small>{e.detail}</small>}</li>)}</ul>:<p className="muted">Rien de notable pour l’instant.</p>}</section>;
}

function QuickActions({scope,act,busy}:{scope:string;act:(text:string)=>Promise<boolean>|boolean;busy:boolean}){
  const [text,setText]=useKept(scope,'action','',value=>typeof value==='string');
  return <section className="panel"><h2>Que faites-vous ?</h2>
    <div className="quick">{QUICK.map(([name,phrase])=><button key={name} className="secondary" disabled={busy} onClick={()=>phrase.endsWith(' ')?setText(phrase):act(phrase)}>{name}</button>)}</div>
    <form onSubmit={async e=>{e.preventDefault();if(await act(text))setText('');}}><label>Décrire mon action<textarea data-written-input rows={2} maxLength={2000} required value={text} onChange={e=>setText(e.target.value)}/></label><button disabled={busy||!text.trim()}>Agir</button></form>
  </section>;
}

function CombatSheet({table,character,act,catalog}:{table:Table;character?:Character;act:(text:string)=>Promise<boolean>|boolean;catalog:Catalog}){
  const snapshot=table.game.snapshot!,combat=snapshot.combat,module=useRulesModule(table);
  const own=snapshot.tokens.find(t=>t.source_ref===character?.ref||t.owner_sub===table.me!.subject&&t.source_ref.startsWith('characters:'));
  const active=Boolean(combat&&own&&combat.active_token_id===own.id);
  const entry=combat?.order.find(e=>e.token_id===own?.id);
  const targets=snapshot.tokens.filter(t=>!t.source_ref.startsWith('characters:')&&(!combat||combat.order.some(e=>e.token_id===t.id)));
  // YVE-537: one obvious way to attack. The target here, then a weapon of the sheet: roll, « Touché » or « Raté », damage
  // applied to the target. CDC Mesure des distances, lot 2: the range is the last weapon tapped or picked (MD-7); out of
  // range is greyed, not hidden (MD-12), and « Demander au MJ » asks for an exception the weapon then uses (MD-13).
  const others=weaponsOf(character);
  const [target,setTarget]=useState(''),[weapon,setWeapon]=useState<Weapon>({label:''}),[rangeKey,setRangeKey]=useState(0);
  const ranges=useRanges(table,own?.id,weapon.source),requests=useRangeRequests(table);
  const chosen=snapshot.tokens.find(t=>t.id===target);
  const band=chosen?ranges.bands[chosen.id]:undefined,request=chosen&&weapon.source?latestRequest(requests,own?.id,chosen.id,weapon.source):undefined;
  const blocked=band?.band==='out_of_range'&&request?.status!=='accepted';
  const exceptionFor=(source:RangeSource)=>{const granted=chosen&&latestRequest(requests,own?.id,chosen.id,source);return granted?.status==='accepted'?granted.id:undefined;};
  const recent=useRollNotices(table);
  return <>
    {combat&&<InitiativeBar snapshot={snapshot} subject={table.me!.subject} lang={table.lang} session={table.session}/>}
    <section className={'panel turn-state'+(active?' active':'')}><h2>{active?'C’est votre tour':combat?'En attente de votre tour':'Combat en préparation'}</h2>
      {character&&<HpBar character={character}/>}
      <ConditionList token={own} snapshot={snapshot} catalog={catalog}/>
      <Concentration table={table} token={own}/>
      <TurnEconomy snapshot={snapshot} token={own} lang={table.lang} module={module} editable send={(type,payload)=>table.game.send(type,{operation_id:op(),expected_version:snapshot.version,...payload})}
        onEndTurn={()=>table.game.send('combat.end_turn',{operation_id:op(),expected_version:snapshot.version})}/>
      <dl className="stats-grid"><div><dt>CA</dt><dd>{character?.ac??'—'}</dd></div>{!entry&&<div><dt>Déplacement</dt><dd>{character?.speed_ft?shown(metres(character.speed_ft)):'—'}</dd></div>}</dl>
      {character?.detail&&<Resources detail={character.detail}/>}
    </section>
    <section className="panel attack-panel" aria-label="Attaquer"><h2>Attaquer</h2>
      <fieldset className="targets"><legend>1. Cible</legend>{targets.length?targets.map(t=>{const b=ranges.bands[t.id];
        return <label key={t.id} className={'target'+(target===t.id?' chosen':'')+(b?.band==='out_of_range'?' out-of-range':'')}><input type="radio" name="target" value={t.id} checked={target===t.id} onChange={()=>setTarget(t.id)}/>{label(t.name)}
          {b&&<small className="range-note">{rangeNote(b,ranges.approximate)}</small>}<ConditionList token={t} snapshot={snapshot} catalog={catalog}/></label>;}):<p className="muted">Aucun ennemi visible.</p>}</fieldset>
      <RangeLine weapon={weapon} ranges={ranges}/>
      {blocked&&own&&chosen&&<AskGm table={table} user={own.id} target={chosen.id} weapon={weapon} request={request}/>}
      {own&&<OneClickRolls table={table} catalog={catalog} token={own} targets={targets} attacks target={target} onWeapon={setWeapon} exceptionFor={exceptionFor} rangeKey={rangeKey}/>}
    </section>
    <TellGm act={act} busy={table.busy}/>
    {/* Remise à zéro au clic, pas au « toggle » : celui-ci arrive après coup et effaçait l'arme déjà choisie. */}
    {own&&<details className="panel other-attack"><summary onClick={e=>{if((e.currentTarget.parentElement as HTMLDetailsElement).open)setRangeKey(k=>k+1);else setWeapon({label:''});}}>Autre jet d’attaque (bonus à saisir)</summary>
      <label>Arme ou sort, pour la portée<select value={weapon.label} onChange={e=>setWeapon(others.find(o=>o.label===e.target.value)||{label:''})}>
        <option value="">Sans portée</option>{others.map(o=><option key={o.label}>{o.label}</option>)}</select></label>
      <RulesRoll table={table} catalog={catalog} rollers={[own]} targets={targets} kinds={['attack_roll']} title="Jet d’attaque"
        range={{weapon,ranges,requests}}/>
    </details>}
    {recent.length>0&&<section className="panel"><h2>Derniers jets</h2><RollNotices notices={recent}/></section>}
    <section className="panel"><h2>Initiative</h2><Initiative snapshot={snapshot}/></section>
  </>;
}

/** YVE-537: an action without a rules roll goes to the GM as text, named for what it does, and says it was sent. */
function TellGm({act,busy}:{act:(text:string)=>Promise<boolean>|boolean;busy:boolean}){
  const [text,setText]=useState(''),[sent,setSent]=useState('');
  return <details className="panel tell-gm"><summary>Décrire mon action au MJ</summary>
    <p className="muted small">Une action sans jet de la fiche : le MJ la lit et décide.</p>
    <form onSubmit={async e=>{e.preventDefault();const said=text.trim();if(said&&await act(said)){setSent(said);setText('');}}}>
      <label>Mon action<textarea data-written-input rows={2} maxLength={2000} required value={text} onChange={e=>{setText(e.target.value);setSent('');}}/></label>
      <button disabled={busy||!text.trim()}>Envoyer au MJ</button></form>
    {sent&&<p className="small sent-to-gm" role="status">Envoyé au MJ : « {sent} »</p>}
  </details>;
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
