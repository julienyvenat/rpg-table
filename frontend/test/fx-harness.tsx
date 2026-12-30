/** Browser harness for the game-feel components with scripted table data; not shipped. */
import {useState} from 'react';
import {createRoot} from 'react-dom/client';
import {InitiativeBar} from '../src/components/InitiativeBar';
import {TurnEconomy} from '../src/components/TurnEconomy';
import {NO_MODULE,type RulesModule} from '../src/hooks/useRulesModule';
import {CombatBanner} from '../src/components/CombatBanner';
import {DiceTray,useDiceTray} from '../src/components/DiceTray';
import {StoryStage} from '../src/components/StoryStage';
import {useFreshEvents} from '../src/fx';
import type {Event,Snapshot} from '../src/types';
import '../src/charte.css';
import '../src/style.css';

const tokens=[
  {id:'token/a',source_ref:'characters:character/alice',owner_sub:'user/alice',visibility:'public',name:{fr:'Alice'},x:1,y:1,size:1},
  {id:'token/w',source_ref:'codex:monster/wolf',visibility:'public',name:{fr:'Loup'},x:4,y:2,size:1}];
const base:Snapshot={version:1,last_seq:0,phase:'narrative',map:{width:8,height:6,cell_size:32,asset_ref:null},tokens,combat:null};
declare global{interface Window{harness:any}}
// What rpg-rules' 5e module gives the table (GET …/rules/module), as test data.
const MODULE:RulesModule={...NO_MODULE,available:true,movement:{label:'Déplacement'},per_turn:[
  {id:'action',count:1,timing:'own_turn',label:'Action'},{id:'bonus',count:1,timing:'own_turn',label:'Action bonus'},
  {id:'reaction',count:1,timing:'any_time',label:'Réaction'}]};

function App(){
  const [snapshot,setSnapshot]=useState<Snapshot>(base),[events,setEvents]=useState<Event[]>([]),[visual,setVisual]=useState(true),[moduleRead,setModuleRead]=useState(true);
  const dice=useDiceTray(visual,false,subject=>subject==='user/alice'?'Vous':'Le MJ');
  useFreshEvents(events,true,event=>dice.push(event));
  window.harness={setSnapshot,setVisual,setModuleRead,push:(event:Event)=>setEvents(old=>[...old,event]),base};
  return <main className={'play'+(visual?' fx':'')}>
    {snapshot.combat&&<InitiativeBar snapshot={snapshot} subject="user/alice" lang="fr" session="s"/>}
    <TurnEconomy snapshot={snapshot} token={snapshot.tokens.find(t=>t.id===snapshot.combat?.active_token_id)} lang="fr" module={MODULE}/>
    <StoryStage events={events} scenes={[]} base="/api" visual={visual} card={null}/>
    <CombatBanner snapshot={snapshot} subject="user/alice" lang="fr" sound={false}/>
    <DiceTray queue={dice.queue} setQueue={dice.setQueue} sound={false} moduleRead={moduleRead}/>
  </main>;
}
createRoot(document.getElementById('root')!).render(<App/>);
