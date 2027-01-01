/** Chat vocal, lot 0 : rejoindre ou quitter le chat vocal de la partie (joueur, MJ, télé du salon). Le navigateur demande
 *  le micro au moment du geste ; refusé, on écoute la table et la partie continue à l'écrit.
 *  Lot 2 : maintenir « Parler au MJ » (joueur) ou le nom d'un joueur (MJ) pour un échange privé à la voix.
 *  Lot 3 : avec un MJ IA, l'extrait est retranscrit en message privé au MJ, puis oublié. */
import {useEffect,useMemo,useRef,useState,type ReactNode} from 'react';
import {api} from '../api';
import {VoiceChat} from '../voice/voiceChat';
import type {VoicePeer} from '../voice/voiceChat';
import type {Table} from '../hooks/useTable';
import {GuidedMessage} from './GuidedMessage';
import {SessionRecorder} from './SessionRecording';

type Lang='en'|'fr';
const TEXT={
  fr:{join:'Rejoindre le chat vocal',tv:'Activer le micro et le son du salon',leave:'Quitter le chat vocal',joining:'Connexion au chat vocal…',
    count:(n:number)=>n<=1?'Chat vocal : vous êtes seul':`Chat vocal : ${n} participants`,denied:'Micro refusé : vous entendez la table, la partie continue à l’écrit.',
    unavailable:'Aucun micro : vous entendez la table, la partie continue à l’écrit.',full:'Chat vocal complet (8 participants) : la partie continue à l’écrit.',
    failed:'Chat vocal indisponible : la partie continue à l’écrit.',toGm:'Parler au MJ',toGmHold:'Parler au MJ en privé (maintenir)',
    toPlayer:(name:string)=>`Parler en privé à ${name} (maintenir)`,noGm:'Le MJ n’est pas dans le chat vocal.',
    privateOn:'En privé : seul votre interlocuteur vous entend.',recording:'Enregistré sur cet appareil pour le MJ IA…',
    sending:'Retranscription pour le MJ IA…',sent:'Transmis au MJ IA, en privé.',player:'Joueur',
    reconnect:'Reconnecter le chat vocal',writing:(names:string[])=>`${names.join(', ')} : connexion trop faible, ${names.length>1?'suivent':'suit'} à l’écrit.`,someone:'Un participant',
    mute:'Couper mon micro',unmute:'Réactiver mon micro',byGm:'Le MJ a coupé votre micro',settings:'Réglages du chat vocal',push:'Appuyer pour parler',
    hold:'Maintenir pour parler (touche V)',you:'Vous',gm:'MJ',room:'Salon',playerN:(n:number)=>`Joueur ${n}`,speaking:'parle',
    volume:(n:string)=>`Volume de ${n}`,gmMute:(n:string)=>`Couper le micro de ${n}`,gmUnmute:(n:string)=>`Rendre la parole à ${n}`,mutedByGm:'micro coupé par le MJ',
    noMic:'Pas de micro : vous écoutez seulement'},
  en:{join:'Join voice chat',tv:'Turn on the room microphone and sound',leave:'Leave voice chat',joining:'Joining voice chat…',
    count:(n:number)=>n<=1?'Voice chat: only you':`Voice chat: ${n} participants`,denied:'Microphone refused: you hear the table, the game goes on in writing.',
    unavailable:'No microphone: you hear the table, the game goes on in writing.',full:'Voice chat full (8 participants): the game goes on in writing.',
    failed:'Voice chat unavailable: the game goes on in writing.',toGm:'Talk to the GM',toGmHold:'Talk privately to the GM (hold)',
    toPlayer:(name:string)=>`Talk privately to ${name} (hold)`,noGm:'The GM is not in the voice chat.',
    privateOn:'Private: only the person you talk to hears you.',recording:'Recording on this device for the AI GM…',
    sending:'Transcribing for the AI GM…',sent:'Sent to the AI GM, privately.',player:'Player',
    reconnect:'Reconnect voice chat',writing:(names:string[])=>`${names.join(', ')}: connection too weak, ${names.length>1?'are':'is'} following in writing.`,someone:'A participant',
    mute:'Mute my microphone',unmute:'Unmute my microphone',byGm:'The GM muted your microphone',settings:'Voice chat settings',push:'Push to talk',
    hold:'Hold to talk (V key)',you:'You',gm:'GM',room:'Room',playerN:(n:number)=>`Player ${n}`,speaking:'speaking',
    volume:(n:string)=>`Volume of ${n}`,gmMute:(n:string)=>`Mute ${n}’s microphone`,gmUnmute:(n:string)=>`Let ${n} speak again`,mutedByGm:'muted by the GM',
    noMic:'No microphone: you can only listen'},
};

/** Bouton à maintenir : souris, doigt (390 px) ou clavier (Espace, Entrée). Le relâchement est suivi sur toute la fenêtre,
 *  même si le bouton disparaît entre-temps (interlocuteur parti, reconnexion) : relâcher où que soit le pointeur, ou
 *  quitter la fenêtre, arrête ; rien d'autre. */
const RELEASE=['pointerup','pointercancel','keyup','blur'];
function Hold({label,pressed,disabled,start,stop,children}:{label:string;pressed:boolean;disabled?:boolean;start:()=>boolean;stop:()=>void;children:ReactNode}){
  const down=()=>{
    if(pressed||!start())return;
    const end=(event:Event)=>{
      if(event instanceof KeyboardEvent&&event.key!==' '&&event.key!=='Enter'||event.type==='blur'&&event.target!==window)return;
      for(const type of RELEASE)window.removeEventListener(type,end,true);
      stop();
    };
    for(const type of RELEASE)window.addEventListener(type,end,true);
  };
  return <button className="quiet small hold" aria-pressed={pressed} disabled={disabled} aria-label={label} title={label}
    onPointerDown={down} onKeyDown={event=>{if((event.key===' '||event.key==='Enter')&&!event.repeat){event.preventDefault();down();}}}
    onContextMenu={event=>event.preventDefault()}>{children}</button>;
}

export function useVoiceChat(table:Table){
  const {voice,voiceSend}=table.game;
  const chat=useMemo(()=>new VoiceChat(voice,voiceSend),[voice,voiceSend]);
  const [,render]=useState(0);
  useEffect(()=>{const off=chat.onChange(()=>render(n=>n+1));const detach=chat.attach();return()=>{off();detach();};},[chat]);
  return chat;
}

export function VoiceChatButton({table,tv=false}:{table:Table;tv?:boolean}){
  return <VoiceChatPanel table={table} chat={useVoiceChat(table)} tv={tv}/>;
}

/** YVE-552 : pendant un appel, une pastille ◉ flotte au-dessus du champ de saisie pour couper ou rendre son micro. */
export function VoiceMicPill({table,chat}:{table:Table;chat:VoiceChat}){
  const text=TEXT[table.lang as Lang]||TEXT.fr;
  if(chat.status!=='on'||chat.mic!=='on')return null;
  const byGm=chat.mutedByGm,off=chat.selfMuted||byGm,label=byGm?text.byGm:off?text.unmute:text.mute;
  return <button type="button" className={'voice-pill'+(off?' muted':'')} aria-pressed={off} disabled={byGm} aria-label={label} title={label}
    onClick={()=>chat.setMuted(!chat.selfMuted)}>{off?'◌':'◉'}</button>;
}

/** Le chat vocal d'un écran qui garde lui-même l'appel (`useVoiceChat`), pour que l'appel survive à un changement d'écran. */
/** Connexion trop faible ou perdue : le message guidé et la reconnexion (le joueur continue à l'écrit, CV-13). */
export function VoiceFallback({table,chat}:{table:Table;chat:VoiceChat}){
  const text=TEXT[table.lang as Lang]||TEXT.fr;
  return <div className="voice-fallback" data-quality={chat.quality}>
    <GuidedMessage id={chat.quality==='lost'?'voice_lost':'voice_weak'} lang={table.lang as Lang}/>
    <button type="button" className="da-button" onClick={()=>{void chat.reconnect();}}>{text.reconnect}</button>
  </div>;
}
export const voiceFallback=(chat:VoiceChat)=>chat.status==='on'&&chat.quality!=='ok';

/** `hideFallback` : l'écran montre lui-même le repli ailleurs (carte du récit) ; `refocus` : la saisie reprend le focus quand cette valeur change. */
export function VoiceChatPanel({table,chat,tv=false,hideFallback=false,refocus}:{table:Table;chat:VoiceChat;tv?:boolean;hideFallback?:boolean;refocus?:unknown}){
  const text=TEXT[table.lang as Lang]||TEXT.fr;
  const active=chat.status==='on'||chat.status==='joining';
  const fallback=chat.status==='on'&&chat.quality!=='ok';
  // Le joueur ne voit ni code ni jargon : un message guidé, le texte au premier plan (CV-13). La télé n'a pas de saisie.
  useEffect(()=>{
    if(!fallback)return;
    const input=[...document.querySelectorAll<HTMLTextAreaElement>('textarea[data-written-input]')].find(item=>item.offsetParent)||null;
    input?.scrollIntoView({block:'center'});input?.focus();
  },[fallback,refocus]);
  const names=chat.peers.filter(p=>p.peer_id!==chat.self&&p.quality&&p.quality!=='ok').map(p=>table.party?.characters.find(c=>c.owner_sub===p.subject)?.name||text.someone);
  const label=active?text.leave:tv?text.tv:text.join;
  const note=chat.status==='full'?text.full:chat.status==='failed'?text.failed:chat.status==='joining'?text.joining
    :chat.status==='on'?(names.length?text.writing(names):chat.mic==='denied'?text.denied:chat.mic==='unavailable'?text.unavailable:text.count(chat.peers.length)):'';
  return <span className="voice-chat" data-voice={chat.status} data-mic={chat.mic}>
    {/* Libellé court : l'en-tête est déjà plein sur tablette ; la phrase complète reste le nom accessible. */}
    <button className="quiet small" aria-pressed={active} disabled={!table.game.connected&&!active} aria-label={label} title={label}
      onClick={()=>{if(active)chat.stop();else void chat.start();}}>{active?'🎙️ ✕':'🎙️'}</button>
    {note&&!fallback&&<small role="status">{note}</small>}
    {chat.status==='on'&&chat.mic==='on'&&!fallback&&!tv&&<PrivateTalk table={table} chat={chat} text={text}/>}
    {fallback&&!hideFallback&&<VoiceFallback table={table} chat={chat}/>}
    {chat.status==='on'&&!fallback&&<VoiceDock chat={chat} table={table} text={text}/>}
    {chat.status==='on'&&!table.context?.observer&&<SessionRecorder table={table} chat={chat}/>}
  </span>;
}

/** Touche tenue pour parler (CV-6) : hors d'un champ de saisie, relâchée si la page perd le focus. */
function useHoldKey(chat:VoiceChat,enabled:boolean){
  useEffect(()=>{
    if(!enabled)return;
    const typing=(target:EventTarget|null)=>target instanceof HTMLElement&&(target.isContentEditable||['INPUT','TEXTAREA','SELECT'].includes(target.tagName));
    const down=(event:KeyboardEvent)=>{if(event.code==='KeyV'&&!event.repeat&&!event.ctrlKey&&!event.metaKey&&!event.altKey&&!typing(event.target))chat.hold(true);};
    const up=(event:KeyboardEvent)=>{if(event.code==='KeyV')chat.hold(false);};
    const release=()=>chat.hold(false);
    window.addEventListener('keydown',down);window.addEventListener('keyup',up);window.addEventListener('blur',release);
    return()=>{window.removeEventListener('keydown',down);window.removeEventListener('keyup',up);window.removeEventListener('blur',release);chat.hold(false);};
  },[chat,enabled]);
}

function VoiceDock({chat,table,text}:{chat:VoiceChat;table:Table;text:typeof TEXT.fr}){
  const [open,setOpen]=useState(false);
  const gm=table.context?.role==='gm'&&!table.context.tv;
  useHoldKey(chat,chat.pushToTalk&&chat.mic==='on');
  const canSpeak=chat.mic==='on',byGm=chat.mutedByGm;
  const names=(peer:VoicePeer)=>{
    if(peer.peer_id===chat.self)return text.you;
    if(peer.kind==='tv')return text.room;
    if(peer.kind==='gm')return text.gm;
    const character=table.party?.characters.find(c=>c.owner_sub===peer.subject)?.name;
    return character||text.playerN(Math.max(1,chat.peers.filter(p=>p.kind==='player').findIndex(p=>p.peer_id===peer.peer_id)+1));
  };
  const micLabel=byGm?text.byGm:chat.selfMuted?text.unmute:text.mute;
  return <div className="voice-dock" data-speaking={chat.speaking.size>0} data-sending={chat.sending}>
    {canSpeak&&<button className="quiet small" aria-pressed={chat.selfMuted||byGm} disabled={byGm} aria-label={micLabel} title={micLabel}
      onClick={()=>chat.setMuted(!chat.selfMuted)}>{chat.selfMuted||byGm?'🔇':'🎤'}</button>}
    {canSpeak&&chat.pushToTalk&&!byGm&&<button className="voice-hold small" aria-label={text.hold} title={text.hold} data-held={chat.talking}
      onPointerDown={event=>{try{event.currentTarget.setPointerCapture(event.pointerId);}catch{/* pointeur synthétique : sans capture, on relâche au pointercancel */}chat.hold(true);}}
      onPointerUp={()=>chat.hold(false)} onPointerCancel={()=>chat.hold(false)} onContextMenu={event=>event.preventDefault()}>{text.hold.split(' (')[0]}</button>}
    <button className="quiet small" aria-expanded={open} aria-label={text.settings} title={text.settings} onClick={()=>setOpen(!open)}>🎚️</button>
    {byGm&&<small role="status">{text.byGm}</small>}
    {open&&<div className="voice-panel" role="group" aria-label={text.settings}>
      {canSpeak?<label className="voice-push"><input type="checkbox" checked={chat.pushToTalk} onChange={event=>chat.setPushToTalk(event.target.checked)}/> {text.push}</label>:<small>{text.noMic}</small>}
      <ul>{chat.peers.map(peer=>{
        const name=names(peer),mine=peer.peer_id===chat.self;
        return <li key={peer.peer_id} data-speaking={chat.speaking.has(peer.peer_id)} data-muted={Boolean(peer.muted)}>
          <span className="voice-dot" aria-hidden="true"/>
          <span className="voice-name">{name}{chat.speaking.has(peer.peer_id)&&<span className="sr-only"> ({text.speaking})</span>}{peer.muted&&<small> · {text.mutedByGm}</small>}</span>
          {!mine&&<input type="range" min="0" max="100" step="5" value={Math.round(chat.volumeOf(peer)*100)} aria-label={text.volume(name)}
            onChange={event=>chat.setVolume(peer,Number(event.target.value)/100)}/>}
          {gm&&peer.kind==='player'&&<button className="secondary small" onClick={()=>chat.mute(peer,!peer.muted)}>{peer.muted?text.gmUnmute(name):text.gmMute(name)}</button>}
        </li>;})}</ul>
    </div>}
  </div>;
}

/** Échanges privés à la voix (CV-8, CV-9) : le joueur vers le MJ, le MJ vers un joueur ; jamais la télé. */
function PrivateTalk({table,chat,text}:{table:Table;chat:VoiceChat;text:typeof TEXT.fr}){
  const context=table.context!,reachable=chat.privatePeers();
  const nameOf=(subject:string|null)=>table.party?.characters.find(c=>c.owner_sub===subject)?.name||text.player;
  const holding=chat.holding,ai=context.gm_type==='ai';
  const [spoken,dismiss]=useSpokenClip(table,chat,ai&&context.role!=='gm');
  const status=chat.recording?text.recording:holding?text.privateOn:spoken==='sending'?text.sending:spoken==='sent'?text.sent:'';
  if(context.role==='gm')return reachable.length?<span className="voice-private">
    {reachable.map(peer=><Hold key={peer.peer_id} label={text.toPlayer(nameOf(peer.subject))} pressed={chat.privateTo.includes(peer.peer_id)} start={()=>chat.talkPrivately([peer.peer_id])} stop={()=>chat.endPrivate()}>
      🔒 {nameOf(peer.subject)}</Hold>)}
    {holding&&<small role="status">{text.privateOn}</small>}</span>:null;
  // Avec un MJ IA, le geste enregistre l'extrait sur l'appareil ; au relâchement, il part une fois pour être retranscrit.
  return <span className="voice-private">
    <Hold label={text.toGmHold} pressed={holding} disabled={!ai&&!reachable.length} start={()=>ai?chat.recordForAi():chat.talkPrivately(reachable.map(p=>p.peer_id))} stop={()=>chat.endPrivate()}>
      🔒 {text.toGm}</Hold>
    {!ai&&!reachable.length?<small>{text.noGm}</small>:status&&<small role="status">{status}</small>}
    {spoken==='failed'&&<GuidedMessage id="voice_transcription_unavailable" lang={table.lang as Lang} onClose={dismiss}/>}</span>;
}

/** Lot 3 (CV-10, CV-12) : l'extrait dit au MJ IA part une seule fois à la table, qui le fait retranscrire et l'enregistre
 *  comme message privé au MJ ; l'appareil l'oublie dès l'envoi. En panne : message guidé, saisie privée au MJ au premier plan. */
function useSpokenClip(table:Table,chat:VoiceChat,enabled:boolean){
  const [state,setState]=useState<'idle'|'sending'|'sent'|'failed'>('idle');
  const mounted=useRef(true);
  useEffect(()=>()=>{mounted.current=false;},[]);
  const clip=chat.clip;
  useEffect(()=>{
    if(!enabled||!clip||chat.holding)return;
    const taken=chat.takeClip();
    if(!taken)return;
    setState('sending');
    void (async()=>{
      try{
        const audio=await asBase64(taken);
        await api(table.base+'/voice/transcriptions',{method:'POST',body:JSON.stringify({operation_id:crypto.randomUUID(),lang:table.lang==='en'?'en':'fr',audio})},table.me?.csrf_token);
        if(mounted.current)setState('sent');
      }catch{
        if(!mounted.current)return;
        setState('failed');
        window.dispatchEvent(new Event('rpg-table:write-to-gm'));
      }
    })();
  },[enabled,clip,chat,table]);
  return [state,()=>setState('idle')] as const;
}

function asBase64(blob:Blob){
  return new Promise<string>((resolve,reject)=>{
    const reader=new FileReader();
    reader.onload=()=>resolve(String(reader.result).split(',')[1]||'');
    reader.onerror=()=>reject(reader.error);
    reader.readAsDataURL(blob);
  });
}
