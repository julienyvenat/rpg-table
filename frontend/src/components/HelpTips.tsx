/** PRS-8: help bubbles of a player's first session, one at a time, when their button becomes useful.
 *  « Compris » puts a bubble away for good, « Couper l'aide » turns them all off; both are kept per player on this device. */
import {useState} from 'react';

export type TipId='prive'|'attaque'|'recit'|'jet'|'actions'|'carte';
// Order of priority when several bubbles are useful at once.
const TIPS:Record<TipId,{fr:string;en:string}>={
  prive:{fr:'Le MJ vous écrit en privé : touchez le bandeau violet pour lire.',en:'The GM wrote to you privately: tap the purple banner to read.'},
  attaque:{fr:'À vous de jouer : choisissez une cible, touchez votre arme, puis « Dégâts » si elle touche ; enfin « Fin du tour ».',en:'Your move: pick a target, tap your weapon, then « Dégâts » if it hits; then « Fin du tour ».'},
  recit:{fr:'Écrivez ici ce que fait votre personnage : le MJ vous répond dans le récit.',en:'Write here what your character does: the GM answers in the story.'},
  jet:{fr:'Le MJ demande un jet ? Choisissez la caractéristique, puis touchez « Lancer ».',en:'The GM asks for a roll? Pick the ability, then tap « Lancer ».'},
  actions:{fr:'Touchez une action rapide, ou décrivez la vôtre puis « Agir ».',en:'Tap a quick action, or describe your own then « Agir ».'},
  carte:{fr:'« Voir la carte » montre sur votre téléphone la carte de la télé.',en:'« Voir la carte » shows the TV map on your phone.'},
};
const WORDS={fr:{label:'Bulle d’aide',ok:'Compris',off:'Couper l’aide',toggle:'Bulles d’aide',how:'Comment jouer'},en:{label:'Help bubble',ok:'Got it',off:'Turn help off',toggle:'Help bubbles',how:'How to play'}};

type Stored={on:boolean;seen:TipId[]};
export type Help=Stored&{lang:'fr'|'en';hub:string;current:(useful:Partial<Record<TipId,boolean>>)=>TipId|null;done:(id:TipId)=>void;setOn:(on:boolean)=>void};

export function useHelpTips(subject:string,lang:'fr'|'en',hub:string):Help{
  const key=`rpg-table.help:${subject}`;
  const [stored,setStored]=useState<Stored>(()=>{try{return {on:true,seen:[],...JSON.parse(localStorage.getItem(key)||'{}')};}catch{return {on:true,seen:[]};}});
  const save=(next:Stored)=>{try{localStorage.setItem(key,JSON.stringify(next));}catch{}setStored(next);};
  return {...stored,lang,hub,
    current:useful=>stored.on?(Object.keys(TIPS) as TipId[]).find(id=>useful[id]&&!stored.seen.includes(id))||null:null,
    done:id=>save({...stored,seen:[...stored.seen,id]}),
    setOn:on=>save({...stored,on})};
}

export function HelpTip({help,id,current}:{help:Help;id:TipId;current:TipId|null}){
  if(id!==current)return null;
  const words=WORDS[help.lang];
  return <aside className="help-tip" role="note" aria-label={words.label}><p>💡 {TIPS[id][help.lang]}</p>
    <div className="controls"><button className="small" onClick={()=>help.done(id)}>{words.ok}</button><button className="quiet small" onClick={()=>help.setOn(false)}>{words.off}</button></div></aside>;
}

/** Inside the « Effets » settings: switch the bubbles back on or off, and open « Comment jouer » on the hub. */
export function HelpSettings({help}:{help:Help}){
  const words=WORDS[help.lang];
  return <><label className="check"><input type="checkbox" checked={help.on} onChange={event=>help.setOn(event.target.checked)}/>{words.toggle}</label>
    <a className="how-to-play" href={help.hub+(help.lang==='en'?'/how-to-play':'/comment-jouer')} target="_blank" rel="noreferrer">{words.how}</a></>;
}
