/** Pupitre d'ambiance : curseurs (PA-5), pupitre du MJ humain (PA-8, PA-9) et son d'un joueur à distance (PA-6). */
import {useEffect,useRef,useState} from 'react';
import {mixer} from '../audio/mixer';
import type {Levels} from '../audio/mixer';
import {api} from '../api';
import {AMBIANCE_LABELS,ambianceOf,useAmbiance,useDeviceLevels,useLibrary,useMusicSource,useUniverseMusic} from '../hooks/useAmbiance';
import {op} from '../modes';
import type {Table} from '../hooks/useTable';

const SLIDERS:[keyof Levels,string][]=[['music','Musique'],['sfx','Bruitages'],['voice','Voix']];

/** Trois curseurs indépendants ; `commit` reçoit la valeur après un court délai (une commande, pas cent). */
export function Sliders({levels,commit,label}:{levels:Levels;commit:(levels:Levels)=>void;label:string}){
  const [draft,setDraft]=useState(levels),timer=useRef<ReturnType<typeof setTimeout>|undefined>(undefined);
  // Le délai écoulé, on envoie avec la version la plus récente de la table, pas celle du moment du geste.
  const latest=useRef(commit);latest.current=commit;
  useEffect(()=>{setDraft(levels);},[levels.music,levels.sfx,levels.voice]);
  useEffect(()=>()=>clearTimeout(timer.current),[]);
  const change=(key:keyof Levels,value:number)=>{const next={...draft,[key]:value};setDraft(next);clearTimeout(timer.current);timer.current=setTimeout(()=>latest.current(next),250);};
  return <fieldset className="ambiance-sliders"><legend>{label}</legend>
    {SLIDERS.map(([key,name])=><label key={key}><span>{name}</span>
      <input type="range" min={0} max={100} step={5} value={draft[key]} aria-label={`${name} (${label})`} onChange={e=>change(key,Number(e.target.value))}/>
      <output>{draft[key]}</output></label>)}
  </fieldset>;
}

/** PA-8 : choisir une ambiance ou une piste, déclencher un bruitage, couper ou relancer la musique, verrouiller ;
 * régler les curseurs de la TV (PA-6). Réservé au MJ humain : le serveur refuse tout autre rôle. */
export function AmbianceConsole({table}:{table:Table}){
  const {game}=table;
  const ambiance=ambianceOf(game.snapshot);
  const library=useLibrary(table,true);
  const universe=useUniverseMusic(table)||[];
  const set=(payload:Record<string,unknown>)=>game.send('ambiance.audio',{operation_id:op(),expected_version:game.snapshot!.version,...payload});
  const music=library?.items.filter(t=>t.kind==='music')||[],sfx=library?.items.filter(t=>t.kind==='sfx')||[];
  const current=AMBIANCE_LABELS[ambiance.ambiance]||ambiance.ambiance;
  return <section className="panel ambiance-console" aria-label="Pupitre d’ambiance">
    <div className="section-title"><h2>Pupitre d’ambiance</h2>
      <span role="status">{ambiance.music==='stopped'?'Musique coupée':ambiance.track?.startsWith('music/')?`♪ ${universe.find(t=>t.id===ambiance.track)?.title||'Morceau de l’univers'}`:`♪ ${current}`}{ambiance.locked?' · 🔒 verrouillée':ambiance.manual?' · choix du MJ':ambiance.scene_id?' · scène préparée':' · automatique'}</span></div>
    <div className="ambiance-choices" role="group" aria-label="Ambiance">
      {Object.entries(AMBIANCE_LABELS).map(([id,name])=><button key={id} className={id===ambiance.ambiance?'current':'secondary'} aria-pressed={id===ambiance.ambiance&&!ambiance.track} onClick={()=>set({ambiance:id})}>♪ {name}</button>)}
    </div>
    {(music.length>0||universe.length>0)&&<label>Piste<select value={ambiance.track||''} onChange={e=>set(e.target.value?{track:e.target.value}:{ambiance:ambiance.ambiance})}>
      <option value="">Selon l’ambiance</option>
      {universe.length>0&&<optgroup label="Musique de l’univers">{universe.map(t=><option key={t.id} value={t.id}>{t.title}{t.song?` · chanson (${(t.song.lang||'').toUpperCase()})`:''}{t.status==='to_review'?' · à écouter':''}</option>)}</optgroup>}
      {music.length>0&&<optgroup label="Bibliothèque libre">{music.map(t=><option key={t.id} value={t.id}>{t.title} · {t.author}</option>)}</optgroup>}
    </select></label>}
    {universe.some(t=>t.status==='to_review')&&<p className="muted small">« À écouter » : morceau généré pas encore validé dans le Studio, jouable quand même.</p>}
    <div className="controls">
      <button className="secondary" onClick={()=>set({music:ambiance.music==='stopped'?'playing':'stopped'})}>{ambiance.music==='stopped'?'Relancer la musique':'Couper la musique'}</button>
      <button className={ambiance.locked?'':'secondary'} aria-pressed={ambiance.locked} onClick={()=>set({locked:!ambiance.locked})}>{ambiance.locked?'Libérer l’ambiance':'Verrouiller l’ambiance'}</button>
    </div>
    {ambiance.locked&&<p className="muted small">Ambiance verrouillée : ni les changements de mode ni le MJ IA ne la changent jusqu’à sa libération.</p>}
    {sfx.length>0&&<div className="ambiance-sfx" role="group" aria-label="Bruitages">{sfx.map(t=><button key={t.id} className="quiet small" onClick={()=>game.send('ambiance.sfx',{operation_id:op(),track:t.id})}>🔊 {t.title}</button>)}</div>}
    {!library&&<p className="muted small">Bibliothèque sonore indisponible : la partie continue sans musique.</p>}
    <Sliders label="Télé" levels={ambiance.tv} commit={tv=>set({tv})}/>
    <MusicSource table={table} set={set}/>
  </section>;
}

type Sources={sources:{id:string;available:boolean}[];players:{id:string;name:string;available:boolean}[]};

/** Lot 4 (PA-11 à PA-13) : la source musicale de la partie, choisie par l'hôte. La bibliothèque libre par défaut ;
 * Music Assistant seulement si le déploiement l'a configuré ; Deezer n'est pas proposé (vérification défavorable). */
function MusicSource({table,set}:{table:Table;set:(payload:Record<string,unknown>)=>void}){
  const ambiance=ambianceOf(table.game.snapshot);
  const status=useMusicSource(table,'default');
  const [options,setOptions]=useState<Sources|null>(null);
  useEffect(()=>{
    if(!table.ready)return;
    let active=true;
    api(`${table.base}/ambiance/sources`).then(value=>{if(active&&Array.isArray(value?.sources))setOptions(value);}).catch(()=>{});
    return()=>{active=false;};
  },[table.ready,table.base]);
  const assistant=options?.sources.find(s=>s.id==='music_assistant');
  if(!assistant&&ambiance.source==='library')return null;
  const value=ambiance.source==='music_assistant'?`ma:${ambiance.player||''}`:'library';
  const choose=(next:string)=>set(next==='library'?{source:'library'}:{source:'music_assistant',player:next.slice(3)});
  return <div className="music-source">
    <label>Source musicale<select value={value} onChange={e=>choose(e.target.value)}>
      <option value="library">Bibliothèque libre (TV et écrans)</option>
      {options?.players.map(p=><option key={p.id} value={`ma:${p.id}`} disabled={!p.available&&value!==`ma:${p.id}`}>Music Assistant · {p.name}{p.available?'':' (indisponible)'}</option>)}
      {ambiance.source==='music_assistant'&&!options?.players.some(p=>p.id===ambiance.player)&&<option value={value}>Music Assistant · {ambiance.player}</option>}
    </select></label>
    {ambiance.source==='music_assistant'&&<p className="muted small" role="status">{status.status==='unavailable'
      ?'Music Assistant ne répond pas : la TV joue la bibliothèque.'
      :'La musique joue sur l’enceinte de la pièce ; la TV garde les bruitages et les voix. Les joueurs à distance gardent leur son.'}</p>}
  </div>;
}

/** Joueur à distance : le son d'ambiance sur son appareil, avec ses propres curseurs (sans effet sur la télé). */
export function RemoteSound({table,busy}:{table:Table;busy?:()=>boolean}){
  const device=useDeviceLevels(table.session);
  const sound=useAmbiance(table,'default',device.enabled,device.levels,undefined,busy);
  // Réglage retrouvé après un rechargement : le navigateur exige un nouveau geste avant de jouer.
  const [primed,setPrimed]=useState(mixer.primed);
  return <section className="panel remote-sound" aria-label="Son sur cet appareil">
    <label className="check"><input type="checkbox" checked={device.enabled} onChange={e=>{if(e.target.checked){mixer.enable(true);setPrimed(true);}device.setEnabled(e.target.checked);}}/>🔊 Ambiance sur cet appareil (jeu à distance)</label>
    {device.enabled&&!primed&&<button className="secondary" onClick={()=>{mixer.enable(true);setPrimed(true);}}>▶ Activer le son</button>}
    {device.enabled&&<Sliders label="Cet appareil" levels={device.levels} commit={device.setLevels}/>}
    {sound.credit&&<small className="credit">♪ {sound.credit}</small>}
  </section>;
}
