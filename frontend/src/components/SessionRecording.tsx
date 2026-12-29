/** Saisie vocale, lot 5 (SV-12 à SV-14) : transcription de la séance après coup.
 *  Désactivée par défaut ; le MJ la propose, chaque joueur présent accepte ou refuse sur son écran, un refus l'arrête pour
 *  toute la séance. Tant qu'elle tourne, tous les écrans le montrent. Les écrans entrés dans le chat vocal envoient leur
 *  micro par morceaux d'une minute ; le texte, fait la nuit, n'est lisible que du MJ. */
import {useCallback,useEffect,useRef,useState} from 'react';
import {api} from '../api';
import type {VoiceChat} from '../voice/voiceChat';
import type {Table} from '../hooks/useTable';

type Lang='en'|'fr';
const STATES=['off','asking','waiting','on','refused','closed'];
type Recording={state:'off'|'asking'|'waiting'|'on'|'refused'|'closed';mine:boolean|null;accepted:number;expected:number;role?:string};
const TEXT={
  fr:{propose:'Proposer la transcription de la séance',proposeHint:'Enregistrée puis transcrite après la partie, avec qui parle, si tous les joueurs acceptent. Texte pour le MJ seul, audio effacé.',
    asking:(a:number,e:number)=>`Transcription de la séance : ${a} joueur${a>1?'s':''} sur ${e} ${a>1?'ont':'a'} accepté`,
    on:'● Séance enregistrée pour la transcription (texte pour le MJ seul, audio effacé après)',
    waiting:'Transcription en pause : un joueur arrivé n’a pas encore répondu',refused:'Transcription de la séance refusée : rien n’est enregistré',
    closed:'Séance close : la transcription se fera cette nuit',
    question:'Le MJ propose d’enregistrer la séance pour la transcrire après la partie (avec qui parle). Le texte sera lu par le MJ seul et l’audio effacé dès la transcription. Un seul refus suffit à l’annuler.',
    accept:'J’accepte',refuse:'Je refuse',withdraw:'Retirer mon accord (arrête et efface l’enregistrement)',mic:'Votre micro du chat vocal est enregistré.',
    transcripts:'Transcriptions des séances',none:'Aucune séance transcrite pour l’instant.',read:'Lire',
    status:{recording:'en cours',pending:'en attente (cette nuit)',running:'en cours de transcription',done:'transcrite',failed:'échec, audio effacé'} as Record<string,string>,
    unavailable:'Transcription indisponible pour l’instant.'},
  en:{propose:'Offer to transcribe the session',proposeHint:'Recorded then transcribed after the game, with who speaks, if every player agrees. Text for the GM only, audio erased.',
    asking:(a:number,e:number)=>`Session transcription: ${a} of ${e} player${e>1?'s':''} agreed`,
    on:'● Session recorded for transcription (text for the GM only, audio erased afterwards)',
    waiting:'Transcription paused: a player who arrived has not answered yet',refused:'Session transcription refused: nothing is recorded',
    closed:'Session closed: the transcription will run tonight',
    question:'The GM offers to record the session and transcribe it after the game (with who speaks). Only the GM will read the text, and the audio is erased once transcribed. A single refusal cancels it.',
    accept:'I agree',refuse:'I refuse',withdraw:'Withdraw my consent (stops and erases the recording)',mic:'Your voice chat microphone is being recorded.',
    transcripts:'Session transcripts',none:'No session transcribed yet.',read:'Read',
    status:{recording:'recording',pending:'waiting (tonight)',running:'transcribing',done:'transcribed',failed:'failed, audio erased'} as Record<string,string>,
    unavailable:'Transcription unavailable for now.'},
};

export function useSessionRecording(table:Table){
  const [recording,setRecording]=useState<Recording|null>(null);
  // Un serveur d'avant ce lot (ou une réponse inattendue) : rien d'affiché, rien d'enregistré.
  const refresh=useCallback(()=>{api(table.base+'/recording').then(body=>setRecording(STATES.includes(body?.state)?body:null)).catch(()=>{});},[table.base]);
  useEffect(()=>{refresh();return table.game.voice.subscribe(type=>{if(type==='recording.updated')refresh();});},[refresh,table.game.voice]);
  // Un joueur qui arrive ou part change qui doit répondre : on relit l'état à chaque présence.
  useEffect(()=>{refresh();},[refresh,table.game.online.join(',')]);
  return [recording,refresh] as const;
}

/** Le bandeau commun : indicateur pour tous, question pour le joueur, proposition pour le MJ. */
export function SessionRecordingBar({table}:{table:Table}){
  const [recording,refresh]=useSessionRecording(table),text=TEXT[table.lang as Lang]||TEXT.fr;
  const context=table.context,[busy,setBusy]=useState(false);
  if(!recording||!context)return null;
  const gm=context.role==='gm'&&!context.tv,player=context.role==='player'&&!context.tv&&!context.observer;
  const send=(path:string,method:string,body?:unknown)=>{
    setBusy(true);
    api(table.base+path,{method,...(body?{body:JSON.stringify(body)}:{})},table.me?.csrf_token).catch(()=>{}).finally(()=>{setBusy(false);refresh();});
  };
  const state=recording.state;
  if(state==='off')return gm?<div className="session-recording" data-state="off">
    <button type="button" className="secondary small" disabled={busy} title={text.proposeHint} onClick={()=>send('/recording/request','POST')}>{text.propose}</button></div>:null;
  const line=state==='on'?text.on:state==='waiting'?text.waiting:state==='refused'?text.refused:state==='closed'?text.closed
    :text.asking(recording.accepted,recording.expected);
  const ask=player&&(state==='asking'||state==='waiting')&&recording.mine===null;
  return <div className="session-recording" data-state={state} role="status">
    <small>{line}</small>
    {ask&&<div className="session-recording-question" role="dialog" aria-label={text.propose}>
      <p>{text.question}</p>
      <button type="button" className="da-button small" disabled={busy} onClick={()=>send('/recording/consent','PUT',{accept:true})}>{text.accept}</button>
      <button type="button" className="secondary small" disabled={busy} onClick={()=>send('/recording/consent','PUT',{accept:false})}>{text.refuse}</button>
    </div>}
    {player&&recording.mine===true&&(state==='asking'||state==='waiting'||state==='on')&&
      <button type="button" className="secondary small" disabled={busy} onClick={()=>send('/recording/consent','PUT',{accept:false})}>{text.withdraw}</button>}
  </div>;
}

/** Dans le chat vocal : tant que l'enregistrement tourne et que ce micro est ouvert, un morceau part chaque minute. */
export function SessionRecorder({table,chat}:{table:Table;chat:VoiceChat}){
  const [recording,refresh]=useSessionRecording(table);
  // Un morceau refusé (partie en pause, arrivée d'un joueur…) arrête ce micro ; il repart plus tard si c'est encore « on ».
  const [attempt,retry]=useState(0);
  const live=recording?.state==='on'&&chat.status==='on'&&chat.mic==='on'&&chat.quality==='ok';
  const csrf=useRef(table.me?.csrf_token);csrf.current=table.me?.csrf_token;
  useEffect(()=>{
    if(!live)return;
    chat.recordSession((piece,startedAt)=>{
      void (async()=>{
        try{
          const audio=await base64(piece);
          await api(table.base+'/recording/pieces',{method:'POST',body:JSON.stringify({started_at:startedAt,audio})},csrf.current);
        }catch(error){
          if((error as {status?:number}).status===409){chat.stopSession();refresh();setTimeout(()=>retry(n=>n+1),30_000);}
        }
      })();
    });
    return()=>chat.stopSession();
  },[live,chat,table.base,refresh,attempt]);
  return chat.sessionRecording?<small className="session-recording-mic" role="status">{(TEXT[table.lang as Lang]||TEXT.fr).mic}</small>:null;
}

type Line={at:string;speaker:string;text:string};
type Item={recording_id:string;session_ref:string;status:string;created_at:string;transcript?:{lines:Line[]}|null};

/** SV-14 : les transcriptions de la campagne, pour le MJ seul (la table et rpg-media le revérifient). */
export function SessionTranscripts({table}:{table:Table}){
  const text=TEXT[table.lang as Lang]||TEXT.fr;
  const [items,setItems]=useState<Item[]|null>(null),[open,setOpen]=useState<Item|null>(null),[failed,setFailed]=useState(false);
  useEffect(()=>{api(table.base+'/recording/transcripts').then(body=>setItems(body.items||[])).catch(()=>setFailed(true));},[table.base]);
  const read=(item:Item)=>{api(table.base+'/recording/transcripts/'+item.recording_id).then(setOpen).catch(()=>setFailed(true));};
  const time=(value:string)=>new Date(value).toLocaleTimeString(table.lang==='en'?'en-GB':'fr-FR',{hour:'2-digit',minute:'2-digit'});
  return <details className="panel session-transcripts">
    <summary>{text.transcripts}</summary>
    {failed&&<small role="status">{text.unavailable}</small>}
    {items&&!items.length&&<small>{text.none}</small>}
    <ul>{items?.map(item=><li key={item.recording_id}>
      {new Date(item.created_at).toLocaleDateString(table.lang==='en'?'en-GB':'fr-FR')} · {text.status[item.status]||item.status}
      {item.status==='done'&&<button type="button" className="quiet small" onClick={()=>read(item)}>{text.read}</button>}
    </li>)}</ul>
    {open?.transcript&&<ol className="session-transcript">{open.transcript.lines.map((line,index)=><li key={index}>
      <time dateTime={line.at}>{time(line.at)}</time> <strong>{line.speaker}</strong> : {line.text}</li>)}</ol>}
  </details>;
}

function base64(blob:Blob){
  return new Promise<string>((resolve,reject)=>{
    const reader=new FileReader();
    reader.onload=()=>resolve(String(reader.result).split(',')[1]||'');
    reader.onerror=()=>reject(reader.error);
    reader.readAsDataURL(blob);
  });
}
