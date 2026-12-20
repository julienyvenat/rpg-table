/** Chat vocal, lot 0 : rejoindre ou quitter le chat vocal de la partie (joueur, MJ, télé du salon). Le navigateur demande
 *  le micro au moment du geste ; refusé, on écoute la table et la partie continue à l'écrit.
 *  Lot 2 : maintenir « Parler au MJ » (joueur) ou le nom d'un joueur (MJ) pour un échange privé à la voix. */
import {useEffect,useMemo,useState,type ReactNode} from 'react';
import {VoiceChat} from '../voice/voiceChat';
import type {Table} from '../hooks/useTable';
import {GuidedMessage} from './GuidedMessage';

type Lang='en'|'fr';
const TEXT={
  fr:{join:'Rejoindre le chat vocal',tv:'Activer le micro et le son du salon',leave:'Quitter le chat vocal',joining:'Connexion au chat vocal…',
    count:(n:number)=>n<=1?'Chat vocal : vous êtes seul':`Chat vocal : ${n} participants`,denied:'Micro refusé : vous entendez la table, la partie continue à l’écrit.',
    unavailable:'Aucun micro : vous entendez la table, la partie continue à l’écrit.',full:'Chat vocal complet (8 participants) : la partie continue à l’écrit.',
    failed:'Chat vocal indisponible : la partie continue à l’écrit.',toGm:'Parler au MJ',toGmHold:'Parler au MJ en privé (maintenir)',
    toPlayer:(name:string)=>`Parler en privé à ${name} (maintenir)`,noGm:'Le MJ n’est pas dans le chat vocal.',
    privateOn:'En privé : seul votre interlocuteur vous entend.',recording:'Enregistré sur cet appareil pour le MJ IA…',
    clip:'Extrait gardé sur cet appareil pour le MJ IA (pas encore envoyé).',player:'Joueur',
    reconnect:'Reconnecter le chat vocal',writing:(names:string[])=>`${names.join(', ')} : connexion trop faible, ${names.length>1?'suivent':'suit'} à l’écrit.`,someone:'Un participant'},
  en:{join:'Join voice chat',tv:'Turn on the room microphone and sound',leave:'Leave voice chat',joining:'Joining voice chat…',
    count:(n:number)=>n<=1?'Voice chat: only you':`Voice chat: ${n} participants`,denied:'Microphone refused: you hear the table, the game goes on in writing.',
    unavailable:'No microphone: you hear the table, the game goes on in writing.',full:'Voice chat full (8 participants): the game goes on in writing.',
    failed:'Voice chat unavailable: the game goes on in writing.',toGm:'Talk to the GM',toGmHold:'Talk privately to the GM (hold)',
    toPlayer:(name:string)=>`Talk privately to ${name} (hold)`,noGm:'The GM is not in the voice chat.',
    privateOn:'Private: only the person you talk to hears you.',recording:'Recording on this device for the AI GM…',
    clip:'Clip kept on this device for the AI GM (not sent yet).',player:'Player',
    reconnect:'Reconnect voice chat',writing:(names:string[])=>`${names.join(', ')}: connection too weak, ${names.length>1?'are':'is'} following in writing.`,someone:'A participant'},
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
  const chat=useVoiceChat(table),text=TEXT[table.lang as Lang]||TEXT.fr;
  const active=chat.status==='on'||chat.status==='joining';
  const fallback=chat.status==='on'&&chat.quality!=='ok';
  // Le joueur ne voit ni code ni jargon : un message guidé, le texte au premier plan (CV-13). La télé n'a pas de saisie.
  useEffect(()=>{
    if(!fallback)return;
    const input=[...document.querySelectorAll<HTMLTextAreaElement>('textarea[data-written-input]')].find(item=>item.offsetParent)||null;
    input?.scrollIntoView({block:'center'});input?.focus();
  },[fallback]);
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
    {fallback&&<div className="voice-fallback" data-quality={chat.quality}>
      <GuidedMessage id={chat.quality==='lost'?'voice_lost':'voice_weak'} lang={table.lang as Lang}/>
      <button type="button" className="da-button" onClick={()=>{void chat.reconnect();}}>{text.reconnect}</button>
    </div>}
  </span>;
}

/** Échanges privés à la voix (CV-8, CV-9) : le joueur vers le MJ, le MJ vers un joueur ; jamais la télé. */
function PrivateTalk({table,chat,text}:{table:Table;chat:VoiceChat;text:typeof TEXT.fr}){
  const context=table.context!,reachable=chat.privatePeers();
  const nameOf=(subject:string|null)=>table.party?.characters.find(c=>c.owner_sub===subject)?.name||text.player;
  const holding=chat.holding;
  const status=chat.recording?text.recording:holding?text.privateOn:chat.clip?text.clip:'';
  if(context.role==='gm')return reachable.length?<span className="voice-private">
    {reachable.map(peer=><Hold key={peer.peer_id} label={text.toPlayer(nameOf(peer.subject))} pressed={chat.privateTo.includes(peer.peer_id)} start={()=>chat.talkPrivately([peer.peer_id])} stop={()=>chat.endPrivate()}>
      🔒 {nameOf(peer.subject)}</Hold>)}
    {holding&&<small role="status">{text.privateOn}</small>}</span>:null;
  // Avec un MJ IA, le geste enregistre l'extrait sur l'appareil (sa retranscription est le lot 3) ; rien ne part.
  const ai=context.gm_type==='ai';
  return <span className="voice-private">
    <Hold label={text.toGmHold} pressed={holding} disabled={!ai&&!reachable.length} start={()=>ai?chat.recordForAi():chat.talkPrivately(reachable.map(p=>p.peer_id))} stop={()=>chat.endPrivate()}>
      🔒 {text.toGm}</Hold>
    {!ai&&!reachable.length?<small>{text.noGm}</small>:status&&<small role="status">{status}</small>}</span>;
}
