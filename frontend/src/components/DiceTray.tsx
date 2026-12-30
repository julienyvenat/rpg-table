/** Staged reveal of server rolls: the result is already decided by the table, the animation only builds suspense. */
import {useEffect,useState} from 'react';
import type {Event} from '../types';
import {playCue,prefersReducedMotion} from '../fx';

type Shown={key:string;expression:string;total:number;reason:string;who:string;crit:string|null;natural:number|null;sides:number;secret:boolean;revealed:boolean};

const sidesOf=(payload:any)=>{const term=(payload.terms||[]).find((item:any)=>item.sides);return Number(term?.sides)||20;};

export function useDiceTray(visual:boolean,sound:boolean,nameOf:(subject:string)=>string){
  const [queue,setQueue]=useState<Shown[]>([]);
  const push=(event:Event)=>{
    if(event.type!=='roll.result')return;
    const payload=event.payload||{};
    const reveal=!visual||prefersReducedMotion();
    setQueue(old=>[...old.slice(-3),{key:event.event_id||String(event.seq),expression:String(payload.expression||''),total:Number(payload.total),reason:typeof payload.reason==='string'?payload.reason:'',who:nameOf(payload.actor_sub),crit:payload.crit||null,natural:typeof payload.natural==='number'?payload.natural:null,sides:sidesOf(payload),secret:payload.visibility==='gm',revealed:reveal}]);
    playCue('dice',sound);
  };
  return {queue,setQueue,push};
}

/** `naturals`: what a natural face means for every test of the campaign's rules module (« 20 naturel : un degré de mieux »
 *  in Starfinder 2e); a module read that says nothing keeps the tray's critical wording (5e). `moduleRead`: the module was
 *  read; without it nothing says what a natural 20 or 1 means here, so nothing is called critical. */
export function DiceTray({queue,setQueue,sound,naturals,moduleRead=false}:{queue:Shown[];setQueue:(update:(old:Shown[])=>Shown[])=>void;sound:boolean;
  naturals?:Record<string,{id:string;label:string}>;moduleRead?:boolean}){
  const head=queue[0],current=head&&{...head,crit:moduleRead?head.crit:null};
  const [face,setFace]=useState(1);
  useEffect(()=>{
    if(!current)return;
    if(current.revealed){const timer=setTimeout(()=>setQueue(old=>old.slice(1)),current.crit?3200:2400);return()=>clearTimeout(timer);}
    const spin=setInterval(()=>setFace(1+Math.floor(Math.random()*current.sides)),70);
    const stop=setTimeout(()=>{clearInterval(spin);setQueue(old=>old.map((item,index)=>index===0?{...item,revealed:true}:item));if(current.crit)playCue(current.crit==='crit'?'crit':'fumble',sound);},900);
    return()=>{clearInterval(spin);clearTimeout(stop);};
  },[current?.key,current?.revealed,current?.crit]);
  if(!current)return null;
  const said=naturals&&Object.keys(naturals).length>0;
  const label=said?(current.crit&&current.natural!==null?naturals![String(current.natural)]?.label||'':'')
    :current.crit==='crit'?'Réussite critique !':current.crit==='fumble'?'Échec critique !':'';
  return <div className={['dice-tray',current.revealed?'revealed':'rolling',current.crit||''].filter(Boolean).join(' ')} onClick={()=>setQueue(old=>old.slice(1))}>
    <div className={'die d'+current.sides} aria-hidden="true"><span>{current.revealed?current.total:face}</span></div>
    <div className="dice-text" role="status" aria-live="polite">
      {current.revealed?<><strong>{current.total}</strong>{label&&<em className="crit-label">{label}</em>}<small>{current.who} · {current.expression}{current.reason?' · '+current.reason:''}{current.secret?' · secret MJ':''}</small></>:<small>{current.who} lance {current.expression}…</small>}
    </div>
  </div>;
}
