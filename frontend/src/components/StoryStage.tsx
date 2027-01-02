/** The story told like a visual novel: scene illustration, a dialogue box written out letter by letter, scene cards. */
import {useEffect,useMemo,useRef,useState} from 'react';
import type {Event} from '../types';
import {prefersReducedMotion} from '../fx';
import {NpcPortrait} from './NpcPortrait';
import {SceneImage} from './SceneImage';

type Line={key:string;text:string;speaker:string;secret:boolean;event?:Event};

const narrationOf=(event:Event):Line|null=>{
  if(event.type==='narration.published'&&typeof event.payload?.text==='string'&&!event.payload.retracted)return {key:event.event_id||String(event.seq),text:event.payload.text,
    speaker:typeof event.payload.speaker==='string'&&event.payload.speaker?event.payload.speaker:'Le Maître de jeu',secret:event.payload.visibility==='gm',
    event:event.payload.npc?event:undefined};
  if(event.type==='recap.published'&&typeof event.payload?.text==='string')return {key:event.event_id||String(event.seq),text:event.payload.text,speaker:'Précédemment dans la campagne…',secret:false};
  if(event.type==='agent.narration'&&typeof event.payload?.data?.text==='string'&&!event.payload.retracted&&!event.payload.undone)return {key:event.event_id||String(event.seq),text:event.payload.data.text,speaker:'Le MJ IA',secret:false};
  return null;
};

/** Le récit que `StoryStage` montre déjà : le fil du joueur ne le répète pas (YVE-569). */
export const isStaged=(event:Event)=>narrationOf(event)!==null;

export function StoryStage({events,scenes,base,visual,card,gm=false,pending=[]}:{events:Event[];scenes:any[];base:string;visual:boolean;card:{key:string;title:string}|null;gm?:boolean;pending?:{seq:number;kind:string}[]}){
  const lines=useMemo(()=>events.map(narrationOf).filter((line):line is Line=>Boolean(line)),[events]);
  const [index,setIndex]=useState<number|null>(null); // null follows the latest line
  const [typed,setTyped]=useState(0),[showCard,setShowCard]=useState<{key:string;title:string}|null>(null);
  const shownIndex=index===null?lines.length-1:Math.min(index,lines.length-1);
  const line=lines[shownIndex];
  const instant=!visual||prefersReducedMotion();
  const timer=useRef<ReturnType<typeof setInterval>|undefined>(undefined);
  useEffect(()=>{
    if(!line){setTyped(0);return;}
    if(instant){setTyped(line.text.length);return;}
    setTyped(0);
    const step=Math.max(1,Math.ceil(line.text.length/240)); // long narrations still finish in a few seconds
    timer.current=setInterval(()=>setTyped(value=>{const next=value+step;if(next>=line.text.length){clearInterval(timer.current);return line.text.length;}return next;}),22);
    return()=>clearInterval(timer.current);
  },[line?.key,instant]);
  useEffect(()=>{if(!card)return;setShowCard(card);const hide=setTimeout(()=>setShowCard(null),2800);return()=>clearTimeout(hide);},[card?.key]);
  // La plus récente des images publiées (la liste du serveur commence par la plus récente).
  const scene=scenes.reduce((latest,item)=>!latest||(item.seq||0)>(latest.seq||0)?item:latest,null as any);
  // Messages guidés, lot 2 : une image de scène demandée plus tard est encore attendue : visuel de remplacement.
  const waiting=pending.some(item=>item.kind==='scene'&&item.seq>(scene?.seq||0));
  const image=scene?`${base}/media/${scene.payload.asset_ref.split('/')[1]}/file`:null;
  const done=!line||typed>=line.text.length;
  const advance=()=>{if(!line)return;if(!done){clearInterval(timer.current);setTyped(line.text.length);return;}if(shownIndex<lines.length-1)setIndex(shownIndex+1===lines.length-1?null:shownIndex+1);};
  return <section className="story-stage" aria-label="Le récit">
    <div className="stage-backdrop">{image||waiting?<SceneImage src={image} waiting={waiting} alt="Décor de la scène en cours"/>:<div className="stage-placeholder" aria-hidden="true">◆</div>}</div>
    {showCard&&<div key={showCard.key} className="scene-card" role="status"><small>Nouvelle scène</small><strong>{showCard.title}</strong></div>}
    <div className={'dialogue'+(line?.secret?' secret':'')} onClick={advance} onKeyDown={event=>{if(event.key==='Enter'||event.key===' '){event.preventDefault();advance();}}} tabIndex={line?0:-1} role="group" aria-roledescription="boîte de dialogue">
      {line?<>
        <span className="speaker">{line.speaker}{line.secret?' · réservé au MJ':''}</span>
        <NpcPortrait base={base} event={line.event} gm={gm}/>
        <p aria-live={index===null?'polite':'off'}><span className="sr-only">{line.text}</span><span className="typed" aria-hidden="true">{line.text.slice(0,typed)}</span>{!done&&<span className="caret" aria-hidden="true">▍</span>}</p>
        <div className="dialogue-nav" onClick={event=>event.stopPropagation()}>
          <button type="button" className="quiet" disabled={shownIndex<=0} onClick={()=>setIndex(Math.max(0,shownIndex-1))} aria-label="Passage précédent">◀</button>
          <span>{shownIndex+1} / {lines.length}</span>
          <button type="button" className="quiet" disabled={shownIndex>=lines.length-1} onClick={()=>setIndex(shownIndex+1>=lines.length-1?null:shownIndex+1)} aria-label="Passage suivant">▶</button>
          {index!==null&&<button type="button" className="quiet" onClick={()=>setIndex(null)}>Dernier passage</button>}
          {!done&&<span className="hint">Touchez pour tout afficher</span>}
        </div>
      </>:<p className="waiting">L’histoire n’a pas encore commencé. Le premier récit du MJ apparaîtra ici.</p>}
    </div>
  </section>;
}
