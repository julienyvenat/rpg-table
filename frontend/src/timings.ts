/** Accès rapide aux tables, lot 1 (ART-6, page santé SA-10b) : temps d'ouverture de la table et de changement de vue,
 * envoyés à la table par une trame `timing` (sorte et durée seulement : ni joueur, ni partie, ni vue). */
import {useEffect,useRef} from 'react';
import type {Mode} from './types';

type Send=(type:string,payload:Record<string,unknown>)=>boolean;
const MAX_MS=120000;
// Un onglet passé en arrière-plan pendant la mesure la fausse (rendu suspendu) : elle n'est alors pas envoyée.
let hiddenAt=document.visibilityState==='visible'?-1:0;
document.addEventListener('visibilitychange',()=>{if(document.visibilityState!=='visible')hiddenAt=performance.now();});
let opened=false;
let request:{mode:Mode;at:number}|null=null,received=0;

/** Après le prochain affichage réel (image peinte), pas seulement après le rendu de React. */
const afterPaint=(then:()=>void)=>requestAnimationFrame(()=>setTimeout(then,0));
const report=(send:Send,kind:'table_open'|'view_switch',start:number)=>afterPaint(()=>{
  const ms=performance.now()-start;
  if(hiddenAt<start&&ms<=MAX_MS)send('timing',{kind,duration_ms:Math.round(ms)});
});

/** Ouverture : depuis le début de la navigation (« Reprendre », lien direct ou rechargement) jusqu'au premier écran de jeu
 * affiché. L'attente de l'hôte (table pas encore préparée) n'est pas du chargement : cette ouverture-là ne compte pas. */
export function useOpenTiming(ready:boolean,waiting:boolean,send:Send){
  useEffect(()=>{
    if(opened||!ready&&!waiting)return;
    opened=true;
    if(ready)report(send,'table_open',0);
  },[ready,waiting,send]);
}

/** Le MJ demande un mode : la mesure part du geste, pas de la réponse de la table. */
export const viewRequested=(mode:Mode)=>{request={mode,at:performance.now()};};
/** Un état reçu de la table : point de départ d'un changement de vue décidé ailleurs (MJ IA, autre écran). */
export const stateReceived=()=>{received=performance.now();};

/** Changement de vue : du geste (ou de l'état reçu) jusqu'à la nouvelle vue affichée. */
export function useViewTiming(mode:Mode,send:Send){
  const previous=useRef(mode);
  useEffect(()=>{
    if(previous.current===mode)return;
    previous.current=mode;
    const start=request&&request.mode===mode&&performance.now()-request.at<10000?request.at:received;
    request=null;
    if(start)report(send,'view_switch',start);
  },[mode,send]);
}
