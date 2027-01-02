import {useEffect,useRef,useState} from 'react';
import {api} from '../api';
type Track={asset_ref:string;label:string;play_id:string;playing:boolean;started_at:number|null;position:number;loop:boolean;volume:number};
export type Stage={version:number;server_time:number;voice_enabled:boolean;image:{asset_ref:string;label:string;sources:any}|null;music:Track|null;voice:Track|null;npc:{card:Record<string,string>}|null};
const mediaFile=(base:string,ref:string)=>base+'/presentation/files/'+ref.split('/')[1];
function Sound({base,track,clock,consent,volume,label,oneShot=false,consentSince}:{base:string;track:Track|null;clock:number;consent:boolean;volume:number;label:string;oneShot?:boolean;consentSince:number|null}){
 const player=useRef<HTMLAudioElement>(null),[url,setUrl]=useState(''),[blocked,setBlocked]=useState(false),[retry,setRetry]=useState(0);
 const played=useRef(new Set<string>()),anchor=useRef({clock,received:performance.now()});
 useEffect(()=>{anchor.current={clock,received:performance.now()};},[clock]);
 useEffect(()=>{const abort=new AbortController();let object='';setUrl('');setBlocked(false);
  if(track&&consent)fetch(mediaFile(base,track.asset_ref),{credentials:'same-origin',headers:{'X-Voice-Consent':'true'},signal:abort.signal}).then(r=>{if(!r.ok)throw Error();return r.blob();}).then(blob=>{if(abort.signal.aborted)return;object=URL.createObjectURL(blob);setUrl(object);}).catch(()=>{if(!abort.signal.aborted)setBlocked(true);});
  return()=>{abort.abort();if(object)URL.revokeObjectURL(object);};
 },[base,track?.asset_ref,consent,retry]);
 useEffect(()=>{const audio=player.current;return()=>{if(audio){audio.pause();audio.removeAttribute('src');audio.load();}};},[url,consent]);
 const position=()=>Math.max(0,(track?.position||0)+(track?.playing&&track.started_at?anchor.current.clock+(performance.now()-anchor.current.received)/1000-track.started_at:0));
 useEffect(()=>{const audio=player.current;if(!audio||!url||!track||!consent)return;
  const play=()=>{audio.volume=Math.min(1,Math.max(0,volume*track.volume));audio.loop=track.loop;let desired=position();if(oneShot){if(consentSince===null||!track.started_at||track.started_at<=consentSince||played.current.has(track.play_id))return;desired=0;played.current.add(track.play_id);if(played.current.size>128)played.current.delete(played.current.values().next().value!);}if(Number.isFinite(audio.duration)){if(track.loop)desired%=audio.duration;else if(desired>=audio.duration){audio.pause();return;}}audio.currentTime=desired;if(track.playing)audio.play().catch(()=>setBlocked(true));else audio.pause();};
  if(audio.readyState>=1)play();else audio.addEventListener('loadedmetadata',play,{once:true});return()=>audio.removeEventListener('loadedmetadata',play);
 },[url,track?.play_id,track?.playing,consent,oneShot,consentSince]);
 useEffect(()=>{const audio=player.current;if(!audio||!track||!consent)return;audio.volume=Math.min(1,Math.max(0,volume*track.volume));audio.loop=track.loop;if(!oneShot&&track.playing&&!audio.paused&&Number.isFinite(audio.duration)){let desired=position();if(track.loop)desired%=audio.duration;if(Math.abs(audio.currentTime-desired)>2&&desired<audio.duration)audio.currentTime=desired;}},[clock,volume,track?.volume,track?.loop]);
 return <>{url&&consent&&<audio key={url} ref={player} src={url} preload="metadata" aria-label={label}/>} {blocked&&consent&&<button onClick={()=>{if(!url)setRetry(v=>v+1);else player.current?.play().then(()=>setBlocked(false)).catch(()=>{});}}>Activer {label.toLowerCase()}</button>}</>;
}
/** `quietWhenEmpty` : l'écran du joueur n'affiche rien tant que le MJ n'a diffusé aucune image (YVE-569) ; la télé et la console gardent leur message. */
export function PresentationView({session,immersive=false,quietWhenEmpty=false}:{session:string;immersive?:boolean;quietWhenEmpty?:boolean}){
 const base='/api/v1/sessions/'+session;
 const [stage,setStage]=useState<Stage|null>(null),[error,setError]=useState(false),[image,setImage]=useState(''),[consent,setConsent]=useState(false),[musicVolume,setMusicVolume]=useState(.6),[voiceVolume,setVoiceVolume]=useState(1);
 const fresh=useRef(0),csrf=useRef(''),inFlight=useRef<Promise<Stage>|null>(null),readAbort=useRef<AbortController|null>(null),audioAttempt=useRef(0);
 const [enabling,setEnabling]=useState(false),[consentSince,setConsentSince]=useState<number|null>(null);
 function suspend(){audioAttempt.current++;setConsent(false);setConsentSince(null);setEnabling(false);setStage(null);setError(true);}
 function readStage():Promise<Stage>{if(inFlight.current)return inFlight.current;const controller=new AbortController();readAbort.current=controller;const timeout=setTimeout(()=>controller.abort(),15000);const pending=api(base+'/presentation',{signal:controller.signal}).finally(()=>{clearTimeout(timeout);if(inFlight.current===pending)inFlight.current=null;});inFlight.current=pending;return pending;}
 async function sounds(checked:boolean){const attempt=++audioAttempt.current;setConsent(false);setConsentSince(null);if(!checked){setEnabling(false);return;}setEnabling(true);try{if(inFlight.current)await inFlight.current.catch(()=>{});const value=await readStage();if(attempt===audioAttempt.current){fresh.current=Date.now();setStage(value);setError(false);setConsentSince(value.server_time);setConsent(true);}}catch{if(attempt===audioAttempt.current)suspend();}finally{if(attempt===audioAttempt.current)setEnabling(false);}}
 useEffect(()=>{let stopped=false,timer:ReturnType<typeof setTimeout>;
  const poll=async()=>{try{const value=await readStage();if(!stopped){fresh.current=Date.now();setStage(value);setError(false);}}catch{if(!stopped)suspend();}finally{if(!stopped)timer=setTimeout(poll,1500);}};
  void poll();const stale=setInterval(()=>{if(Date.now()-fresh.current>15000)suspend();},1000);return()=>{stopped=true;audioAttempt.current++;clearTimeout(timer);clearInterval(stale);readAbort.current?.abort();};
 },[base]);
 useEffect(()=>{if(!immersive)return;let stopped=false;api('/auth/me').then(v=>{if(!stopped)csrf.current=v.csrf_token;}).catch(()=>{});const timer=setInterval(()=>{if(csrf.current)api(base+'/heartbeat',{method:'POST',body:'{}'},csrf.current).catch(()=>suspend());},30000);return()=>{stopped=true;clearInterval(timer);};},[base,immersive]);
 useEffect(()=>{const abort=new AbortController();let object='';setImage('');if(stage?.image)fetch(mediaFile(base,stage.image.asset_ref),{credentials:'same-origin',signal:abort.signal}).then(r=>{if(!r.ok)throw Error();return r.blob();}).then(blob=>{if(abort.signal.aborted)return;object=URL.createObjectURL(blob);setImage(object);}).catch(()=>{if(!abort.signal.aborted)setImage('');});return()=>{abort.abort();if(object)URL.revokeObjectURL(object);};},[base,stage?.image?.asset_ref]);
 return <section className={immersive?'stage immersive'+(consent?'':' awaiting-consent'):'stage embedded'} aria-label="Écran partagé">
  {image?<img className="stage-image" src={image} alt={stage?.image?.label||'Image diffusée'}/>:(error||!quietWhenEmpty)&&<div className="stage-empty">{error?'Diffusion suspendue. Vérifiez votre connexion et votre accès à la session.':'Le MJ prépare la scène…'}</div>}
  {stage?.npc&&<article className="stage-card"><h2>{stage.npc.card.name}</h2>{['role','appearance','body'].map(key=>stage.npc!.card[key]&&<p key={key}>{stage.npc!.card[key]}</p>)}</article>}
  <div className="stage-controls"><label className="check"><input type="checkbox" checked={consent||enabling} onChange={e=>void sounds(e.target.checked)}/>Activer les sons sur cet appareil</label>{enabling&&<span role="status">Activation du son…</span>}{consent&&<><label>Volume de la musique<input type="range" min="0" max="1" step=".05" value={musicVolume} onChange={e=>setMusicVolume(Number(e.target.value))}/></label><label>Volume des voix<input type="range" min="0" max="1" step=".05" value={voiceVolume} onChange={e=>setVoiceVolume(Number(e.target.value))}/></label></>}
  {immersive?<><button onClick={()=>document.fullscreenElement?document.exitFullscreen():document.documentElement.requestFullscreen().catch(()=>{})}>Plein écran</button><a href={'/sessions/'+session}>Retour à la table</a></>:<a href={'/sessions/'+session+'/screen'} target="_blank" rel="noopener">Ouvrir la vue de projection ↗</a>}</div>
  <Sound base={base} track={stage?.music||null} clock={stage?.server_time||0} consent={consent} consentSince={consentSince} volume={musicVolume} label="La musique"/><Sound base={base} track={stage?.voice||null} clock={stage?.server_time||0} consent={consent} consentSince={consentSince} volume={voiceVolume} label="La voix" oneShot/>
  {stage?.image?.sources&&<div className="stage-credit">{[stage.image.sources].flat().map((s:any,i:number)=><span key={i}>{typeof s.attribution==='string'?s.attribution:s.attribution?.fr||s.attribution?.en||''} {typeof s.license==='string'?s.license:''}</span>)}</div>}
 </section>;
}
