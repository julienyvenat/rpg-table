/** Console de l'hôte (H-4 à H-7) : journal du MJ IA, commandes, relève des MJ et réglages de la partie.
 *  Réservée à l'hôte : le serveur refuse ces routes aux joueurs, à la TV et au MJ IA. */
import {useCallback,useEffect,useMemo,useRef,useState} from 'react';
import {api} from '../api';
import {GameEvent} from './GameEvent';
import {GuidedMessage} from './GuidedMessage';
import {useGmSilence} from '../guided/gmSilence';
import {messageFor} from '../guided/messages';
import type {Table} from '../hooks/useTable';
import {HostGuard} from './TableGuard';

/** driver : MJ IA qui mène (l'interne, ou le Claude d'un MJ de la campagne, YVE-71) ; thinking/unresponsive : indicateur public. */
/** handover : « Changement de MJ » (CM-21) annoncé, ou appliqué et pas encore suivi d'une narration. */
type Handover={phase:'announced'|'applied';to:'ai'|'claude'|'human'|null};
export type AiControl={suspended:boolean;controller:'ai'|'human';driver?:'internal'|'claude';operator?:string|null;thinking?:boolean;unresponsive?:boolean;handover?:Handover|null};
type ReliefEntry={kind:'ai'|'claude'|'human';subject:string|null};
type Pending={to:ReliefEntry;announced_by:string;announced_at:string;chosen:boolean;auto?:boolean;apply_at?:number}|null;
type ConsoleState={revision:number;ai:AiControl&{updated_by:string|null;updated_at:string|null;reason:string|null;claude:{operator_sub:string;since:string}|null;assistants?:{operator_sub:string}[]};
  relief:{order:ReliefEntry[];pending:Pending};settings:{return_delay_minutes:number;assistance:{all:boolean;players:Record<string,boolean>};turn_pause_seconds?:number};agents_ready:boolean;undo_turn?:boolean};
type Entry={id:string;at:string;actor:'ai'|'host'|'player'|'anonymous';actor_sub?:string|null;kind:string;type:string;summary:string;hidden:boolean;undone:boolean;undoable:boolean;undo_target:string|null};

const CONTROL_EVENTS=['console.suspended','console.resumed','console.taken_over','console.driver'];
const JOURNAL_EVENTS=/^(state\.updated|roll\.result|chat\.message|agent\.|action\.|console\.|rules\.|narration\.|ai\.|hidden_roll\.|turn\.undone|x_card\.)/;

/** H-5 : état public du MJ IA (en pause, ou l'hôte a repris la main, et quel MJ IA mène), connu de tous les écrans. */
export function useAiControl(table:Table):AiControl{
  const initial=(table.context as any)?.ai_control as AiControl|undefined;
  const events=table.game.events;
  const last=[...events].reverse().find(e=>CONTROL_EVENTS.includes(e.type));
  const base:AiControl=last?{suspended:Boolean(last.payload.suspended),controller:last.payload.controller==='human'?'human':'ai',
    driver:last.payload.driver==='claude'?'claude':'internal',operator:last.payload.operator??null}:initial||{suspended:false,controller:'ai'};
  // CM-14/CM-15 : « Le MJ réfléchit… » et « ne répond plus », poussés par la table pendant que Claude mène.
  const status=[...events].reverse().find(e=>e.type==='ai.status');
  // CM-21 : « Changement de MJ » annoncé, puis appliqué jusqu'à la première narration du nouveau MJ.
  const index=events.map(e=>e.type).lastIndexOf('ai.handover');
  const change=index>=0?events[index]:null;
  const told=index>=0&&events.slice(index+1).some(e=>e.type==='narration.published');
  const handover:Handover|null=change?(change.payload.phase==='announced'||change.payload.phase==='applied'&&!told?{phase:change.payload.phase,to:change.payload.to??null}:null)
    :(initial as any)?.handover?{phase:'announced',to:(initial as any).handover}:null;
  return {...base,handover,thinking:status?Boolean(status.payload.thinking):Boolean(initial?.thinking),
    unresponsive:status?Boolean(status.payload.unresponsive):Boolean(initial?.unresponsive)};
}

const NEXT_GM:Record<string,string>={claude:'le Claude d’un autre MJ',ai:'le MJ IA de la plateforme',human:'un MJ humain'};

/** Indicateur public quand Claude mène la partie : il réfléchit, ou il ne répond plus (l'hôte est prévenu). */
export function AiIndicator({control}:{control:AiControl}){
  const next=control.handover?.to?NEXT_GM[control.handover.to]:'';
  if(control.handover?.phase==='announced')return <p className="ai-thinking handover" role="status">🔁 Changement de MJ : {next||'un autre MJ'} va reprendre la partie.</p>;
  if(control.handover?.phase==='applied')return <p className="ai-thinking handover" role="status">🔁 Changement de MJ : {next||'un autre MJ'} reprend la partie là où elle en était.</p>;
  if(control.driver!=='claude'||control.suspended||control.controller==='human')return null;
  if(control.unresponsive)return <p className="ai-thinking ko" role="status">Le MJ ne répond plus. L’hôte est prévenu : la partie continue.</p>;
  if(control.thinking)return <p className="ai-thinking" role="status"><span className="thinking-dots" aria-hidden="true"><i/><i/><i/></span>Le MJ réfléchit…</p>;
  return null;
}

export function useHostConsole(table:Table){
  const {base,me,game}=table;
  const [state,setState]=useState<ConsoleState|null>(null),[journal,setJournal]=useState<Entry[]>([]),[error,setError]=useState(''),[busy,setBusy]=useState(false);
  const load=useCallback(async()=>{try{const [value,items]=await Promise.all([api(base+'/console'),api(base+'/console/journal?limit=60')]);setState(value&&value.ai&&value.relief&&value.settings?value:null);setJournal(Array.isArray(items?.items)?items.items:[]);}catch(err){setError((err as Error).message);}},[base]);
  useEffect(()=>{load();},[load]);
  // Le journal suit la partie en direct : relu (au plus deux fois par seconde) à chaque événement qui l'alimente.
  const last=game.events.at(-1),timer=useRef<number|undefined>(undefined);
  useEffect(()=>{if(!last||!JOURNAL_EVENTS.test(last.type))return;window.clearTimeout(timer.current);timer.current=window.setTimeout(load,500);},[last,load]);
  useEffect(()=>()=>window.clearTimeout(timer.current),[]);
  const send=useCallback(async(path:string,body:Record<string,unknown>={},method='POST')=>{
    if(!me)return null;setBusy(true);setError('');
    try{const value=await api(base+'/console'+path,{method,body:JSON.stringify({operation_id:crypto.randomUUID(),...body})},me.csrf_token);await load();return value;}
    catch(err){setError((err as Error).message);return null;}finally{setBusy(false);}
  },[me,base,load]);
  return {state,journal,error,busy,send,load,setError};
}

function time(value:string){const date=new Date(value);return Number.isNaN(date.getTime())?'':date.toLocaleTimeString('fr-FR',{hour:'2-digit',minute:'2-digit',second:'2-digit'});}

/** `alerts` (YVE-554) : sur l'écran du MJ, seulement ce qui demande une réponse de l'hôte (tour silencieux et ses boutons,
 *  erreurs, Claude muet) ; la console complète est dans ☰ Outils. */
export function HostConsole({table,players,members,alerts=false}:{table:Table;players:{subject:string;label:string}[];members:{subject:string;label:string;role:string}[];alerts?:boolean}){
  const hc=useHostConsole(table);
  const control=useAiControl(table);
  const {context}=table;
  const problem=hc.error&&(messageFor(hc.error,table.lang,true));
  const ready=context!.table_ready&&context!.agents_ready;
  const claude=control.driver==='claude';
  const who=(sub?:string|null)=>members.find(m=>m.subject===sub)?.label||'un MJ';
  const status=control.controller==='human'?'L’hôte mène la partie':control.suspended?'MJ IA suspendu'
    :claude?(control.unresponsive?`Claude de ${who(control.operator)} ne répond plus`:control.thinking?`Claude de ${who(control.operator)} réfléchit`:`Claude de ${who(control.operator)} attend la table`)
    :ready?'MJ IA actif':'Lancement incomplet';
  const [driver,setDriver]=useState('');
  const retry=async()=>{hc.setError('');if(await table.mutate('/prepare',{lang:table.lang}))await table.refresh().catch(()=>{});hc.load();};
  const takeOver=()=>{if(window.confirm('Reprendre la main en MJ humain ? Le MJ IA est suspendu et les joueurs s’adressent à vous.'))hc.send('/ai/take-over');};
  const [reason,setReason]=useState('');
  // H-3 : derniers échecs du MJ IA et dernière activité, lus dans le flux en direct.
  const problems=table.game.events.filter(e=>['agent.error','action.failed'].includes(e.type)).slice(-3);
  const lastActivity=[...table.game.events].reverse().find(e=>e.type.startsWith('agent.')||e.type.startsWith('action.'));
  // Messages d'erreur guidés, lot 1 (ME-5, ME-11) : le MJ IA tarde, puis se tait (tour échoué, ou délai dépassé) ;
  // l'hôte relance le tour, passe à la relève du fournisseur ou reprend en MJ humain, en un clic.
  const silence=useGmSilence(table.game.events);
  // Tour coupé par le délai de la table : annulé sans que personne ne l'ait demandé.
  const cut=lastActivity?.type==='action.cancelled'&&!lastActivity.payload?.cancel_requested;
  const silent=control.controller!=='human'&&!claude&&(lastActivity?.type==='agent.error'||cut||silence==='gm_silent');
  const retryTurn=()=>hc.send('/ai/retry');
  // Relève faite, mais tour déjà commencé sur la table : il n'est pas rejoué, l'hôte lit pourquoi.
  const relieve=async()=>{const value=await hc.send('/ai/relieve');if(value?.refusal)hc.setError(value.refusal);};
  const claudeMute=claude&&control.unresponsive&&!control.suspended;
  if(alerts){if(!problem&&!silent&&!claudeMute&&!(silence&&silence!=='gm_silent'))return null;
    return <section className="panel host-alerts" aria-label="Alertes du MJ IA">
    {problem&&<p className="alert" role="alert">{problem}</p>}
    {silence&&silence!=='gm_silent'&&!silent&&<GuidedMessage id={silence} lang={table.lang} host tone={context?.guided_tone}/>}
    {silent&&<GuidedMessage id="gm_silent" lang={table.lang} host busy={hc.busy||table.busy} actions={{retry:retryTurn,relief:relieve,human_gm:takeOver}}/>}
    {claudeMute&&<p className="alert" role="alert">Claude ne répond plus (limite d’usage, conversation fermée ou réseau) : reprenez la main, ou confiez la partie à un autre MJ IA.</p>}
  </section>;}
  return <section className="panel host-console" aria-label="Console de l’hôte">
    <div className="section-title"><h2>Console de l’hôte</h2><span className={'ai-status '+(control.controller==='human'?'human':control.suspended?'paused':claude?(control.unresponsive?'ko':'ok'):ready?'ok':'ko')}>{status}</span></div>
    {problem&&<p className="alert" role="alert">{problem}</p>}
    {silence&&silence!=='gm_silent'&&!silent&&<GuidedMessage id={silence} lang={table.lang} host tone={context?.guided_tone}/>}
    {silent&&<GuidedMessage id="gm_silent" lang={table.lang} host busy={hc.busy||table.busy}
      actions={{retry:retryTurn,relief:relieve,human_gm:takeOver}}/>}
    {claude&&control.unresponsive&&!control.suspended&&<p className="alert" role="alert">Claude ne répond plus (limite d’usage, conversation fermée ou réseau) : reprenez la main, ou confiez la partie à un autre MJ IA. Rien n’est perdu : l’action en cours lui reste en attente.</p>}
    <div className="host-grid">
      <div className="host-block" aria-label="Commandes">
        <h3>Commandes</h3>
        <ul className="list status">
          <li><span>Table prête</span><b className={context!.table_ready?'ok':'ko'}>{context!.table_ready?'Oui':'Non'}</b></li>
          <li><span>MJ IA branché</span><b className={context!.agents_ready||claude?'ok':'ko'}>{claude?'Claude (connecteur du membre)':context!.agents_ready?'Oui':context!.agents_pending?'Liaison en cours':'Non'}</b></li>
          <li><span>Dernière activité</span><small>{lastActivity?time(String(lastActivity.created_at||'')):'—'}</small></li>
        </ul>
        {control.suspended&&hc.state?.ai.reason&&<p className="muted small">Motif : {hc.state.ai.reason}</p>}
        <div className="controls driver" role="group" aria-label="Choix du MJ IA">
          <label className="inline">MJ IA qui mène<select aria-label="MJ IA qui mène" value={driver} onChange={e=>setDriver(e.target.value)}>
            <option value="">{claude?`Claude de ${who(control.operator)}`:'MJ IA interne'} (actuel)</option>
            {claude&&<option value="internal">MJ IA interne</option>}
            {members.filter(m=>m.role==='gm'&&!(claude&&m.subject===control.operator)).map(m=><option key={m.subject} value={m.subject}>Claude de {m.label}</option>)}</select></label>
          <button className="secondary small" disabled={hc.busy||!driver} onClick={async()=>{
            const body=driver==='internal'?{driver:'internal'}:{driver:'claude',operator:driver};
            if(await hc.send('/ai/driver',body))setDriver('');}}>Confier la partie</button>
        </div>
        {claude&&<p className="muted small">Le Claude de ce membre mène la partie avec son abonnement : il attend les actions par son connecteur. Les joueurs en sont informés.</p>}
        <Assistants state={hc.state} busy={hc.busy} members={members} principal={claude?control.operator??null:null} send={hc.send}/>
        <div className="controls stack">
          {!control.suspended&&<><label>Motif (facultatif)<input value={reason} maxLength={200} onChange={e=>setReason(e.target.value)} placeholder="Le MJ IA tourne en rond…"/></label>
            <button className="warn" disabled={hc.busy} onClick={async()=>{if(await hc.send('/ai/suspend',reason.trim()?{reason:reason.trim()}:{}))setReason('');}}>⏸ Suspendre le MJ IA</button></>}
          {control.suspended&&<button disabled={hc.busy} onClick={()=>hc.send('/ai/resume')}>▶ {control.controller==='human'?'Rendre la main au MJ IA':'Reprendre le MJ IA'}</button>}
          {control.controller!=='human'&&<button className="secondary" disabled={hc.busy} onClick={takeOver}>✋ Reprendre la main (MJ humain)</button>}
          <HostGuard table={table} send={hc.send} busy={hc.busy} undo={Boolean(hc.state?.undo_turn)}/>
          <button className="secondary" disabled={table.busy} onClick={retry}>↻ Réessayer le lancement de la partie</button>
          <button className="quiet" onClick={()=>{table.refresh().catch(()=>{});hc.load();}}>Actualiser l’état</button>
        </div>
        {problems.length>0&&<><h3>Derniers blocages</h3><div className="events">{problems.map(e=><GameEvent key={e.event_id||e.seq} event={e} subject={table.me!.subject} host lang={table.lang} tone={context?.guided_tone}/>)}</div></>}
        <p className="muted small">Forcer un mode : boutons en haut de l’écran. Le MJ IA garde la main ensuite, sauf s’il est suspendu.</p>
      </div>
      <Journal entries={hc.journal} busy={hc.busy} members={members} undo={entry=>{if(window.confirm((entry.undo_target?.startsWith('narration/')?'Retirer cette narration des écrans ?\n':'Annuler cette action du MJ IA ?\n')+entry.summary))hc.send('/undo',{entry_id:entry.undo_target,expected_version:table.game.snapshot!.version});}}/>
      <Relief state={hc.state} busy={hc.busy} members={members} send={hc.send}/>
      <Settings state={hc.state} busy={hc.busy} players={players} send={hc.send}/>
    </div>
  </section>;
}

const FILTERS:[string,string,(e:Entry)=>boolean][]=[['all','Tout',()=>true],['ai','Actions du MJ IA',e=>e.actor==='ai'],['roll','Jets cachés',e=>e.kind==='roll'&&e.hidden],
  ['referral','Renvois au MJ',e=>e.kind==='referral'||e.kind==='rules'],['command','Commandes',e=>e.kind==='command'],['safety','Garde-fous',e=>e.kind==='safety']];
const ICONS:Record<string,string>={state:'◆',roll:'🎲',message:'🔒',turn:'🤖',command:'✋',referral:'⚖',rules:'📜',safety:'🛡'};

/** Auteur d'une entrée : le joueur qui demande une correction est nommé pour l'hôte ; une carte X reste anonyme (GF-10, GF-24). */
function author(entry:Entry,members:{subject:string;label:string}[]){
  if(entry.actor==='anonymous')return 'Anonyme';
  if(entry.actor==='ai')return 'MJ IA';
  if(entry.actor==='host')return 'Hôte';
  return (entry.kind==='safety'&&members.find(m=>m.subject===entry.actor_sub)?.label)||'Joueur';
}

function Journal({entries,busy,members,undo}:{entries:Entry[];busy:boolean;members:{subject:string;label:string}[];undo:(entry:Entry)=>void}){
  const [filter,setFilter]=useState('all');
  const shown=entries.filter(FILTERS.find(f=>f[0]===filter)![2]);
  return <div className="host-block journal" aria-label="Journal du MJ IA">
    <div className="section-title"><h3>Journal du MJ IA</h3><span>{entries.length} entrées récentes</span></div>
    <div className="chips" role="group" aria-label="Filtrer le journal">{FILTERS.map(([key,name])=><button key={key} className={'chip'+(filter===key?' current':'')} aria-pressed={filter===key} onClick={()=>setFilter(key)}>{name}</button>)}</div>
    {shown.length?<ol className="journal-list">{shown.map(entry=><li key={entry.id} className={'journal-entry '+entry.kind+(entry.hidden?' hidden':'')+(entry.undone?' undone':'')}>
      <span className="journal-icon" aria-hidden="true">{ICONS[entry.kind]||'•'}</span>
      <span className="journal-text"><small>{time(entry.at)} · {author(entry,members)}{entry.hidden?' · caché aux joueurs':''}{entry.undone?' · annulé':''}</small>{entry.summary}</span>
      {entry.undoable&&entry.undo_target&&<button className="quiet small" disabled={busy} onClick={()=>undo(entry)}>Annuler</button>}</li>)}</ol>
      :<p className="muted small">Aucune entrée pour ce filtre.</p>}
  </div>;
}

function entryName(entry:ReliefEntry,members:{subject:string;label:string}[]){
  const who=members.find(m=>m.subject===entry.subject)?.label||'membre';
  return entry.kind==='ai'?'MJ IA interne':entry.kind==='claude'?`Claude de ${who}`:`MJ humain : ${who}`;
}
const key=(entry:ReliefEntry)=>entry.kind+':'+(entry.subject||'');
const parse=(value:string):ReliefEntry=>{const [kind,subject]=value.split(':');return {kind:kind as ReliefEntry['kind'],subject:subject||null};};

function Relief({state,busy,members,send}:{state:ConsoleState|null;busy:boolean;members:{subject:string;label:string;role:string}[];send:(path:string,body?:Record<string,unknown>,method?:string)=>Promise<any>}){
  const saved=state?.relief.order||[];
  const [order,setOrder]=useState<ReliefEntry[]>(saved);
  useEffect(()=>{setOrder(saved);},[JSON.stringify(saved)]);
  const options=useMemo(()=>[{kind:'ai',subject:null} as ReliefEntry,...members.flatMap(m=>[{kind:'claude',subject:m.subject} as ReliefEntry,{kind:'human',subject:m.subject} as ReliefEntry])],[members]);
  const free=options.filter(o=>!order.some(e=>key(e)===key(o)));
  const [adding,setAdding]=useState(''),[other,setOther]=useState('');
  const move=(i:number,step:number)=>{const next=[...order];const [item]=next.splice(i,1);next.splice(i+step,0,item);setOrder(next);};
  const pending=state?.relief.pending;
  const dirty=JSON.stringify(order)!==JSON.stringify(saved);
  return <div className="host-block relief" aria-label="Relève des MJ">
    <div className="section-title"><h3>Relève des MJ</h3><span>Si le MJ actif ne répond plus</span></div>
    {pending&&<div className="relief-pending" role="status"><strong>Changement de MJ annoncé{pending.auto?' (le MJ actif ne répond plus)':''}</strong> → {entryName(pending.to,members)}{pending.chosen?' (choisi par l’hôte)':''}
      {pending.apply_at&&<p className="muted small">Appliqué vers {time(new Date(pending.apply_at*1000).toISOString())} sauf si vous l’annulez. Les joueurs voient « Changement de MJ ».</p>}
      <div className="controls"><button className="secondary small" disabled={busy} onClick={()=>send('/relief/decision',{decision:'cancel'})}>Annuler la relève</button>
        <label className="inline">Choisir quelqu’un d’autre<select value={other} onChange={e=>setOther(e.target.value)}><option value="">…</option>{options.filter(o=>key(o)!==key(pending.to)).map(o=><option key={key(o)} value={key(o)}>{entryName(o,members)}</option>)}</select></label>
        <button className="small" disabled={busy||!other} onClick={async()=>{if(await send('/relief/decision',{decision:'choose',to:parse(other)}))setOther('');}}>Confirmer</button></div></div>}
    {order.length?<ol className="list relief-order">{order.map((entry,i)=><li key={key(entry)}><span>{i+1}. {entryName(entry,members)}</span><span className="row">
      <button className="quiet small" aria-label="Monter" disabled={i===0} onClick={()=>move(i,-1)}>↑</button><button className="quiet small" aria-label="Descendre" disabled={i===order.length-1} onClick={()=>move(i,1)}>↓</button>
      <button className="quiet small" aria-label={'Retirer '+entryName(entry,members)} onClick={()=>setOrder(order.filter((_,j)=>j!==i))}>✕</button></span></li>)}</ol>
      :<p className="muted small">Aucun ordre de relève : la partie attend l’hôte si le MJ actif ne répond plus.</p>}
    <div className="controls">{order.length<6&&<><label className="inline">Ajouter<select value={adding} onChange={e=>setAdding(e.target.value)}><option value="">…</option>{free.map(o=><option key={key(o)} value={key(o)}>{entryName(o,members)}</option>)}</select></label>
      <button className="secondary small" disabled={!adding} onClick={()=>{setOrder([...order,parse(adding)]);setAdding('');}}>Ajouter</button></>}
      <button className="small" disabled={busy||!dirty} onClick={()=>send('/relief',{order},'PUT')}>Enregistrer l’ordre</button></div>
  </div>;
}

/** CM-19 : le Claude d'autres MJ de la campagne aide le principal (PNJ, monstres, règles) sans parler à la table. */
function Assistants({state,busy,members,principal,send}:{state:ConsoleState|null;busy:boolean;members:{subject:string;label:string;role:string}[];principal:string|null;send:(path:string,body?:Record<string,unknown>,method?:string)=>Promise<any>}){
  const chosen=(state?.ai.assistants||[]).map(a=>a.operator_sub);
  const gms=members.filter(m=>m.role==='gm'&&m.subject!==principal);
  if(!gms.length&&!chosen.length)return null;
  const toggle=(sub:string,on:boolean)=>send('/ai/assistants',{assistants:on?[...chosen,sub]:chosen.filter(s=>s!==sub)});
  return <fieldset className="assistants"><legend>MJ assistants (Claude)</legend>
    {gms.map(m=><label key={m.subject} className="check"><input type="checkbox" checked={chosen.includes(m.subject)} disabled={busy||!chosen.includes(m.subject)&&chosen.length>=4} onChange={e=>toggle(m.subject,e.target.checked)}/>Claude de {m.label}</label>)}
    <p className="muted small">Un assistant joue des PNJ, gère des monstres ou surveille les règles en proposant au MJ principal ; il ne parle jamais à la table.</p>
  </fieldset>;
}

function Settings({state,busy,players,send}:{state:ConsoleState|null;busy:boolean;players:{subject:string;label:string}[];send:(path:string,body?:Record<string,unknown>,method?:string)=>Promise<any>}){
  const settings=state?.settings;
  const [delay,setDelay]=useState(settings?.return_delay_minutes??15);
  useEffect(()=>{if(settings)setDelay(settings.return_delay_minutes);},[settings?.return_delay_minutes]);
  const [pause,setPause]=useState(settings?.turn_pause_seconds??60);
  useEffect(()=>{if(settings)setPause(settings.turn_pause_seconds??60);},[settings?.turn_pause_seconds]);
  if(!settings)return <div className="host-block"><h3>Réglages de la partie</h3><p className="muted small">Chargement…</p></div>;
  const value=(sub:string)=>sub in settings.assistance.players?(settings.assistance.players[sub]?'on':'off'):'default';
  return <div className="host-block settings" aria-label="Réglages de la partie">
    <h3>Réglages de la partie</h3>
    <form className="delay" onSubmit={e=>{e.preventDefault();send('/settings',{return_delay_minutes:delay},'PATCH');}}>
      <label>Délai de retour au scénario (minutes de jeu)<input type="number" min={5} max={120} value={delay} onChange={e=>setDelay(Number(e.target.value))}/></label>
      <button className="secondary small" disabled={busy||delay===settings.return_delay_minutes||delay<5||delay>120}>Enregistrer</button></form>
    <p className="muted small">Hors scénario, le MJ IA ramène les joueurs vers le scénario principal après ce délai.</p>
    <form className="delay" onSubmit={e=>{e.preventDefault();send('/settings',{turn_pause_seconds:pause},'PATCH');}}>
      <label>Tour d’un joueur déconnecté : passé après (secondes)<input type="number" min={10} max={600} value={pause} onChange={e=>setPause(Number(e.target.value))}/></label>
      <button className="secondary small" aria-label="Enregistrer le délai du tour" disabled={busy||pause===(settings.turn_pause_seconds??60)||pause<10||pause>600||!Number.isInteger(pause)}>Enregistrer</button></form>
    <p className="muted small">En combat, le tour d’un joueur qui perd la connexion attend son retour, puis passe tout seul.</p>
    <label className="check"><input type="checkbox" checked={settings.assistance.all} disabled={busy} onChange={e=>send('/settings',{assistance_all:e.target.checked},'PATCH')}/>Aide du joueur (Claude) activée pour tous</label>
    {players.length>0&&<ul className="list assistance">{players.map(p=><li key={p.subject}><span>{p.label}</span>
      <select aria-label={'Aide du joueur pour '+p.label} value={value(p.subject)} disabled={busy} onChange={e=>send('/settings',{assistance_players:{[p.subject]:e.target.value==='default'?null:e.target.value==='on'}},'PATCH')}>
        <option value="default">Comme tous ({settings.assistance.all?'activée':'coupée'})</option><option value="on">Activée</option><option value="off">Coupée</option></select></li>)}</ul>}
  </div>;
}
