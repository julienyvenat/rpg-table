/** Image de la scène (messages guidés, lot 2, ME-12) : tant qu'elle manque (attendue, ou fichier indisponible), le visuel
 * de remplacement de la charte, dans l'univers ; la vraie image s'affiche dès qu'elle est prête, sans recharger la page. */
import {useEffect,useState} from 'react';
import {GuidedMessage} from './GuidedMessage';
import type {Lang} from '../guided/messages';
import {useSettled} from '../hooks/useSettled';

const RETRY=[2000,4000,8000,15000,30000];

export function SceneImage({src,alt,waiting=false,lang='fr',className=''}:{src:string|null;alt:string;waiting?:boolean;lang?:Lang;className?:string}){
  const [broken,setBroken]=useState(false),[attempt,setAttempt]=useState(0),settled=useSettled();
  useEffect(()=>{setBroken(false);},[src]);
  // Fichier indisponible : la table le relit en arrière-plan (réponse no-store), et l'image revient seule.
  useEffect(()=>{
    if(!src||!broken)return;
    let stopped=false,tries=0,timer:ReturnType<typeof setTimeout>;
    const probe=()=>{const image=new Image();image.onload=()=>{if(!stopped){setBroken(false);setAttempt(n=>n+1);}};
      image.onerror=()=>{if(!stopped)timer=setTimeout(probe,RETRY[Math.min(++tries,RETRY.length-1)]);};image.src=src;};
    timer=setTimeout(probe,RETRY[0]);
    return()=>{stopped=true;clearTimeout(timer);};
  },[src,broken]);
  // Affichage progressif (ART-5) : le décor de remplacement tient la place, sans message, jusqu'au premier affichage.
  if(src&&!settled&&!waiting)return <div className={('scene-replacement '+className).trim()} data-replacement="true" aria-hidden="true"><span className="da-hex-frame">◆</span></div>;
  if(src&&!broken&&!waiting)return <img key={attempt} className={className} src={src} alt={alt} decoding="async" fetchPriority="low" onError={()=>setBroken(true)}/>;
  if(!src&&!waiting)return null;
  return <div className={('scene-replacement '+className).trim()} data-replacement="true">
    <span className="da-hex-frame" aria-hidden="true">◆</span>
    <GuidedMessage id="image_pending" lang={lang}/>
  </div>;
}
