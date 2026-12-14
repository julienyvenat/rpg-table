/** Presentation-only game feel: settings, live-event detection and synthesized cues. Never touches table state. */
import {useEffect,useRef,useState} from 'react';
import type {Event} from './types';
import {mixer} from './audio/mixer';

const read=(key:string,fallback:boolean)=>{try{const value=localStorage.getItem(key);return value===null?fallback:value==='1';}catch{return fallback;}};
const write=(key:string,value:boolean)=>{try{localStorage.setItem(key,value?'1':'0');}catch{}};

/** `feel` (EV-4): token and screen shake on an impact, brief slow motion on a critical hit. `reduced` (§7, accessibility):
 * combat effects stay still, without flashes nor shaking, on this screen. */
export type FxSettings={visual:boolean;sound:boolean;feel:boolean;reduced:boolean;setVisual:(value:boolean)=>void;setSound:(value:boolean)=>void;setFeel:(value:boolean)=>void;setReduced:(value:boolean)=>void};
export function useFxSettings():FxSettings{
  const [visual,setVisualState]=useState(()=>read('rpg-table.fx.visual',true));
  const [sound,setSoundState]=useState(()=>read('rpg-table.fx.sound',false));
  const [feel,setFeelState]=useState(()=>read('rpg-table.fx.feel',true));
  const [reduced,setReducedState]=useState(()=>read('rpg-table.fx.reduced',false));
  return {visual,sound,feel,reduced,setReduced:value=>{write('rpg-table.fx.reduced',value);setReducedState(value);},setVisual:value=>{write('rpg-table.fx.visual',value);setVisualState(value);},setSound:value=>{write('rpg-table.fx.sound',value);setSoundState(value);if(value)unlockAudio();},
    setFeel:value=>{write('rpg-table.fx.feel',value);setFeelState(value);}};
}

export function prefersReducedMotion(){return typeof matchMedia==='function'&&matchMedia('(prefers-reduced-motion: reduce)').matches;}

/** Calls `onFresh` only for events that arrive live, not for the history replayed on (re)connection. */
export function useFreshEvents(events:Event[],ready:boolean,onFresh:(event:Event)=>void){
  const seen=useRef(new Set<string>()),armed=useRef(false),callback=useRef(onFresh);
  callback.current=onFresh;
  useEffect(()=>{if(!ready){armed.current=false;return;}const timer=setTimeout(()=>{armed.current=true;},1200);return()=>clearTimeout(timer);},[ready]);
  useEffect(()=>{
    for(const event of events){
      const key=event.event_id||`${event.type}:${event.seq}`;
      if(seen.current.has(key))continue;
      seen.current.add(key);
      if(seen.current.size>3000)seen.current.delete(seen.current.values().next().value!);
      if(armed.current)callback.current(event);
    }
  },[events]);
}

let context:AudioContext|null=null;
function unlockAudio(){try{context=context||new AudioContext();void context.resume();}catch{context=null;}}
type Cue='dice'|'crit'|'fumble'|'combat'|'turn'|'hit'|'heal'|'scene';
/** Tiny synthesized cues: no audio file, so nothing to license or download. With this screen's ambiance sound on, they go
 * through the mixer's « bruitages » bus (its slider applies), and a hit or a heal is left to the library sound that
 * `useAmbiance` plays for the resolved blow (CDC Pupitre d'ambiance §5.3): never two sounds for one blow. */
export function playCue(cue:Cue,enabled:boolean){
  if(!enabled)return;
  const routed=mixer.cueOutput();
  if(routed&&(cue==='hit'||cue==='heal'))return;
  if(!routed)unlockAudio();
  const audio=routed?.context||context;if(!audio||audio.state!=='running')return;
  const now=audio.currentTime,out=audio.createGain();out.gain.value=.18;out.connect(routed?.bus||audio.destination);
  const tone=(frequency:number,start:number,length:number,type:OscillatorType='sine',level=1,slide=0)=>{
    const osc=audio.createOscillator(),gain=audio.createGain();osc.type=type;osc.frequency.setValueAtTime(frequency,now+start);
    if(slide)osc.frequency.exponentialRampToValueAtTime(Math.max(30,frequency+slide),now+start+length);
    gain.gain.setValueAtTime(0.0001,now+start);gain.gain.exponentialRampToValueAtTime(level,now+start+.01);gain.gain.exponentialRampToValueAtTime(0.0001,now+start+length);
    osc.connect(gain);gain.connect(out);osc.start(now+start);osc.stop(now+start+length+.05);
  };
  const noise=(start:number,length:number,level=.6)=>{
    const buffer=audio.createBuffer(1,Math.ceil(audio.sampleRate*length),audio.sampleRate),data=buffer.getChannelData(0);
    for(let i=0;i<data.length;i++)data[i]=(Math.random()*2-1)*(1-i/data.length);
    const source=audio.createBufferSource(),gain=audio.createGain(),filter=audio.createBiquadFilter();filter.type='bandpass';filter.frequency.value=2400;
    source.buffer=buffer;gain.gain.value=level;source.connect(filter);filter.connect(gain);gain.connect(out);source.start(now+start);
  };
  if(cue==='dice'){for(let i=0;i<5;i++)noise(i*.07,.05,.5-i*.07);}
  if(cue==='crit'){[523,659,784,1047].forEach((f,i)=>tone(f,.05+i*.08,.35,'triangle',.8));}
  if(cue==='fumble'){tone(300,0,.5,'sawtooth',.5,-180);tone(220,.18,.5,'sawtooth',.4,-120);}
  if(cue==='combat'){tone(98,0,1.6,'triangle',1,-20);tone(147,0,1.4,'sine',.6);noise(0,.25,.4);}
  if(cue==='turn'){tone(660,0,.18,'sine',.6);tone(880,.12,.25,'sine',.6);}
  if(cue==='hit'){noise(0,.12,.8);tone(160,0,.2,'square',.4,-90);}
  if(cue==='heal'){[523,784,1047].forEach((f,i)=>tone(f,i*.09,.4,'sine',.5));}
  if(cue==='scene'){tone(392,0,1.2,'sine',.4);tone(587,.25,1.1,'sine',.35);}
}

export const effectLabels:Record<string,{text:string;tone:string;cue:Cue}>={
  damage:{text:'Touché !',tone:'damage',cue:'hit'},heal:{text:'Soin',tone:'heal',cue:'heal'},
  condition_add:{text:'Nouvel état',tone:'condition',cue:'hit'},condition_remove:{text:'État levé',tone:'heal',cue:'heal'},
  spend_slot:{text:'Sort lancé',tone:'resource',cue:'turn'},
};

/** Token matching an effect target: the target is the character's identifier inside its source reference. */
export function tokenForTarget(tokens:any[],target:unknown){
  if(typeof target!=='string'||!target)return undefined;
  return tokens.find(token=>token.source_ref===target||token.source_ref.endsWith('/'+target)||token.source_ref.endsWith(':'+target));
}
