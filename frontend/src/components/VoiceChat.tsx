/** Chat vocal, lot 0 : rejoindre ou quitter le chat vocal de la partie (joueur, MJ, télé du salon). Le navigateur demande
 *  le micro au moment du geste ; refusé, on écoute la table et la partie continue à l'écrit. */
import {useEffect,useMemo,useState} from 'react';
import {VoiceChat} from '../voice/voiceChat';
import type {Table} from '../hooks/useTable';

type Lang='en'|'fr';
const TEXT={
  fr:{join:'Rejoindre le chat vocal',tv:'Activer le micro et le son du salon',leave:'Quitter le chat vocal',joining:'Connexion au chat vocal…',
    count:(n:number)=>n<=1?'Chat vocal : vous êtes seul':`Chat vocal : ${n} participants`,denied:'Micro refusé : vous entendez la table, la partie continue à l’écrit.',
    unavailable:'Aucun micro : vous entendez la table, la partie continue à l’écrit.',full:'Chat vocal complet (8 participants) : la partie continue à l’écrit.',
    failed:'Chat vocal indisponible : la partie continue à l’écrit.'},
  en:{join:'Join voice chat',tv:'Turn on the room microphone and sound',leave:'Leave voice chat',joining:'Joining voice chat…',
    count:(n:number)=>n<=1?'Voice chat: only you':`Voice chat: ${n} participants`,denied:'Microphone refused: you hear the table, the game goes on in writing.',
    unavailable:'No microphone: you hear the table, the game goes on in writing.',full:'Voice chat full (8 participants): the game goes on in writing.',
    failed:'Voice chat unavailable: the game goes on in writing.'},
};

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
  const label=active?text.leave:tv?text.tv:text.join;
  const note=chat.status==='full'?text.full:chat.status==='failed'?text.failed:chat.status==='joining'?text.joining
    :chat.status==='on'?(chat.mic==='denied'?text.denied:chat.mic==='unavailable'?text.unavailable:text.count(chat.peers.length)):'';
  return <span className="voice-chat" data-voice={chat.status} data-mic={chat.mic}>
    {/* Libellé court : l'en-tête est déjà plein sur tablette ; la phrase complète reste le nom accessible. */}
    <button className="quiet small" aria-pressed={active} disabled={!table.game.connected&&!active} aria-label={label} title={label}
      onClick={()=>{if(active)chat.stop();else void chat.start();}}>{active?'🎙️ ✕':'🎙️'}</button>
    {note&&<small role="status">{note}</small>}
  </span>;
}
