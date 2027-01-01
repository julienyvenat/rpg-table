/** Saisie vocale (CDC Saisie vocale avec Whisper, lot 2) : un bouton qu'on maintient pour parler, la phrase part à la table
 * qui la fait transcrire par rpg-media (SV-1, SV-2). Le texte revient avant tout envoi : on le corrige ou on l'annule (SV-7),
 * sauf si le joueur a choisi l'envoi direct. Service saturé ou en panne : reconnaissance vocale du navigateur, sinon clavier,
 * avec un message court (SV-11) ; le clavier reste toujours disponible. L'audio ne vit qu'en mémoire : jamais gardé ici.
 * Lot 3 (SV-5) : avant le premier envoi à l'extérieur de la séance, le joueur est prévenu et choisit ; la table garde sa
 * réponse, le navigateur ne l'envoie jamais avec l'audio. Refus : navigateur, sinon clavier. */
import {useCallback,useEffect,useRef,useState} from 'react';
import {api} from '../api';
import type {Table} from '../hooks/useTable';

const MAX_MS=28000,MIN_BYTES=800,MAX_BYTES=2*1024*1024;
type Phase='idle'|'recording'|'sending'|'browser'|'ask';
type Notice=''|'denied'|'nomic'|'short'|'tooLong'|'invalid'|'quota'|'nothing'|'keyboard'|'listening';
const TEXT={
  fr:{hold:'🎤 Maintenir pour parler',recording:'🎙 Parlez… relâchez pour finir',sending:'Transcription…',browser:'🎙 Je vous écoute · toucher pour arrêter',
    direct:'Envoyer directement ce que je dis, sans le relire',
    denied:'Le micro est refusé par votre navigateur. Autorisez-le pour ce site, ou écrivez au clavier.',nomic:'Aucun micro n’a été trouvé. Écrivez au clavier.',
    short:'Trop court : maintenez le bouton pendant que vous parlez.',tooLong:'Phrase trop longue. Dites-la en plus court, ou écrivez-la.',
    invalid:'L’enregistrement n’a pas pu être lu. Écrivez au clavier.',quota:'Trop de phrases dictées à la suite. Écrivez au clavier un instant.',
    nothing:'Rien n’a été compris. Réessayez, ou écrivez au clavier.',keyboard:'La dictée est indisponible pour le moment. Écrivez au clavier.',
    listening:'La dictée est occupée : parlez de nouveau, le navigateur vous écoute.',
    check:'Vérifiez ce que vous avez dit',heard:'Phrase dictée',send:'Envoyer',cancel:'Annuler',
    external:'Le PC de la table est occupé. Pour cette séance, votre voix peut partir à un service extérieur payant (OpenRouter), avec votre clé et sous vos plafonds. Sinon, le navigateur ou le clavier prend le relais.',
    accept:'Accepter pour cette séance',refuse:'Non merci'},
  en:{hold:'🎤 Hold to speak',recording:'🎙 Speak… release to finish',sending:'Transcribing…',browser:'🎙 Listening · tap to stop',
    direct:'Send what I say straight away, without checking',
    denied:'Your browser refused the microphone. Allow it for this site, or type instead.',nomic:'No microphone was found. Type instead.',
    short:'Too short: hold the button while you speak.',tooLong:'Sentence too long. Say it shorter, or type it.',
    invalid:'The recording could not be read. Type instead.',quota:'Too many dictated sentences in a row. Type for a moment.',
    nothing:'Nothing was understood. Try again, or type.',keyboard:'Dictation is unavailable right now. Type instead.',
    listening:'Dictation is busy: speak again, your browser is listening.',
    check:'Check what you said',heard:'Dictated sentence',send:'Send',cancel:'Cancel',
    external:'The table’s PC is busy. For this session, your voice can go to an outside paid service (OpenRouter), with your key and within your limits. Otherwise, your browser or the keyboard takes over.',
    accept:'Accept for this session',refuse:'No thanks'},
};
type Words=typeof TEXT.fr;
type Recognizer={start:()=>void;stop:()=>void;onresult:((e:any)=>void)|null;onend:(()=>void)|null;onerror:(()=>void)|null;lang:string;continuous:boolean;interimResults:boolean};
const recognizer=():(new()=>Recognizer)|null=>{const w=window as any;return w.SpeechRecognition||w.webkitSpeechRecognition||null;};
const MIMES=['audio/webm;codecs=opus','audio/webm','audio/mp4','audio/ogg;codecs=opus'];

function base64(blob:Blob):Promise<string>{
  return new Promise((resolve,reject)=>{const reader=new FileReader();reader.onload=()=>resolve(String(reader.result).split(',')[1]||'');reader.onerror=()=>reject(reader.error);reader.readAsDataURL(blob);});
}

const DIRECT_EVENT='rpg-table:direct-send';
/** Réglage par joueur : envoi direct sans vérification (SV-7). Gardé dans ce navigateur, pour ce compte. */
export function useDirectSend(subject:string|undefined):[boolean,(value:boolean)=>void]{
  const key='rpg-table-dictation-direct:'+(subject||'');
  const read=()=>{try{return localStorage.getItem(key)==='1';}catch{return false;}};
  const [direct,setDirect]=useState(read);
  useEffect(()=>setDirect(read()),[key]);  // eslint-disable-line react-hooks/exhaustive-deps
  // Le champ du bas et ☰ Réglages (YVE-552) lisent le même réglage en même temps : un changement prévient l'autre.
  useEffect(()=>{const sync=()=>setDirect(read());window.addEventListener(DIRECT_EVENT,sync);return()=>window.removeEventListener(DIRECT_EVENT,sync);},[key]);  // eslint-disable-line react-hooks/exhaustive-deps
  return [direct,value=>{setDirect(value);try{localStorage.setItem(key,value?'1':'0');}catch{/* stockage refusé : valable pour cet écran seulement */}window.dispatchEvent(new Event(DIRECT_EVENT));}];
}

/** Maintenir pour parler. `onText` reçoit la phrase transcrite (service de la table ou, en repli, navigateur). */
export function useDictation(table:Pick<Table,'base'|'lang'|'me'>,onText:(text:string)=>void){
  const [phase,setPhaseState]=useState<Phase>('idle'),[notice,setNotice]=useState<Notice>('');
  const state=useRef<Phase>('idle'),wanted=useRef(false),recorder=useRef<any>(null),stream=useRef<MediaStream|null>(null),timer=useRef<ReturnType<typeof setTimeout>|undefined>(undefined),listener=useRef<Recognizer|null>(null),held=useRef<Blob|null>(null);
  const keep=useRef(onText);keep.current=onText;
  const setPhase=(value:Phase)=>{state.current=value;setPhaseState(value);};
  const release=()=>{clearTimeout(timer.current);stream.current?.getTracks().forEach(track=>track.stop());stream.current=null;};
  useEffect(()=>()=>{wanted.current=false;held.current=null;release();listener.current?.stop();if(recorder.current?.state==='recording'){recorder.current.onstop=null;recorder.current.stop();}},[]);

  /** SV-11 : le service ne répond pas, la reconnaissance du navigateur prend le relais, sinon le clavier. */
  const browser=useCallback((unavailable:boolean)=>{
    const Speech=recognizer();
    if(!Speech){setNotice('keyboard');setPhase('idle');return;}
    try{
      const voice=new Speech();voice.lang=table.lang==='en'?'en-US':'fr-FR';voice.continuous=false;voice.interimResults=false;
      voice.onresult=e=>{let said='';for(let i=e.resultIndex;i<e.results.length;i++)if(e.results[i].isFinal)said+=e.results[i][0].transcript;if(said.trim())keep.current(said.trim());};
      voice.onend=()=>{listener.current=null;setPhase('idle');};
      voice.onerror=()=>{listener.current=null;setNotice('keyboard');setPhase('idle');};
      listener.current=voice;setPhase('browser');setNotice(unavailable?'listening':'');voice.start();
    }catch{listener.current=null;setNotice('keyboard');setPhase('idle');}
  },[table.lang]);

  const send=async(blob:Blob)=>{
    setPhase('sending');
    try{
      const result=await api(table.base+'/transcription',{method:'POST',body:JSON.stringify({lang:table.lang,audio:await base64(blob)})},table.me?.csrf_token);
      const said=typeof result?.text==='string'?result.text.trim():'';
      if(said)keep.current(said);else setNotice('nothing');
      setPhase('idle');
    }catch(error){
      const {message,status}=error as {message?:string;status?:number};
      if(message==='audio_too_large'||message==='audio_too_long'){setNotice('tooLong');setPhase('idle');}
      else if(message==='audio_invalid'){setNotice('invalid');setPhase('idle');}
      else if(message==='transcription_quota_exceeded'||status===429){setNotice('quota');setPhase('idle');}
      else if(status===401||status===403){setNotice('keyboard');setPhase('idle');}
      else if(message==='external_consent_needed'){held.current=blob;setPhase('ask');}  // la phrase attend la réponse, en mémoire
      else browser(true);  // saturé, en panne, hub injoignable, réseau coupé : le navigateur prend le relais
    }
  };

  const finish=async(blob:Blob)=>{
    if(blob.size<MIN_BYTES){setNotice('short');setPhase('idle');return;}
    if(blob.size>MAX_BYTES){setNotice('tooLong');setPhase('idle');return;}
    await send(blob);
  };

  const stop=useCallback(()=>{
    wanted.current=false;clearTimeout(timer.current);
    if(recorder.current?.state==='recording')recorder.current.stop();
  },[]);
  const start=useCallback(async()=>{
    if(state.current!=='idle')return;
    wanted.current=true;setNotice('');
    const Recorder=(window as any).MediaRecorder;
    if(!navigator.mediaDevices?.getUserMedia||!Recorder){wanted.current=false;browser(false);return;}
    setPhase('recording');
    let media:MediaStream;
    try{media=await navigator.mediaDevices.getUserMedia({audio:true});}
    catch(error){wanted.current=false;const name=(error as Error).name;setNotice(name==='NotAllowedError'||name==='SecurityError'?'denied':'nomic');setPhase('idle');return;}
    if(!wanted.current){media.getTracks().forEach(track=>track.stop());setPhase('idle');return;}  // relâché avant l'ouverture du micro
    stream.current=media;
    const mime=MIMES.find(type=>Recorder.isTypeSupported?.(type)),chunks:Blob[]=[];
    try{
      const rec=new Recorder(media,mime?{mimeType:mime}:undefined);
      rec.ondataavailable=(e:BlobEvent)=>{if(e.data?.size)chunks.push(e.data);};
      rec.onstop=()=>{release();void finish(new Blob(chunks,{type:rec.mimeType||mime||'audio/webm'}));};
      recorder.current=rec;rec.start();timer.current=setTimeout(stop,MAX_MS);
    }catch{release();wanted.current=false;browser(false);}
  // eslint-disable-next-line react-hooks/exhaustive-deps
  },[browser,stop,table.base,table.lang,table.me?.csrf_token]);
  const cancelBrowser=useCallback(()=>listener.current?.stop(),[]);
  /** SV-5 : réponse du joueur, gardée par la table pour la séance. Accepté : la même phrase repart ; refusé : navigateur. */
  const answer=async(external:boolean)=>{
    const blob=held.current;held.current=null;
    if(!blob||state.current!=='ask')return;
    setPhase('sending');
    try{await api(table.base+'/transcription/consent',{method:'PUT',body:JSON.stringify({external})},table.me?.csrf_token);}
    catch{browser(true);return;}
    if(external)await send(blob);else browser(true);
  };
  return {phase,notice,start,stop,cancelBrowser,answer};
}

export const dictationText=(lang:'fr'|'en'):Words=>TEXT[lang];

/** Le bouton, avec son message court sous lui. */
export function MicButton({table,onText,disabled=false,className='secondary',compact=false}:{table:Table;onText:(text:string)=>void;disabled?:boolean;className?:string;compact?:boolean}){
  const words=TEXT[table.lang],dictation=useDictation(table,onText),{phase}=dictation;
  const label=phase==='recording'?words.recording:phase==='sending'?words.sending:phase==='browser'?words.browser:words.hold;
  return <>
    <button type="button" className={className+' mic-button'} aria-pressed={phase==='recording'||phase==='browser'} disabled={disabled||phase==='sending'||phase==='ask'}
      onPointerDown={event=>{if(event.button!==0||phase!=='idle')return;event.preventDefault();try{event.currentTarget.setPointerCapture(event.pointerId);}catch{/* pas de capture : le relâchement hors du bouton arrête quand même */}void dictation.start();}}
      onPointerUp={dictation.stop} onPointerCancel={dictation.stop} onContextMenu={event=>event.preventDefault()}
      onKeyDown={event=>{if((event.key===' '||event.key==='Enter')&&!event.repeat&&phase==='idle'){event.preventDefault();void dictation.start();}}}
      onKeyUp={event=>{if(event.key===' '||event.key==='Enter'){event.preventDefault();dictation.stop();}}}
      onClick={()=>{if(phase==='browser')dictation.cancelBrowser();}}
      {...(compact?{'aria-label':label,title:label}:{})}>{compact?(phase==='idle'?'◉':'●'):label}</button>
    <span className="mic-notice muted small" role="status" aria-live="polite">{dictation.notice?words[dictation.notice]:''}</span>
    {phase==='ask'&&<div className="external-consent" role="alertdialog" aria-label={words.external}><p>{words.external}</p>
      <div className="controls"><button type="button" autoFocus onClick={()=>void dictation.answer(true)}>{words.accept}</button><button type="button" className="quiet" onClick={()=>void dictation.answer(false)}>{words.refuse}</button></div></div>}
  </>;
}

/** SV-7 : la phrase entendue, à corriger avant l'envoi, ou à annuler (rien ne part). */
export function HeardCheck({lang,value,onChange,onSend,onCancel,busy,label}:{lang:'fr'|'en';value:string;onChange:(text:string)=>void;onSend:()=>void;onCancel:()=>void;busy:boolean;label?:string}){
  const words=TEXT[lang];
  return <div className="heard-check" role="group" aria-label={words.check}>
    <label>{words.heard}<textarea data-heard rows={2} maxLength={2000} lang={lang} value={value} onChange={event=>onChange(event.target.value)}/></label>
    <div className="controls"><button type="button" disabled={busy||!value.trim()} onClick={onSend}>{label||words.send}</button><button type="button" className="quiet" onClick={onCancel}>{words.cancel}</button></div>
  </div>;
}
