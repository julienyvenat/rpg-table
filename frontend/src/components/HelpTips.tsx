/** PRS-8 puis YVE-547 (lot 1) : l'aide du joueur tient en un tutoriel de 3 cartes, à sa première arrivée, une seule fois.
 *  Même mémoire que les anciennes bulles d'aide (par joueur, sur cet appareil) ; « Comment jouer » dans ☰ le rejoue. */
import {useState} from 'react';

type Lang='fr'|'en';
const STEPS:Record<Lang,{name:string;title:(who:string)=>string;text:string}[]>={
  fr:[{name:'Raconter',title:who=>`Tu joues ${who}`,text:'Le MJ raconte ici. Pour jouer, écris ce que fait ton personnage (ou dis-le avec ◉), puis touche le bouton doré.'},
    {name:'Les dés',title:()=>'Les dés',text:'Quand le MJ demande un jet, une carte apparaît dans le récit avec un bouton doré : un toucher lance le bon jet. Tes propres jets sont dans ☰ Ma fiche et mes jets.'},
    {name:'Le menu ☰',title:()=>'Le menu ☰',text:'Ta fiche, ton inventaire, la carte, le carnet, les réglages et « Comment jouer » sont dans ☰, en haut à gauche.'}],
  en:[{name:'Tell',title:who=>`You play ${who}`,text:'The GM tells the story here. To play, write what your character does (or say it with ◉), then tap the gold button.'},
    {name:'Dice',title:()=>'Dice',text:'When the GM asks for a roll, a card appears in the story with a gold button: one tap makes the right roll. Your own rolls are in ☰ My sheet and rolls.'},
    {name:'The ☰ menu',title:()=>'The ☰ menu',text:'Your sheet, inventory, map, notebook, settings and “How to play” are in ☰, top left.'}],
};
const WORDS={fr:{label:'Tutoriel',welcome:'Bienvenue',skip:'Passer',next:'Suivant',done:'Compris'},en:{label:'Tutorial',welcome:'Welcome',skip:'Skip',next:'Next',done:'Got it'}};

export type Help={lang:Lang;shown:boolean;finish:()=>void;replay:()=>void};

export function useHelpTips(subject:string,lang:Lang):Help{
  const key=`rpg-table.help:${subject}`;
  const read=():{tutorial?:boolean;on?:boolean}=>{try{return JSON.parse(localStorage.getItem(key)||'{}')||{};}catch{return {};}};
  // « Couper l'aide » des anciennes bulles vaut « déjà vu » : ce joueur n'a pas à revoir de tutoriel.
  const [shown,setShown]=useState(()=>{const kept=read();return kept.tutorial!==true&&kept.on!==false;});
  const finish=()=>{try{localStorage.setItem(key,JSON.stringify({...read(),tutorial:true}));}catch{/* stockage refusé : vu pour cet écran seulement */}setShown(false);};
  return {lang,shown,finish,replay:()=>setShown(true)};
}

export function Tutorial({help,character}:{help:Help;character?:string}){
  const [step,setStep]=useState(0);
  if(!help.shown)return null;
  const words=WORDS[help.lang],steps=STEPS[help.lang],card=steps[step],last=step===steps.length-1;
  const close=()=>{help.finish();setStep(0);};
  return <div className="tutorial-scrim"><section className="tutorial" role="dialog" aria-modal="true" aria-label={words.label}>
    <p className="eyebrow">{words.welcome} · {step+1} / {steps.length}</p>
    <h2>{card.title(character||'…')}</h2><p>{card.text}</p>
    <ol className="tutorial-steps">{steps.map((item,i)=><li key={item.name} aria-current={i===step?'step':undefined} className={i===step?'current':''}>{i+1} · {item.name}</li>)}</ol>
    <div className="controls"><button type="button" className="secondary" onClick={close}>{words.skip}</button>
      <button type="button" className="primary" onClick={()=>last?close():setStep(step+1)}>{last?words.done:words.next}</button></div>
  </section></div>;
}
