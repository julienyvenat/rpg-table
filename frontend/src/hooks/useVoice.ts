/** GM voice (lot 5): text is already on screen; audio follows sentence by sentence.
 * The server routes: public lines play on the TV, a private line only on its recipient's declared private audio.
 * rpg-media (Piper) synthesises each sentence; if it is down or slow, this device's browser voice takes over (VOX-2). */
import {useEffect,useRef,useState} from 'react';
import type {Event} from '../types';
import type {Table} from './useTable';
import {mixer} from '../audio/mixer';

export type VoiceSource='piper'|'browser'|'';
const TIMEOUT=5000;
const NPC_WHISPER=/^[^\n]{1,200} : « [\s\S]+ »$/;

/** The GM lines this screen may voice; the server re-checks every request. */
export function speakable(event:Event,view:'default'|'tv',subject:string,gms:Set<string>){
  const p=event.payload||{};
  if(p.retracted)return '';
  if(view==='tv'){
    if(event.type==='narration.published'&&event.visibility!=='gm')return p.text as string;
    if(event.type==='agent.narration'&&event.visibility!=='gm')return p.data?.text as string;
    if(event.type==='recap.published'&&event.visibility!=='gm')return p.text as string;
    if(event.type==='chat.message'&&!p.to&&gms.has(p.actor_sub))return p.text as string;
    return '';
  }
  return event.type==='chat.message'&&p.to===subject&&p.actor_sub!==subject?p.text as string:'';
}

/** Same split as the server, used only when the server cannot even list the sentences. */
const split=(text:string)=>text.match(/[^.!?…]+(?:[.!?…]+(?:[\s  ]?["'»”)])*|$)/g)?.map(s=>s.trim()).filter(Boolean)||[];

/** Pupitre d'ambiance (PA-7) : toute voix lue passe par ici ; la musique baisse au début et remonte à la fin. */
async function voiced(read:()=>Promise<void>){
  mixer.voiceStart();
  try{await read();}finally{mixer.voiceEnd();}
}

function browserSay(text:string,signal:AbortSignal){
  return voiced(()=>new Promise<void>(resolve=>{
    if(!('speechSynthesis' in window)||signal.aborted)return resolve();
    const utterance=new SpeechSynthesisUtterance(text);utterance.lang='fr-FR';utterance.volume=mixer.voiceVolume();
    utterance.onend=()=>resolve();utterance.onerror=()=>resolve();
    signal.addEventListener('abort',()=>{speechSynthesis.cancel();resolve();});
    speechSynthesis.speak(utterance);
  }));
}

/** Prefetched while the previous sentence plays: its failure is handled when awaited, never left unhandled. */
function prefetch(url:string,signal:AbortSignal){
  const result=fetchAudio(url,signal);result.catch(()=>{});
  return result;
}

async function fetchAudio(url:string,signal:AbortSignal,limit=TIMEOUT){
  const timeout=new AbortController(),timer=setTimeout(()=>timeout.abort(),limit);
  const abort=()=>timeout.abort();signal.addEventListener('abort',abort);
  try{
    const response=await fetch(url,{credentials:'same-origin',headers:{'X-Voice-Consent':'true'},signal:timeout.signal});
    if(!response.ok)throw new Error(String(response.status));
    return await response.blob();
  }finally{clearTimeout(timer);signal.removeEventListener('abort',abort);}
}

function play(blob:Blob,signal:AbortSignal){
  return voiced(()=>new Promise<void>((resolve,reject)=>{
    const url=URL.createObjectURL(blob),audio=new Audio(url);audio.volume=mixer.voiceVolume();
    const done=()=>{URL.revokeObjectURL(url);resolve();};
    audio.onended=done;audio.onerror=()=>{URL.revokeObjectURL(url);reject(new Error('play'));};
    signal.addEventListener('abort',()=>{audio.pause();done();});
    audio.play().catch(error=>{URL.revokeObjectURL(url);reject(error);});
  }));
}

/** Reads each new GM line once, in order. `enabled` is the local consent ("Activer le son" / private audio). */
export function useVoice(table:Table,view:'default'|'tv',enabled:boolean){
  const {game,context,base}=table;
  const [source,setSource]=useState<VoiceSource>(''),[speaking,setSpeaking]=useState(false);
  const queue=useRef<Event[]>([]),seen=useRef(new Set<string>()),running=useRef(false),start=useRef<number|null>(null);
  const controller=useRef(new AbortController());
  const gms=new Set((context?.participants||[]).filter(p=>p.role==='gm').map(p=>p.subject));
  const subject=context?.subject||'';
  // Only lines arriving after the screen opened: a reconnection never replays the whole story aloud.
  useEffect(()=>{if(start.current===null&&game.snapshot)start.current=game.snapshot.last_seq;},[game.snapshot]);
  useEffect(()=>{if(!enabled){controller.current.abort();controller.current=new AbortController();queue.current=[];if('speechSynthesis' in window)speechSynthesis.cancel();}},[enabled]);
  useEffect(()=>{
    if(start.current===null)return;
    // Lines received while the sound is off are only shown: turning it on never reads the backlog.
    const voiced=enabled&&Boolean(context?.voice_enabled);
    for(const event of game.events){
      const id=event.event_id;
      if(!id||seen.current.has(id))continue;
      seen.current.add(id);
      if(voiced&&(event.seq||0)>start.current&&speakable(event,view,subject,gms))queue.current.push(event);
    }
    if(!voiced||running.current||!queue.current.length)return;
    running.current=true;
    const signal=controller.current.signal;
    (async()=>{
      try{
        while(queue.current.length&&!signal.aborted){
          const event=queue.current.shift()!,text=speakable(event,view,subject,gms);
          setSpeaking(true);
          const suffix=view==='tv'?'?view=tv':'';
          // Identité des PNJ (S-1 à S-6) : la voix du PNJ (réplique enregistrée, cri, voix clonée attendue au plus
          // wait_ms) ; un chuchotement d'un PNJ s'écrit « Nom : « … » ». Sinon, ou en cas d'échec : voix du narrateur (S-4).
          const npc=event.payload?.npc,whisper=event.type==='chat.message'&&event.payload?.to&&NPC_WHISPER.test(text);
          if(npc&&['line','cry','live'].includes(npc.voice)||whisper){
            try{const blob=await fetchAudio(`${base}/npc/${event.event_id}/audio${suffix}`,signal,(Number(npc?.wait_ms)||0)+TIMEOUT);setSource('piper');await play(blob,signal);continue;}
            catch{/* pas de voix du PNJ pour cet appareil : voix du narrateur ci-dessous */}
          }
          // Préparation du scénario (PS-2, PS-9) : une narration ou une réplique préparée a sa voix enregistrée.
          const recorded=event.payload?.prepared?.voice;
          if(recorded&&typeof recorded.element_id==='string'){
            try{const blob=await fetchAudio(`${base}/scenes/files/${recorded.element_id.replace('prepared/','')}/${Number(recorded.index)||0}${suffix}`,signal);setSource('piper');await play(blob,signal);continue;}
            catch{/* fichier absent ou lecture refusée : voix directe ci-dessous */}
          }
          let parts:string[]|null=null;
          try{
            const response=await fetch(`${base}/voice/${event.event_id}${suffix}`,{credentials:'same-origin'});
            if(response.ok)parts=(await response.json()).sentences;
            else if([403,404,409].includes(response.status))continue; // not for this device, or voice off: text only
          }catch{/* network: browser voice below */}
          const sentences=parts||split(text);
          // Prefetch the next sentence while the current one plays; the first failure hands over to the browser.
          let pending:Promise<Blob>|null=parts?prefetch(`${base}/voice/${event.event_id}/0${suffix}`,signal):null;
          for(let i=0;i<sentences.length&&!signal.aborted;i++){
            let blob:Blob|null=null;
            if(pending){try{blob=await pending;}catch{blob=null;}}
            pending=blob&&i+1<sentences.length?prefetch(`${base}/voice/${event.event_id}/${i+1}${suffix}`,signal):null;
            if(blob){try{setSource('piper');await play(blob,signal);continue;}catch{/* autoplay or decoding: browser voice */}}
            pending=null;setSource('browser');
            await browserSay(sentences[i],signal);
          }
        }
      }finally{running.current=false;setSpeaking(false);}
    })();
  },[game.events,enabled,context?.voice_enabled,view,subject,base]);
  useEffect(()=>()=>{controller.current.abort();},[]);
  return {source,speaking,available:Boolean(context?.voice_enabled)};
}
